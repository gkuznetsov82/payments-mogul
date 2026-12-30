"""ADR-0008 config validation ruled by decisions 84, 85, 86, 89, 90 and 91
(handoff `92-money-storage-handoff.md` criteria 24, 25, 27 and 30) and by
decisions 96, 100, 101, 102 and 103 (criteria 33, 35 and 36), and the static
walk of a posting rule triggered by a settlement demand id (spec 50 §Money
storage, static route walk).

Every test builds its world from the pipeline fixture or the default config
loaded as data, changes it, writes it to `tmp_path`, loads it, and asserts
the exact code. Nothing here runs a tick.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from engine import yamlio
from engine.config.loader import ConfigValidationError, load_config, load_config_from_string
from engine.config.models import RESERVED_INTENT_IDS, SD_MAL_ABSORB
from engine.world_builder.analyze import analyze_yaml_string
from engine.world_builder.normalize import normalize_yaml_string
from engine.world_builder.validation import validate_yaml_string

ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"
DEFAULT_CONFIG = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
SHIPPED_WORLDS = [
    DEFAULT_CONFIG,
    ROOT / "configs" / "prototype_v0.yaml",
    ROOT / "configs" / "prototype_v2_foundations_example.yaml",
    FIXTURE,
]

# Parties of the fixture world.
ISSUER = ("vendor_alpha", "prod_prepaid_alpha")
RAIL = ("vendor_funding_row", "prod_bank_transfer")
BANK = ("vendor_bank", "prod_bank_deposits")
SCHEME = ("vendor_scheme", "prod_scheme_access")
PROCESSOR = ("vendor_processor", "prod_processor_services")
ACQUIRER = ("vendor_acquirer_row", "prod_acquiring")
CHANNEL = ("vendor_merchants_row", "prod_card_acceptance")

WITHDRAW_DEMAND = "sd_withdraw_issuer_to_rail"
LOAD_DEMAND_AT_ISSUER = "sd_load_rail_to_issuer"
OTHER_PARTY = "other_party"


# ---------------------------------------------------------------- helpers

def _fixture_data() -> dict:
    return yamlio.load(FIXTURE.read_text(encoding="utf-8"))


def _default_data() -> dict:
    return yamlio.load(DEFAULT_CONFIG.read_text(encoding="utf-8"))


def _vendor(data: dict, vendor_id: str) -> dict:
    return next(v for v in data["world"]["vendor_agents"] if v["vendor_id"] == vendor_id)


def _product(data: dict, vendor_id: str, product_id: str) -> dict:
    return next(p for p in _vendor(data, vendor_id)["products"] if p["product_id"] == product_id)


def _roles(data: dict, vendor_id: str, product_id: str) -> dict:
    return _product(data, vendor_id, product_id)["pipeline_role_bindings"]["entity_roles"]


def _profile(data: dict, profile_id: str) -> dict:
    return next(p for p in data["pipeline"]["pipeline_profiles"]
                if p["pipeline_profile_id"] == profile_id)


def _profile_of(data: dict, vendor_id: str, product_id: str) -> dict:
    return _profile(data, _product(data, vendor_id, product_id)["pipeline_profile_id"])


def _demands(profile: dict) -> list[dict]:
    return [d for seq in profile.get("settlement_demand_sequences", [])
            for d in seq["settlement_demands"]]


def _demand(data: dict, party: tuple[str, str], demand_id: str) -> dict:
    return next(d for d in _demands(_profile_of(data, *party))
                if d["settlement_demand_id"] == demand_id)


def _fees(profile: dict) -> list[dict]:
    return [f for seq in profile.get("fee_sequences", []) for f in seq["fees"]]


def _custodian(data: dict) -> dict:
    return next(p for v in data["world"]["vendor_agents"] for p in v["products"]
                if p["product_class"] == "CustodianProduct")


def _write(tmp_path, data: dict, name: str = "cfg.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yamlio.dump(data), encoding="utf-8")
    return path


def _load(tmp_path, data: dict, name: str = "cfg.yaml"):
    return load_config(_write(tmp_path, data, name))


def _error(tmp_path, data: dict, name: str = "cfg.yaml") -> ConfigValidationError:
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data, name))
    return exc.value


def _drop_policy(data: dict, party: tuple[str, str], category: str) -> None:
    profile = _profile_of(data, *party)
    kept = [p for p in profile["settlement_payment_policies"]
            if p["applies_to_category"] != category]
    assert len(kept) == len(profile["settlement_payment_policies"]) - 1
    profile["settlement_payment_policies"] = kept


def _without_holder_container(data: dict, party: tuple[str, str], container_ref: str) -> None:
    """Take a `{ctx.holder}` container, and the asset-transfer rules that
    move it, out of the profile of `party`."""
    profile = _profile_of(data, *party)
    assert any(c["container_ref"] == container_ref and "{ctx.holder}" in c["path_pattern"]
               for c in profile["value_container_construction"])
    profile["value_container_construction"] = [
        c for c in profile["value_container_construction"] if c["container_ref"] != container_ref]
    profile["asset_transfer_rules"] = [
        r for r in profile["asset_transfer_rules"]
        if container_ref not in (r.get("source_container_ref"), r.get("destination_container_ref"))]


def _second_product(data: dict, party: tuple[str, str]) -> str:
    """Give the vendor of `party` a second product: a copy of the first one
    under another id. It is on no route and no Pop links to it; it is there
    so that the vendor owns two products."""
    vendor_id, product_id = party
    second = product_id + "_2"
    copy_of = yamlio.load(yamlio.dump(_product(data, *party)).replace(product_id, second))
    _vendor(data, vendor_id)["products"].append(copy_of)
    return second


def _second_product_on_its_own_profile(data: dict, party: tuple[str, str]) -> tuple[str, str]:
    """As `_second_product`, with the second product on a copy of the
    profile, so that the two products of the vendor can differ in what
    their profiles author."""
    second = _second_product(data, party)
    profile = _profile_of(data, *party)
    own = copy.deepcopy(profile)
    own["pipeline_profile_id"] = profile["pipeline_profile_id"] + "_2"
    data["pipeline"]["pipeline_profiles"].append(own)
    _product(data, party[0], second)["pipeline_profile_id"] = own["pipeline_profile_id"]
    return (party[0], second)


def _two_cards(data: dict) -> str:
    """Give the issuer's vendor a second card, a copy of the first with its
    own claims at the bank. No Pop holds it. Each card names itself on its
    own sides, as a vendor with two products must (decision 86)."""
    second = _second_product(data, ISSUER)
    for card in (ISSUER[1], second):
        roles = _roles(data, ISSUER[0], card)
        roles["self_agent"] = {"product_id": card}
        roles["cardholder_counterparty"] = {"product_id": card}
    _product(data, ISSUER[0], second)["pipeline_role_bindings"]["value_container_balances"] = []
    bank = _custodian(data)
    added = 0.0
    for row in list(bank["deposit_opening_balances"]):
        if row["holder_id"] == ISSUER[1]:
            bank["deposit_opening_balances"].append({**row, "holder_id": second})
            added += row["opening_amount"]
    cash, = [b for b in bank["pipeline_role_bindings"]["value_container_balances"]
             if b["opening_amount"] > 0]
    cash["opening_amount"] += added
    return second


# ================================================================ shipped worlds

@pytest.mark.parametrize("path", SHIPPED_WORLDS, ids=lambda p: p.name)
def test_every_shipped_world_loads(path):
    cfg, _ = load_config(path)
    assert cfg.scenario.id == "prototype_vendor_pop_v1"


# ================================================================ criterion 24, decision 84

def _card_without_a_balance_container(data: dict) -> str:
    card = _product(data, *ISSUER)
    balance_ref = card.pop("balance_container_ref")
    card["pipeline_role_bindings"]["value_container_balances"] = []
    for pop in data["world"]["pops"]:
        for link in pop["product_links"]:
            link["opening_balance"] = 0.0
    return balance_ref


def test_an_instrument_with_no_balance_container_on_a_profile_with_a_holder_container_is_rejected(tmp_path):
    """Criterion 24, first half: the instrument names no
    `balance_container_ref` and its profile declares a `{ctx.holder}`
    container. That container is the balance container of no instrument and
    the deposit container of no custodian."""
    data = _fixture_data()
    balance_ref = _card_without_a_balance_container(data)
    exc = _error(tmp_path, data)
    assert exc.code == "E_HOLDER_CONTAINER_INVALID"
    assert ISSUER[1] in exc.message and balance_ref in exc.message


def test_an_instrument_with_no_balance_container_and_no_holder_container_is_the_warning(tmp_path):
    """Criterion 24, second half: with no holder container in its profile
    the same instrument loads, and the warning of Stage 3 is returned."""
    data = _fixture_data()
    balance_ref = _card_without_a_balance_container(data)
    _without_holder_container(data, ISSUER, balance_ref)
    _, warnings = _load(tmp_path, data)
    assert "W_INSTRUMENT_NO_BALANCE_CONTAINER" in {w.code for w in warnings}


def test_the_holder_container_of_an_instrument_that_names_it_still_loads(tmp_path):
    data = _fixture_data()
    assert _product(data, *ISSUER)["balance_container_ref"]
    _, warnings = _load(tmp_path, data)
    assert "W_INSTRUMENT_NO_BALANCE_CONTAINER" not in {w.code for w in warnings}


# ================================================================ criterion 25, decision 85

@pytest.mark.parametrize("party,category,contract", [
    (PROCESSOR, "fee", "fee_processor_services"),
    (RAIL, "fee", "fee_funding_rail_load"),
    (RAIL, "settlement_demand", WITHDRAW_DEMAND),
    (SCHEME, "settlement_demand", "sd_scheme_purchase_clearing"),
    (SCHEME, "fee", "fee_scheme_access"),
], ids=["processor-fee", "rail-fee", "rail-demand", "scheme-demand", "scheme-fee"])
def test_a_creditor_product_with_no_receipt_for_the_category_is_rejected(tmp_path, party, category, contract):
    """Criterion 25: the product issues a fee or a settlement demand, has no
    claim, and its profile has no payment policy for that category. A
    receipt is per category: the policy for the other category, where the
    profile has one, does not stand in. The contract reported is the first
    one met whose creditor is that product; for the rail's settlement
    receipt that is the issuer's withdrawal demand, which the rail is paid on."""
    data = _fixture_data()
    _drop_policy(data, party, category)
    exc = _error(tmp_path, data)
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
    assert party[1] in exc.message and f"'{category}'" in exc.message and contract in exc.message


def test_a_claim_or_a_payment_policy_for_the_category_is_a_receipt(tmp_path):
    """The issuer is the creditor of `sd_load_rail_to_issuer`. Its
    `settlement_claim_ref` is a receipt; so is its profile's
    `settlement_demand` policy, which names a claim. With neither, the world
    does not load."""
    data = _fixture_data()
    card = _product(data, *ISSUER)
    assert card["settlement_claim_ref"] and any(
        p["applies_to_category"] == "settlement_demand"
        for p in _profile_of(data, *ISSUER)["settlement_payment_policies"])
    _load(tmp_path, data, "both.yaml")

    with_policy_only = copy.deepcopy(data)
    del _product(with_policy_only, *ISSUER)["settlement_claim_ref"]
    _load(tmp_path, with_policy_only, "policy_only.yaml")

    with_claim_only = copy.deepcopy(data)
    _drop_policy(with_claim_only, ISSUER, "settlement_demand")
    _load(tmp_path, with_claim_only, "claim_only.yaml")

    with_neither = copy.deepcopy(with_policy_only)
    _drop_policy(with_neither, ISSUER, "settlement_demand")
    exc = _error(tmp_path, with_neither, "neither.yaml")
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
    assert ISSUER[1] in exc.message and LOAD_DEMAND_AT_ISSUER in exc.message


def test_a_pop_and_mal_are_never_asked_for_a_receipt():
    """`sd_withdraw_rail_to_pop` names the Pop as creditor (`ctx.pop`); the
    Pop's cash and `MAL`'s sink are built in and authored nowhere."""
    for path in (FIXTURE, DEFAULT_CONFIG):
        data = yamlio.load(path.read_text(encoding="utf-8"))
        to_pop = [d for prof in data["pipeline"]["pipeline_profiles"] for d in _demands(prof)
                  if d["creditor_role"] == "ctx.pop"]
        assert to_pop, "the shipped world pays a withdrawal out to the Pop"
        load_config(path)


def _receipts_for(data: dict, party: tuple[str, str], categories: tuple[str, ...]) -> None:
    """A container of its own for `party`, and a payment policy naming it
    for each category."""
    profile = _profile_of(data, *party)
    profile["value_container_construction"] = [
        {"container_ref": "receipts", "path_pattern": "[Container][{self_product}][Receipts]"}]
    profile["settlement_payment_policies"] = [
        {"applies_to_category": category, "source_container_ref": "receipts",
         "auto_pay_enabled": True, "hold_default": False}
        for category in categories]


def _probe_fee(data: dict, **sides) -> dict:
    """A payable fee the issuer's profile accrues on `Withdraw`."""
    profile = _profile_of(data, *ISSUER)
    fee = copy.deepcopy(_fees(profile)[0])
    fee.pop("non_payable_statement", None)
    fee.update({"fee_id": "fee_probe", "trigger_ids": ["Withdraw"]})
    for key, value in sides.items():
        if value is None:
            fee.pop(key, None)
        else:
            fee[key] = value
    profile["fee_sequences"][0]["fees"].append(fee)
    return fee


def _probe_demand(data: dict, **sides) -> dict:
    """A settlement demand the issuer's profile accrues on `Withdraw`."""
    profile = _profile_of(data, *ISSUER)
    demand = copy.deepcopy(_demand(data, ISSUER, WITHDRAW_DEMAND))
    demand.update({"settlement_demand_id": "sd_probe", "trigger_ids": ["Withdraw"]})
    demand.update(sides)
    profile["settlement_demand_sequences"][0]["settlement_demands"].append(demand)
    return demand


def _other_party_by_agent(data: dict, receipts: tuple[str, ...] = ("fee", "settlement_demand")) -> None:
    """The issuer binds `other_party` to the acquirer's vendor, by agent
    only. The acquirer issues nothing of its own in the fixture."""
    assert not _fees(_profile_of(data, *ACQUIRER)) and not _demands(_profile_of(data, *ACQUIRER))
    _roles(data, *ISSUER)[OTHER_PARTY] = {"agent_id": ACQUIRER[0]}
    _receipts_for(data, ACQUIRER, receipts)


@pytest.mark.parametrize("contract,category", [("fee", "fee"), ("demand", "settlement_demand")])
def test_a_creditor_named_by_agent_only_is_the_only_product_of_its_vendor(tmp_path, contract, category):
    """A vendor with one product may be named by agent only, and that
    product is the party (decision 86): the receipt looked for is that
    product's."""
    def world(receipts: tuple[str, ...]) -> dict:
        data = _fixture_data()
        _other_party_by_agent(data, receipts)
        if contract == "fee":
            _probe_fee(data, beneficiary_role=OTHER_PARTY, beneficiary_product_role=None,
                       payer_role="ctx.instrument")
        else:
            _probe_demand(data, creditor_role=OTHER_PARTY, debtor_role="product_role")
        return data

    _load(tmp_path, world((category,)), "with_receipt.yaml")
    other = "settlement_demand" if category == "fee" else "fee"
    exc = _error(tmp_path, world((other,)), "other_category.yaml")
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
    assert ACQUIRER[1] in exc.message and f"'{category}'" in exc.message
    assert _error(tmp_path, world(()), "no_receipt.yaml").code == "E_CREDITOR_RECEIPT_MISSING"


def test_a_creditor_met_only_on_the_route_walk_needs_a_receipt(tmp_path):
    """A side that is a context reference is judged on the static route
    walk: the acquirer's fee to the product upstream of it reaches the
    channel, which has no receipt for a fee."""
    data = _fixture_data()
    acquirer_profile = _profile_of(data, *ACQUIRER)
    incoming = acquirer_profile["transaction_intents"][0]["intent_id"]
    fee = copy.deepcopy(_fees(_profile_of(data, *RAIL))[0])
    fee.update({"fee_id": "fee_to_upstream", "trigger_ids": [incoming],
                "beneficiary_role": "ctx.upstream", "payer_role": "self_product"})
    fee.pop("beneficiary_product_role", None)
    acquirer_profile["fee_sequences"] = [{"sequence_id": "acquirer_fees", "fees": [fee]}]
    assert not _profile_of(data, *CHANNEL).get("settlement_payment_policies")
    exc = _error(tmp_path, data)
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
    assert CHANNEL[1] in exc.message and "fee_to_upstream" in exc.message
    # With a receipt at each channel that uses the profile, the world loads.
    _receipts_for(data, CHANNEL, ("fee",))
    _load(tmp_path, data, "with_receipt.yaml")


def _scheme_fee(data: dict, **sides) -> dict:
    """A payable fee the scheme accrues on a purchase clearing, so on the
    static route walk of `Spend`."""
    profile = _profile_of(data, *SCHEME)
    fee = copy.deepcopy(_fees(profile)[0])
    fee["fee_id"] = "fee_walk_probe"
    for key, value in sides.items():
        if value is None:
            fee.pop(key, None)
        else:
            fee[key] = value
    profile["fee_sequences"][0]["fees"].append(fee)
    return fee


def _scheme_demand(data: dict, **sides) -> dict:
    """A settlement demand the scheme accrues on a purchase clearing."""
    profile = _profile_of(data, *SCHEME)
    demand = copy.deepcopy(_demand(data, SCHEME, "sd_scheme_purchase_clearing"))
    demand.update({"settlement_demand_id": "sd_walk_probe", "netting": False})
    demand.update(sides)
    profile["settlement_demand_sequences"][0]["settlement_demands"].append(demand)
    return demand


def test_a_creditor_met_on_the_walk_through_the_instruments_binding_needs_a_receipt(tmp_path):
    """`ctx.instrument.<role>` names its party only for an instrument: the
    scheme's demand to the vendor the card binds as `other_party` is judged
    on the walk of `Spend`, at that vendor's only product."""
    data = _fixture_data()
    _other_party_by_agent(data, ("fee",))
    _scheme_demand(data, creditor_role=f"ctx.instrument.{OTHER_PARTY}", debtor_role="self_product")
    exc = _error(tmp_path, data)
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
    assert ACQUIRER[1] in exc.message and "sd_walk_probe" in exc.message
    assert "root 'Spend'" in exc.message, "judged on the static route walk"
    _receipts_for(data, ACQUIRER, ("settlement_demand",))
    _load(tmp_path, data, "with_receipt.yaml")


def test_a_fee_is_received_by_the_product_its_beneficiary_role_names(tmp_path):
    """The beneficiary vendor owns two products on two profiles and one of
    them has a `fee` receipt. A fee whose `beneficiary_role` is bound to a
    product is received by that product, so that product is the one asked
    for the receipt: a receipt at the other product of the vendor is not
    one, and neither is one at the product that accrues the fee."""
    def world(named: tuple[str, str], with_receipt: tuple[str, str]) -> dict:
        data = _fixture_data()
        assert not _profile_of(data, *ACQUIRER).get("settlement_payment_policies")
        other = _second_product_on_its_own_profile(data, ACQUIRER)
        assert with_receipt in (ACQUIRER, other) and named in (ACQUIRER, other)
        _receipts_for(data, with_receipt, ("fee",))
        _roles(data, *ISSUER)[OTHER_PARTY] = {"product_id": named[1]}
        _probe_fee(data, beneficiary_role=OTHER_PARTY, beneficiary_product_role=None,
                   payer_role="ctx.instrument")
        return data

    second = (ACQUIRER[0], ACQUIRER[1] + "_2")
    assert _product(_fixture_data(), *ISSUER)["fee_claim_ref"], "the accruing product has a receipt"
    for named, name in ((ACQUIRER, "first"), (second, "second")):
        _load(tmp_path, world(named, with_receipt=named), f"{name}_named_and_receives.yaml")
        elsewhere = second if named == ACQUIRER else ACQUIRER
        exc = _error(tmp_path, world(named, with_receipt=elsewhere), f"{name}_named_only.yaml")
        assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
        assert f"product '{named[1]}'" in exc.message and "fee_probe" in exc.message


def test_a_fee_whose_product_role_names_another_vendors_product_is_rejected(tmp_path):
    """`beneficiary_role` names a vendor and `beneficiary_product_role` a
    product that vendor does not own (decision 101). The side is wrong
    however many products the vendor owns and whatever receipts they have:
    a vendor with one product may be named by agent only, and once the side
    names a product it is that vendor's."""
    def world(products: int, receipts: tuple[str, ...]) -> dict:
        data = _fixture_data()
        _other_party_by_agent(data, receipts)
        _roles(data, *ISSUER)["other_product"] = {"product_id": SCHEME[1]}
        _probe_fee(data, beneficiary_role=OTHER_PARTY, beneficiary_product_role="other_product",
                   payer_role="ctx.instrument")
        if products == 2:
            _second_product(data, ACQUIRER)
        return data

    for products in (1, 2):
        for receipts in (("fee",), ()):
            exc = _error(tmp_path, world(products, receipts), f"{products}_{len(receipts)}.yaml")
            assert exc.code == "E_INVOICE_PARTY_PRODUCT_INVALID", (products, receipts)
            assert ACQUIRER[0] in exc.message and SCHEME[1] in exc.message
            assert "fee_probe" in exc.message and "beneficiary_role" in exc.message


def test_a_demand_whose_creditor_role_names_a_product_nobody_owns_is_rejected(tmp_path):
    """The rail binds the role it names itself by to a product id no vendor
    owns. A product no vendor owns is a product the vendor of the side does
    not own, with one product under the rail's vendor as with two: the
    product that accrues the demand does not stand in for the one the side
    names, and neither does the vendor's only product."""
    data = _fixture_data()
    assert _demand(data, RAIL, "sd_load_pop_to_rail")["creditor_role"] == "self_agent"
    _roles(data, *RAIL)["self_agent"] = {"product_id": "no_such_product"}
    for name in ("one_product.yaml", "two_products.yaml"):
        exc = _error(tmp_path, data, name)
        assert exc.code == "E_INVOICE_PARTY_PRODUCT_INVALID"
        assert "no_such_product" in exc.message and "creditor_role" in exc.message
        _second_product(data, RAIL)


def test_the_instrument_of_the_chain_does_not_stand_in_for_the_product_a_fee_names(tmp_path):
    """On the walk: the scheme's fee is for the vendor of the instrument
    (`ctx.instrument`) and its `beneficiary_product_role` names a product
    of another vendor. With one card as with two the side names a product
    the issuer's vendor does not own, though the card of the chain has a
    fee claim."""
    def world(cards: int) -> dict:
        data = _fixture_data()
        if cards == 2:
            _two_cards(data)
        _roles(data, *SCHEME)["other_product"] = {"product_id": PROCESSOR[1]}
        _scheme_fee(data, beneficiary_role="ctx.instrument", beneficiary_product_role="other_product",
                    payer_role="self_product")
        return data

    assert _product(_fixture_data(), *ISSUER)["fee_claim_ref"]
    for cards in (1, 2):
        exc = _error(tmp_path, world(cards), f"{cards}_cards.yaml")
        assert exc.code == "E_INVOICE_PARTY_PRODUCT_INVALID"
        assert ISSUER[0] in exc.message and PROCESSOR[1] in exc.message
        assert "fee_walk_probe" in exc.message and "root 'Spend'" in exc.message


@pytest.mark.parametrize("selector", [
    {"agent_id": "no_such_vendor"},
    {"agent_id": "no_such_vendor", "product_id": ACQUIRER[1]},
], ids=["agent_only", "agent_with_a_product_of_the_world"])
@pytest.mark.parametrize("contract", ["fee", "demand"])
def test_a_creditor_that_is_no_party_of_the_world_has_no_receipt(tmp_path, contract, selector):
    """A creditor role bound to an agent id that is no vendor, Pop or `MAL`
    of the world: no payment to it can land. The side names no vendor, so
    the product rules of decisions 86 and 101 do not judge it, also when it
    names a product some vendor of the world owns."""
    data = _fixture_data()
    _roles(data, *ISSUER)[OTHER_PARTY] = dict(selector)
    if contract == "fee":
        _probe_fee(data, beneficiary_role=OTHER_PARTY, beneficiary_product_role=None,
                   payer_role="ctx.instrument")
    else:
        _probe_demand(data, creditor_role=OTHER_PARTY, debtor_role="product_role")
    exc = _error(tmp_path, data)
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
    assert "no_such_vendor" in exc.message


def test_a_contract_with_a_penalty_step_needs_a_fee_receipt(tmp_path):
    """Spec 33 §Non-payment consequences: a `penalty` step issues a fee
    invoice from the creditor of the contract, so a settlement-demand
    creditor that authors one needs a receipt for `fee` as well."""
    data = _fixture_data()
    demand = _demand(data, SCHEME, "sd_scheme_purchase_clearing")
    demand["non_payment_sequence"] = [{
        "event_type": "penalty", "text": "late settlement", "date_policy": "same_day",
        "penalty_fee_id": "fee_late_settlement",
        "fixed_amount": {"amount": 5.0, "currency": "USD"},
    }]
    _load(tmp_path, data, "with_fee_receipt.yaml")
    _drop_policy(data, SCHEME, "fee")
    # The scheme's own fee is taken out, with the posting it triggers, so the
    # penalty is all that needs the receipt.
    _profile_of(data, *SCHEME)["fee_sequences"] = []
    _profile_of(data, *SCHEME)["posting_rules"] = []
    exc = _error(tmp_path, data)
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
    assert "sd_scheme_purchase_clearing" in exc.message and "'fee'" in exc.message


# ================================================================ criterion 27, decision 86

def _fee_beneficiary(data: dict) -> None:
    _probe_fee(data, beneficiary_role=OTHER_PARTY, beneficiary_product_role=None,
               payer_role="ctx.instrument")


def _fee_payer(data: dict) -> None:
    _probe_fee(data, payer_role=OTHER_PARTY)


def _demand_creditor(data: dict) -> None:
    _probe_demand(data, creditor_role=OTHER_PARTY, debtor_role="product_role")


def _demand_debtor(data: dict) -> None:
    _probe_demand(data, creditor_role="product_role", debtor_role=OTHER_PARTY)


VENDOR_SIDES = [
    ("beneficiary_role", _fee_beneficiary),
    ("payer_role", _fee_payer),
    ("creditor_role", _demand_creditor),
    ("debtor_role", _demand_debtor),
]


@pytest.mark.parametrize("side,author", VENDOR_SIDES, ids=[s for s, _ in VENDOR_SIDES])
def test_a_side_naming_only_a_vendor_with_two_products_is_rejected(tmp_path, side, author):
    """Criterion 27, first half, for each vendor side of a fee and of a
    settlement demand."""
    data = _fixture_data()
    _other_party_by_agent(data)
    author(data)
    _second_product(data, ACQUIRER)
    exc = _error(tmp_path, data)
    assert exc.code == "E_INVOICE_PARTY_PRODUCT_MISSING"
    assert side in exc.message and OTHER_PARTY in exc.message and ACQUIRER[0] in exc.message
    assert ISSUER[1] in exc.message, "the product whose binding names the vendor alone"


@pytest.mark.parametrize("side,author", VENDOR_SIDES, ids=[s for s, _ in VENDOR_SIDES])
def test_a_vendor_with_one_product_may_be_named_by_agent_only(tmp_path, side, author):
    """Criterion 27, second half."""
    data = _fixture_data()
    _other_party_by_agent(data)
    author(data)
    assert len(_vendor(data, ACQUIRER[0])["products"]) == 1
    _load(tmp_path, data)


@pytest.mark.parametrize("side,author", VENDOR_SIDES, ids=[s for s, _ in VENDOR_SIDES])
def test_a_side_that_names_the_product_of_a_vendor_with_two_products_loads(tmp_path, side, author):
    """The same worlds load once the side names the product: the payer of a
    fee and the sides of a demand through a role bound to the product, the
    beneficiary of a fee through `beneficiary_product_role`."""
    data = _fixture_data()
    _other_party_by_agent(data)
    author(data)
    _second_product(data, ACQUIRER)
    if side == "beneficiary_role":
        _roles(data, *ISSUER)["other_product"] = {"product_id": ACQUIRER[1]}
        fee = next(f for f in _fees(_profile_of(data, *ISSUER)) if f["fee_id"] == "fee_probe")
        fee["beneficiary_product_role"] = "other_product"
    else:
        _roles(data, *ISSUER)[OTHER_PARTY] = {"product_id": ACQUIRER[1]}
    _load(tmp_path, data)


def _beneficiary_bound_to_its_product(data: dict) -> None:
    """The processor's vendor owns two products; each binds the role its
    fees name the beneficiary by to itself."""
    second = _second_product(data, PROCESSOR)
    for product_id in (PROCESSOR[1], second):
        _roles(data, PROCESSOR[0], product_id)["self_agent"] = {"product_id": product_id}


def _beneficiary_local(data: dict) -> None:
    second = _second_product(data, PROCESSOR)
    for product_id in (PROCESSOR[1], second):
        _roles(data, PROCESSOR[0], product_id)["self_agent"] = {"local": True}


def _beneficiary_is_the_instrument(data: dict) -> None:
    """A fee the scheme accrues for the instrument of the chain; the
    issuer's vendor owns two cards."""
    _two_cards(data)
    _scheme_fee(data, beneficiary_role="ctx.instrument", beneficiary_product_role=None,
                payer_role="self_product")


def _beneficiary_is_upstream(data: dict) -> None:
    """A fee the scheme accrues for the product that handed it the intent,
    the acquirer, whose vendor owns two products."""
    _receipts_for(data, ACQUIRER, ("fee",))
    _second_product(data, ACQUIRER)
    _scheme_fee(data, beneficiary_role="ctx.upstream", beneficiary_product_role=None,
                payer_role="self_product")


BENEFICIARY_NAMES_ITS_PRODUCT = [
    ("product_id", PROCESSOR, _beneficiary_bound_to_its_product),
    ("local", PROCESSOR, _beneficiary_local),
    ("ctx.instrument", SCHEME, _beneficiary_is_the_instrument),
    ("ctx.upstream", SCHEME, _beneficiary_is_upstream),
]


@pytest.mark.parametrize("form,accrues_at,author", BENEFICIARY_NAMES_ITS_PRODUCT,
                         ids=[f for f, _, _ in BENEFICIARY_NAMES_ITS_PRODUCT])
def test_a_beneficiary_role_that_names_a_product_needs_no_beneficiary_product_role(
        tmp_path, form, accrues_at, author):
    """Spec 50: the error is a side that names a vendor with more than one
    product and does not name the product. A `beneficiary_role` that
    resolves to a product names it, as the same reference does on the payer
    side and on the sides of a demand: a role bound `{ product_id }`,
    `{ local: true }` (the product that accrues the fee), `ctx.instrument`,
    `ctx.upstream`. No `beneficiary_product_role` is authored."""
    data = _fixture_data()
    author(data)
    for fee in _fees(_profile_of(data, *accrues_at)):
        if form in ("product_id", "local"):
            del fee["beneficiary_product_role"]
    probed = [f for f in _fees(_profile_of(data, *accrues_at))
              if "beneficiary_product_role" not in f]
    assert probed and all(
        f["beneficiary_role"] == ("self_agent" if form in ("product_id", "local") else form)
        for f in probed)
    _load(tmp_path, data)


def test_a_beneficiary_product_role_that_names_only_the_vendor_does_not_name_the_product(tmp_path):
    """Both roles of the beneficiary side resolve to the vendor alone."""
    data = _fixture_data()
    _other_party_by_agent(data)
    _probe_fee(data, beneficiary_role=OTHER_PARTY, beneficiary_product_role=OTHER_PARTY,
               payer_role="ctx.instrument")
    _load(tmp_path, data, "one_product.yaml")
    _second_product(data, ACQUIRER)
    exc = _error(tmp_path, data)
    assert exc.code == "E_INVOICE_PARTY_PRODUCT_MISSING"
    assert "beneficiary_role" in exc.message and ACQUIRER[0] in exc.message


def _walk_beneficiary(data: dict, role: str) -> None:
    _scheme_fee(data, beneficiary_role=role, beneficiary_product_role=None, payer_role="self_product")


def _walk_payer(data: dict, role: str) -> None:
    _scheme_fee(data, payer_role=role)


def _walk_creditor(data: dict, role: str) -> None:
    _scheme_demand(data, creditor_role=role, debtor_role="self_product")


def _walk_debtor(data: dict, role: str) -> None:
    _scheme_demand(data, creditor_role="self_product", debtor_role=role)


WALK_SIDES = [
    ("beneficiary_role", _walk_beneficiary),
    ("payer_role", _walk_payer),
    ("creditor_role", _walk_creditor),
    ("debtor_role", _walk_debtor),
]


@pytest.mark.parametrize("side,author", WALK_SIDES, ids=[s for s, _ in WALK_SIDES])
def test_a_side_resolved_on_the_walk_to_a_vendor_alone_is_rejected(tmp_path, side, author):
    """Criterion 27 for a side that is a context reference. The card binds
    `other_party` to a vendor by agent only; the scheme names that party as
    `ctx.instrument.other_party`, which resolves only for an instrument, on
    the static route walk. One product: loads. Two products: the side names
    the vendor alone. Bound to the product: loads."""
    role = f"ctx.instrument.{OTHER_PARTY}"

    def world(products: int) -> dict:
        data = _fixture_data()
        _other_party_by_agent(data)
        author(data, role)
        if products == 2:
            _second_product(data, ACQUIRER)
        return data

    _load(tmp_path, world(1), "one_product.yaml")
    exc = _error(tmp_path, world(2))
    assert exc.code == "E_INVOICE_PARTY_PRODUCT_MISSING"
    assert side in exc.message and role in exc.message and ACQUIRER[0] in exc.message
    assert SCHEME[1] in exc.message and "root 'Spend'" in exc.message
    named = world(2)
    _roles(named, *ISSUER)[OTHER_PARTY] = {"product_id": ACQUIRER[1]}
    _load(tmp_path, named, "named.yaml")


def test_the_payer_a_fee_implies_names_its_product_too(tmp_path):
    """Spec 40 §Intent of `payer_role`: a fee that authors no `payer_role`
    is paid by the role the product binds under that name, when it binds
    one. That side is a vendor side like an authored one."""
    def world(selector: dict | None, products: int) -> dict:
        data = _fixture_data()
        _other_party_by_agent(data)
        fee = _probe_fee(data, payer_role=None)
        assert "payer_role" not in fee
        if selector is not None:
            _roles(data, *ISSUER)["payer_role"] = selector
        if products == 2:
            _second_product(data, ACQUIRER)
        return data

    by_agent = {"agent_id": ACQUIRER[0]}
    _load(tmp_path, world(by_agent, 1), "one_product.yaml")
    _load(tmp_path, world({"product_id": ACQUIRER[1]}, 2), "named.yaml")
    exc = _error(tmp_path, world(by_agent, 2))
    assert exc.code == "E_INVOICE_PARTY_PRODUCT_MISSING"
    assert "fee_probe" in exc.message and "payer_role" in exc.message and ACQUIRER[0] in exc.message


def test_the_own_sides_of_a_vendor_that_gains_a_second_product_name_the_product(tmp_path):
    """The shipped rail names itself by agent only on its load demand. With
    a second product under the rail's vendor that side is rejected; bound to
    the rail product it loads."""
    data = _fixture_data()
    assert _roles(data, *RAIL)["self_agent"] == {"agent_id": RAIL[0]}
    second = _second_product(data, RAIL)
    exc = _error(tmp_path, data)
    assert exc.code == "E_INVOICE_PARTY_PRODUCT_MISSING"
    assert "self_agent" in exc.message and RAIL[0] in exc.message
    for product_id in (RAIL[1], second):
        _roles(data, RAIL[0], product_id)["self_agent"] = {"product_id": product_id}
    _load(tmp_path, data)


# ================================================================ criterion 30, decisions 90 and 91

def _without_money_section(data: dict) -> dict:
    """The fixture as a world with no `money` section: every money-typed
    Pop field is authored as a plain number."""
    def plain(value):
        if isinstance(value, dict) and set(value) == {"amount", "currency"}:
            return value["amount"]
        if isinstance(value, dict):
            return {k: plain(v) for k, v in value.items()}
        if isinstance(value, list):
            return [plain(v) for v in value]
        return value

    del data["money"]
    data["world"]["pops"] = plain(data["world"]["pops"])
    return data


def test_an_opening_claim_row_in_a_world_with_no_money_section_is_rejected(tmp_path):
    """Criterion 30, first half (decision 90). The row carries a currency
    code and its amounts are covered by the custodian's cash, so this is the
    only rule the world breaks."""
    data = _without_money_section(_fixture_data())
    rows = _custodian(data)["deposit_opening_balances"]
    assert rows and all(row["currency"] == "USD" for row in rows)
    exc = _error(tmp_path, data)
    assert exc.code == "E_CLAIM_OPENING_CURRENCY_INVALID"
    assert "money" in exc.message


def test_a_world_with_no_money_section_and_no_opening_row_loads(tmp_path):
    data = _without_money_section(_fixture_data())
    del _custodian(data)["deposit_opening_balances"]
    _load(tmp_path, data, "omitted.yaml")
    _custodian(data)["deposit_opening_balances"] = []
    _load(tmp_path, data, "empty.yaml")


NON_CUSTODIANS = [ISSUER, RAIL, SCHEME, PROCESSOR, ACQUIRER, CHANNEL]


@pytest.mark.parametrize("party", NON_CUSTODIANS, ids=[p[1] for p in NON_CUSTODIANS])
def test_an_authored_empty_opening_list_on_a_non_custodian_is_rejected(tmp_path, party):
    """Criterion 30, second half (decision 91): the key is authored, with an
    empty list."""
    data = _fixture_data()
    assert _product(data, *party)["product_class"] != "CustodianProduct"
    _product(data, *party)["deposit_opening_balances"] = []
    exc = _error(tmp_path, data)
    assert exc.code == "E_DEPOSIT_OPENING_INVALID"
    assert party[1] in exc.message


def test_an_authored_opening_row_on_a_non_custodian_is_rejected(tmp_path):
    data = _fixture_data()
    _product(data, *ISSUER)["deposit_opening_balances"] = [
        {"holder_id": "pop_main", "claim_ref": "own_funds", "opening_amount": 0.0, "currency": "USD"}]
    assert _error(tmp_path, data).code == "E_DEPOSIT_OPENING_INVALID"


def test_an_omitted_opening_list_on_a_non_custodian_loads(tmp_path):
    data = _fixture_data()
    for party in NON_CUSTODIANS:
        assert "deposit_opening_balances" not in _product(data, *party)
    cfg, _ = _load(tmp_path, data)
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            if not product.is_custodian:
                assert product.deposit_opening_balances == []
                assert "deposit_opening_balances" not in product.model_fields_set


def test_an_empty_opening_list_on_a_custodian_is_allowed(tmp_path):
    """The key belongs to a `CustodianProduct`. A custodian that holds no
    claim at the start authors it empty or omits it."""
    data = _fixture_data()
    _product(data, *BANK)["deposit_opening_balances"] = []
    cfg, _ = _load(tmp_path, data, "empty.yaml")
    bank = next(p for v in cfg.world.vendor_agents for p in v.products if p.is_custodian)
    assert bank.deposit_opening_balances == []
    del _product(data, *BANK)["deposit_opening_balances"]
    _load(tmp_path, data, "omitted.yaml")


@pytest.mark.parametrize("path", [DEFAULT_CONFIG, FIXTURE], ids=lambda p: p.name)
def test_normalize_output_loads_and_carries_the_key_on_custodians_only(path):
    """Decision 91 for the World Builder: the normalized document of a
    shipped world does not author `deposit_opening_balances` on a
    non-custodian, so it loads again."""
    text = path.read_text(encoding="utf-8")
    assert validate_yaml_string(text).valid
    report = normalize_yaml_string(text)
    assert report.valid and report.revalidates
    normalized = yamlio.load(report.normalized_yaml)
    carried = {p["product_id"]: p["product_class"]
               for v in normalized["world"]["vendor_agents"] for p in v["products"]
               if "deposit_opening_balances" in p}
    assert carried and set(carried.values()) == {"CustodianProduct"}
    original = yamlio.load(text)
    assert _custodian(normalized)["deposit_opening_balances"] == _custodian(original)["deposit_opening_balances"]
    cfg, _ = load_config_from_string(report.normalized_yaml)
    assert cfg.pipeline is not None
    # Normalizing the normalized document changes nothing.
    assert normalize_yaml_string(report.normalized_yaml).normalized_yaml == report.normalized_yaml


# ================================================================ decision 89, validation order

def test_a_correspondent_of_another_class_is_reported_before_its_claims(tmp_path):
    """`correspondent_product` names the rail, which is no custodian. The
    issuer's claims then stand at no custodian and its claim refs match
    nothing there; one code is reported, `E_CUSTODIAN_INVALID`."""
    data = _fixture_data()
    _roles(data, *ISSUER)["correspondent_product"] = {"product_id": RAIL[1]}
    alone = copy.deepcopy(data)
    assert _error(tmp_path, alone, "alone.yaml").code == "E_CUSTODIAN_INVALID"
    _product(data, *ISSUER)["settlement_claim_ref"] = {
        "custodian_role": "correspondent_product", "claim_ref": "no_such_claim"}
    assert _error(tmp_path, data).code == "E_CUSTODIAN_INVALID"


def test_an_unbound_correspondent_is_reported_before_a_claim_ref_that_matches_nothing(tmp_path):
    data = _fixture_data()
    _product(data, *ISSUER)["settlement_claim_ref"] = {
        "custodian_role": "correspondent_product", "claim_ref": "no_such_claim"}
    assert _error(tmp_path, data, "claim_ref.yaml").code == "E_CLAIM_REF_INVALID"
    del _roles(data, *ISSUER)["correspondent_product"]
    assert _error(tmp_path, data).code == "E_CORRESPONDENT_UNBOUND"


def test_a_pop_row_wrong_in_currency_and_amount_reports_the_currency(tmp_path):
    """The default world's banked Pop has an opening row at its custodian."""
    data = _default_data()
    pop = next(p for p in data["world"]["pops"] if p["own_funds"].get("custodian_product"))
    row = next(r for r in _custodian(data)["deposit_opening_balances"]
               if r["holder_id"] == pop["pop_id"])
    row["opening_amount"] += 1.0
    assert _error(tmp_path, data, "amount.yaml").code == "E_POP_CLAIM_OPENING_INVALID"
    row["currency"] = "EUR"
    assert _error(tmp_path, data).code == "E_CLAIM_OPENING_CURRENCY_INVALID"


def test_a_row_that_overdraws_the_custodian_and_is_in_another_currency_reports_the_currency(tmp_path):
    data = _fixture_data()
    row = _custodian(data)["deposit_opening_balances"][0]
    row["opening_amount"] *= 1000.0
    assert _error(tmp_path, data, "amount.yaml").code == "E_CUSTODIAN_CASH_SHORT"
    row["currency"] = "EUR"
    assert _error(tmp_path, data).code == "E_CLAIM_OPENING_CURRENCY_INVALID"


# ================================================================ postings triggered by a demand id

def _demand_triggered_postings(data: dict) -> dict[str, dict]:
    profile = _profile_of(data, *ISSUER)
    demand_ids = {d["settlement_demand_id"] for d in _demands(profile)}
    return {r["trigger_id"]: r for r in profile["posting_rules"] if r["trigger_id"] in demand_ids}


@pytest.mark.parametrize("path", [DEFAULT_CONFIG, FIXTURE], ids=lambda p: p.name)
def test_a_posting_rule_triggered_by_a_settlement_demand_id_loads(path):
    """Spec 50 §Money storage: a settlement demand id is a known trigger of
    a posting rule. Both shipped worlds author such postings at the issuer."""
    data = yamlio.load(path.read_text(encoding="utf-8"))
    assert set(_demand_triggered_postings(data)) == {LOAD_DEMAND_AT_ISSUER, WITHDRAW_DEMAND}
    load_config(path)


@pytest.mark.parametrize("demand_id", [LOAD_DEMAND_AT_ISSUER, WITHDRAW_DEMAND])
@pytest.mark.parametrize("end", ["source_ledger_ref", "destination_ledger_ref"])
def test_a_demand_triggered_posting_with_an_undefined_ledger_ref_is_rejected(tmp_path, demand_id, end):
    data = _fixture_data()
    _demand_triggered_postings(data)[demand_id][end] = "no_such_ledger"
    exc = _error(tmp_path, data)
    assert exc.code == "E_LEDGER_REF_NOT_FOUND"
    assert "no_such_ledger" in exc.message


def test_the_ledger_a_paid_withdrawal_posts_to_must_be_declared(tmp_path):
    """The posting triggered by `sd_withdraw_issuer_to_rail` credits the
    ledger the issuer profile declares for paid withdrawals."""
    data = _fixture_data()
    rule = _demand_triggered_postings(data)[WITHDRAW_DEMAND]
    profile = _profile_of(data, *ISSUER)
    profile["ledger_construction"] = [l for l in profile["ledger_construction"]
                                      if l["ledger_ref"] != rule["destination_ledger_ref"]]
    exc = _error(tmp_path, data)
    assert exc.code == "E_LEDGER_REF_NOT_FOUND"
    assert rule["destination_ledger_ref"] in exc.message


@pytest.mark.parametrize("demand_id,root", [(LOAD_DEMAND_AT_ISSUER, "Load"), (WITHDRAW_DEMAND, "Withdraw")])
def test_the_static_walk_resolves_the_ledgers_of_a_demand_triggered_posting(tmp_path, demand_id, root):
    """The static walk of `Load` includes the posting triggered by
    `sd_load_rail_to_issuer`, and the walk of `Withdraw` the posting
    triggered by `sd_withdraw_issuer_to_rail`: a reference in the path of a
    ledger such a posting names is resolved in the context of that root.
    The probe is a second posting on the same demand: the posting that
    credits `customer_funds` from a paid load is part of what an instrument
    with a balance container must author (decision 96), so it stays."""
    data = _fixture_data()
    profile = _profile_of(data, *ISSUER)
    profile["ledger_construction"].append(
        {"ledger_ref": "probe_ledger",
         "path_pattern": "[Funds][{ctx.instrument.no_such_role}][Probe]"})
    # Declared and named by no posting, the ledger is not walked.
    _load(tmp_path, data, "unused.yaml")
    profile["posting_rules"].append(
        {**_demand_triggered_postings(data)[demand_id], "destination_ledger_ref": "probe_ledger"})
    exc = _error(tmp_path, data)
    assert exc.code == "E_PIPELINE_CONTEXT_REF_UNRESOLVED"
    assert demand_id in exc.message and f"root '{root}'" in exc.message


@pytest.mark.parametrize("path", [DEFAULT_CONFIG, FIXTURE], ids=lambda p: p.name)
def test_the_world_builder_graphs_a_demand_triggered_posting_from_its_demand(path):
    """Analyze links each posting to the settlement demand that triggers it
    and to the ledgers it names, with no reference left unresolved."""
    text = path.read_text(encoding="utf-8")
    report = analyze_yaml_string(text).to_dict()
    assert report["valid"] and report["errors"] == [] and report["unresolved_refs"] == []
    data = yamlio.load(text)
    profile_id = _product(data, *ISSUER)["pipeline_profile_id"]
    view = next(v for v in report["pipeline_views"] if v["profile_id"] == profile_id)
    nodes = {n["id"]: n for n in view["nodes"]}
    for edge in view["edges"]:
        assert edge["source"] in nodes and edge["target"] in nodes
    postings = {n["attrs"]["trigger_id"]: n["id"] for n in view["nodes"] if n["kind"] == "pv_posting"}
    for demand_id, rule in _demand_triggered_postings(data).items():
        posting = postings[demand_id]
        triggers = [e["source"] for e in view["edges"]
                    if e["kind"] == "pv_triggers_posting" and e["target"] == posting]
        assert [nodes[t]["kind"] for t in triggers] == ["pv_settlement_demand"]
        assert not nodes[triggers[0]]["attrs"].get("external")
        ledgers = {e["kind"]: (e["source"] if e["kind"] == "pv_posts_from" else e["target"])
                   for e in view["edges"]
                   if posting in (e["source"], e["target"]) and e["kind"] in ("pv_posts_from", "pv_posts_to")}
        assert nodes[ledgers["pv_posts_from"]]["label"] == rule["source_ledger_ref"]
        assert nodes[ledgers["pv_posts_to"]]["label"] == rule["destination_ledger_ref"]
        assert nodes[ledgers["pv_posts_from"]]["kind"] == nodes[ledgers["pv_posts_to"]]["kind"] == "pv_ledger"


# ================================================================ criterion 33, decision 96

def _rename_in(node, old: str, new: str):
    """`node` with every string value equal to `old` replaced by `new`."""
    if isinstance(node, dict):
        return {k: _rename_in(v, old, new) for k, v in node.items()}
    if isinstance(node, list):
        return [_rename_in(v, old, new) for v in node]
    return new if node == old else node


def _no_customer_funds_ledger(data: dict, party: tuple[str, str] = ISSUER) -> None:
    """The profile keeps the same ledger under another ref, so every posting
    still names a declared ledger; none is `customer_funds`. The other ref
    only begins with that token: the ledger is found by its exact ref."""
    profile = _profile_of(data, *party)
    for key in ("ledger_construction", "posting_rules", "ledger_value_container_map"):
        if key in profile:
            profile[key] = _rename_in(profile[key], "customer_funds", "customer_funds_of_holders")


def _customer_funds_ledger(data: dict, party: tuple[str, str]) -> dict:
    ledger, = [l for l in _profile_of(data, *party)["ledger_construction"]
               if l["ledger_ref"] == "customer_funds"]
    assert "[{ctx.holder}]" in ledger["path_pattern"]
    return ledger


def _customer_funds_path_without_holder(data: dict, party: tuple[str, str] = ISSUER) -> None:
    ledger = _customer_funds_ledger(data, party)
    ledger["path_pattern"] = ledger["path_pattern"].replace("[{ctx.holder}]", "")


def _customer_funds_path_per_pop_not_per_holder(data: dict, party: tuple[str, str] = ISSUER) -> None:
    """`{ctx.pop}` is allowed in a ledger path (spec 40) and is not the
    placeholder the rule asks for."""
    ledger = _customer_funds_ledger(data, party)
    ledger["path_pattern"] = ledger["path_pattern"].replace("{ctx.holder}", "{ctx.pop}")


def _customer_funds_declared_again_without_holder(data: dict, party: tuple[str, str] = ISSUER) -> None:
    """A second declaration of the ref, after the per-holder one, with a
    product-wide path. A posting reads one path per ref, the last declared
    (`PipelineExecutor._maybe_post`), so this ledger is not per holder."""
    ledger = _customer_funds_ledger(data, party)
    _profile_of(data, *party)["ledger_construction"].append(
        {**ledger, "path_pattern": ledger["path_pattern"].replace("[{ctx.holder}]", "")})


def _customer_funds_declared_first_without_holder(data: dict, party: tuple[str, str] = ISSUER) -> None:
    """The same two declarations in the other order."""
    ledger = _customer_funds_ledger(data, party)
    _profile_of(data, *party)["ledger_construction"].insert(
        0, {**ledger, "path_pattern": ledger["path_pattern"].replace("[{ctx.holder}]", "")})


def _load_credit_posting(data: dict, party: tuple[str, str] = ISSUER) -> dict:
    posting, = [r for r in _profile_of(data, *party)["posting_rules"]
                if r["trigger_id"] == LOAD_DEMAND_AT_ISSUER]
    assert (posting["source_ledger_ref"], posting["destination_ledger_ref"]) == (
        "settlement_funds", "customer_funds")
    return posting


def _no_load_credit_posting(data: dict, party: tuple[str, str] = ISSUER) -> None:
    _profile_of(data, *party)["posting_rules"].remove(_load_credit_posting(data, party))


def _load_credit_from_another_ledger(data: dict, party: tuple[str, str] = ISSUER) -> None:
    _load_credit_posting(data, party)["source_ledger_ref"] = "withdrawn_funds"


def _load_credit_to_another_ledger(data: dict, party: tuple[str, str] = ISSUER) -> None:
    _load_credit_posting(data, party)["destination_ledger_ref"] = "withdrawn_funds"


def _load_credit_on_another_trigger(data: dict, party: tuple[str, str] = ISSUER) -> None:
    _load_credit_posting(data, party)["trigger_id"] = WITHDRAW_DEMAND


CUSTOMER_FUNDS_LEDGER_DEFECTS = [
    ("no_ledger", _no_customer_funds_ledger),
    ("path_without_holder", _customer_funds_path_without_holder),
    ("path_per_pop_not_per_holder", _customer_funds_path_per_pop_not_per_holder),
    ("declared_again_without_holder", _customer_funds_declared_again_without_holder),
    ("declared_first_without_holder", _customer_funds_declared_first_without_holder),
    ("no_load_credit_posting", _no_load_credit_posting),
    ("load_credit_from_another_ledger", _load_credit_from_another_ledger),
    ("load_credit_to_another_ledger", _load_credit_to_another_ledger),
    ("load_credit_on_another_trigger", _load_credit_on_another_trigger),
]


@pytest.mark.parametrize("world", [_fixture_data, _default_data], ids=["fixture", "default"])
@pytest.mark.parametrize("defect,mutate", CUSTOMER_FUNDS_LEDGER_DEFECTS,
                         ids=[d for d, _ in CUSTOMER_FUNDS_LEDGER_DEFECTS])
def test_an_instrument_with_a_balance_container_keeps_customer_funds_per_holder(
        tmp_path, world, defect, mutate):
    """Criterion 33: the profile of an instrument with a balance container
    declares `customer_funds`, the path of that ledger contains
    `{ctx.holder}`, and a posting triggered by `sd_load_rail_to_issuer`
    credits it from `settlement_funds`. A world that misses any of the three
    is rejected."""
    data = world()
    assert _product(data, *ISSUER)["balance_container_ref"]
    mutate(data)
    exc = _error(tmp_path, data)
    assert exc.code == "E_CUSTOMER_FUNDS_LEDGER_INVALID", (defect, exc.message)
    assert ISSUER[1] in exc.message and "customer_funds" in exc.message


def test_the_customer_funds_ledger_is_found_by_its_exact_ref(tmp_path):
    """A ledger whose ref only begins with `customer_funds` is not that
    ledger: the profile is reported as declaring none."""
    data = _fixture_data()
    _no_customer_funds_ledger(data)
    exc = _error(tmp_path, data)
    assert exc.code == "E_CUSTOMER_FUNDS_LEDGER_INVALID"
    assert "declares no 'customer_funds' ledger" in exc.message


def test_customer_funds_declared_twice_per_holder_loads(tmp_path):
    """The rule is on the paths, not on how often the ref is declared: no
    code rejects a ledger ref declared twice, and two per-holder paths keep
    the ledger per holder."""
    data = _fixture_data()
    ledger = _customer_funds_ledger(data, ISSUER)
    _profile_of(data, *ISSUER)["ledger_construction"].append(dict(ledger))
    _load(tmp_path, data)


@pytest.mark.parametrize("defect,mutate", CUSTOMER_FUNDS_LEDGER_DEFECTS,
                         ids=[d for d, _ in CUSTOMER_FUNDS_LEDGER_DEFECTS])
def test_every_instrument_with_a_balance_container_is_asked_for_the_ledger(tmp_path, defect, mutate):
    """Two cards that hold balances, each on a profile of its own. The
    first card's profile is whole; the defect is in the second card's
    profile only, and the world is rejected for that card."""
    data = _fixture_data()
    second = (ISSUER[0], _two_cards(data))
    own = copy.deepcopy(_profile_of(data, *ISSUER))
    own["pipeline_profile_id"] += "_2"
    data["pipeline"]["pipeline_profiles"].append(own)
    _product(data, *second)["pipeline_profile_id"] = own["pipeline_profile_id"]
    assert _product(data, *second)["balance_container_ref"]
    _load(tmp_path, data, "two_cards.yaml")
    mutate(data, second)
    exc = _error(tmp_path, data)
    assert exc.code == "E_CUSTOMER_FUNDS_LEDGER_INVALID", (defect, exc.message)
    assert f"'{second[1]}'" in exc.message and own["pipeline_profile_id"] in exc.message


@pytest.mark.parametrize("defect,mutate", CUSTOMER_FUNDS_LEDGER_DEFECTS,
                         ids=[d for d, _ in CUSTOMER_FUNDS_LEDGER_DEFECTS])
def test_an_instrument_with_no_balance_container_is_not_asked_for_the_ledger(tmp_path, defect, mutate):
    """The rule is on an instrument that holds balances. The same profile
    under an instrument with no balance container (and so no holder
    container, decision 84) loads."""
    data = _fixture_data()
    balance_ref = _card_without_a_balance_container(data)
    _without_holder_container(data, ISSUER, balance_ref)
    mutate(data)
    _load(tmp_path, data)


# ================================================================ criterion 35, decision 101: the product a side names

def _other_party_as(data: dict, selector: dict, receipts: tuple[str, ...] = ("fee", "settlement_demand")) -> None:
    """The issuer binds `other_party` with `selector`; the acquirer, which
    issues nothing of its own in the fixture, has a receipt per category."""
    assert not _fees(_profile_of(data, *ACQUIRER)) and not _demands(_profile_of(data, *ACQUIRER))
    _roles(data, *ISSUER)[OTHER_PARTY] = selector
    _receipts_for(data, ACQUIRER, receipts)


@pytest.mark.parametrize("products", [1, 2], ids=["one_product", "two_products"])
@pytest.mark.parametrize("side,author", VENDOR_SIDES, ids=[s for s, _ in VENDOR_SIDES])
def test_a_side_that_names_a_product_its_vendor_does_not_own_is_rejected(tmp_path, side, author, products):
    """Criterion 35: each vendor side of a fee and of a settlement demand,
    bound to a vendor together with a product of another vendor. The vendor
    owns one product or two: it may be named by agent only when it owns one,
    and once the side names a product that product is the vendor's."""
    data = _fixture_data()
    _other_party_as(data, {"agent_id": ACQUIRER[0], "product_id": SCHEME[1]})
    author(data)
    if products == 2:
        _second_product(data, ACQUIRER)
    exc = _error(tmp_path, data)
    assert exc.code == "E_INVOICE_PARTY_PRODUCT_INVALID"
    assert side in exc.message and OTHER_PARTY in exc.message
    assert ACQUIRER[0] in exc.message and SCHEME[1] in exc.message


@pytest.mark.parametrize("products", [1, 2], ids=["one_product", "two_products"])
@pytest.mark.parametrize("side,author", VENDOR_SIDES, ids=[s for s, _ in VENDOR_SIDES])
def test_a_side_that_names_a_product_no_vendor_owns_is_rejected(tmp_path, side, author, products):
    """A role bound to a product id no vendor owns names a product, and no
    vendor of the world owns it. The beneficiary of a fee then stands for
    the vendor that accrues the fee, which does not own it either."""
    data = _fixture_data()
    _other_party_as(data, {"product_id": "no_such_product"})
    author(data)
    if products == 2:
        _second_product(data, ACQUIRER)
    exc = _error(tmp_path, data)
    assert exc.code == "E_INVOICE_PARTY_PRODUCT_INVALID"
    assert side in exc.message and "no_such_product" in exc.message


@pytest.mark.parametrize("products", [1, 2], ids=["one_product", "two_products"])
@pytest.mark.parametrize("side,author", VENDOR_SIDES, ids=[s for s, _ in VENDOR_SIDES])
def test_a_side_that_names_a_vendor_with_a_product_it_owns_loads(tmp_path, side, author, products):
    data = _fixture_data()
    _other_party_as(data, {"agent_id": ACQUIRER[0], "product_id": ACQUIRER[1]})
    author(data)
    if products == 2:
        _second_product(data, ACQUIRER)
    _load(tmp_path, data)


@pytest.mark.parametrize("products", [1, 2], ids=["one_product", "two_products"])
@pytest.mark.parametrize("side,author", WALK_SIDES, ids=[s for s, _ in WALK_SIDES])
def test_a_side_resolved_on_the_walk_to_a_product_its_vendor_does_not_own_is_rejected(
        tmp_path, side, author, products):
    """Criterion 35 for a side that is a context reference: the card binds
    `other_party` to a vendor with a product of another vendor, and the
    scheme names that party as `ctx.instrument.other_party`, which resolves
    on the static route walk only."""
    role = f"ctx.instrument.{OTHER_PARTY}"
    data = _fixture_data()
    _other_party_as(data, {"agent_id": ACQUIRER[0], "product_id": PROCESSOR[1]})
    author(data, role)
    if products == 2:
        _second_product(data, ACQUIRER)
    exc = _error(tmp_path, data)
    assert exc.code == "E_INVOICE_PARTY_PRODUCT_INVALID"
    assert side in exc.message and role in exc.message
    assert ACQUIRER[0] in exc.message and PROCESSOR[1] in exc.message
    assert SCHEME[1] in exc.message and "root 'Spend'" in exc.message


@pytest.mark.parametrize("contract", ["fee", "demand"])
def test_a_creditor_that_names_an_unowned_product_is_not_a_missing_receipt(tmp_path, contract):
    """Decision 101 replaces the reading of decision 85 for this case: a
    creditor side that names a product its vendor does not own is wrong as
    a side, whether or not anything of that vendor has a receipt. A creditor
    that is no vendor, Pop or `MAL` at all still has no receipt."""
    def world(selector: dict) -> dict:
        data = _fixture_data()
        _other_party_as(data, selector, receipts=())
        if contract == "fee":
            _probe_fee(data, beneficiary_role=OTHER_PARTY, beneficiary_product_role=None,
                       payer_role="ctx.instrument")
        else:
            _probe_demand(data, creditor_role=OTHER_PARTY, debtor_role="product_role")
        return data

    unowned = _error(tmp_path, world({"agent_id": ACQUIRER[0], "product_id": SCHEME[1]}), "unowned.yaml")
    assert unowned.code == "E_INVOICE_PARTY_PRODUCT_INVALID"
    owned = _error(tmp_path, world({"agent_id": ACQUIRER[0], "product_id": ACQUIRER[1]}), "owned.yaml")
    assert owned.code == "E_CREDITOR_RECEIPT_MISSING"
    stranger = _error(tmp_path, world({"agent_id": "no_such_vendor"}), "stranger.yaml")
    assert stranger.code == "E_CREDITOR_RECEIPT_MISSING"


# ================================================================ criterion 35, decision 101: the payer of a payable fee

def test_a_payable_fee_with_no_payer_is_rejected(tmp_path):
    """Criterion 35: the fee authors no `payer_role` and the product binds
    no role of that name, so its invoice would have no payer."""
    data = _fixture_data()
    fee = _probe_fee(data, payer_role=None)
    assert "payer_role" not in fee and not fee.get("non_payable_statement")
    assert "payer_role" not in _roles(data, *ISSUER)
    exc = _error(tmp_path, data)
    assert exc.code == "E_FEE_PAYER_MISSING"
    assert "fee_probe" in exc.message and ISSUER[1] in exc.message


def test_a_payable_fee_is_paid_by_the_role_it_names_or_the_binding_of_that_name(tmp_path):
    authored = _fixture_data()
    _probe_fee(authored, payer_role="ctx.instrument")
    _load(tmp_path, authored, "authored.yaml")
    bound = _fixture_data()
    _probe_fee(bound, payer_role=None)
    _roles(bound, *ISSUER)["payer_role"] = {"product_id": ISSUER[1]}
    _load(tmp_path, bound, "bound.yaml")


def test_a_non_payable_statement_may_omit_the_payer(tmp_path):
    data = _fixture_data()
    fee = _probe_fee(data, payer_role=None)
    fee["non_payable_statement"] = True
    assert "payer_role" not in _roles(data, *ISSUER)
    _load(tmp_path, data)


def test_every_product_that_binds_the_profile_is_asked_for_the_payer(tmp_path):
    """The binding of the role `payer_role` is per product. Two cards share
    the profile; the one that binds no such role has a payable fee with no
    payer."""
    data = _fixture_data()
    second = _two_cards(data)
    _probe_fee(data, payer_role=None, beneficiary_role="product_role", beneficiary_product_role=None)
    _roles(data, *ISSUER)["payer_role"] = {"product_id": ISSUER[1]}
    exc = _error(tmp_path, data)
    assert exc.code == "E_FEE_PAYER_MISSING" and f"'{second}'" in exc.message
    _roles(data, ISSUER[0], second)["payer_role"] = {"product_id": second}
    _load(tmp_path, data, "both_bound.yaml")


# ================================================================ criterion 35, decision 102: rule triggers

RULE_SECTIONS = ["posting_rules", "asset_transfer_rules"]


def _rule_on(data: dict, party: tuple[str, str], section: str, trigger_id: str) -> dict:
    """A copy of a rule the profile of `party` already authors, under
    another trigger. The issuer's profile authors rules of both kinds."""
    profile = _profile_of(data, *party)
    rule = {**copy.deepcopy(_profile_of(data, *ISSUER)[section][0]), "trigger_id": trigger_id}
    if party != ISSUER:
        # The refs of the copied rule are the issuer's; give the profile a
        # ledger and a container of its own for them.
        if section == "posting_rules":
            profile.setdefault("ledger_construction", []).append(
                {"ledger_ref": "probe_ledger", "path_pattern": "[Probe][{self_product}]"})
            rule.update({"source_ledger_ref": "probe_ledger", "destination_ledger_ref": "probe_ledger"})
        else:
            profile.setdefault("value_container_construction", []).append(
                {"container_ref": "probe_box", "path_pattern": "[Container][{self_product}][Probe]"})
            for end in ("source_claim", "destination_claim"):
                rule.pop(end, None)
            rule.update({"source_container_ref": "probe_box", "destination_container_ref": "probe_box"})
    profile.setdefault(section, []).append(rule)
    return rule


@pytest.mark.parametrize("section", RULE_SECTIONS)
def test_a_rule_trigger_that_matches_nothing_is_rejected(tmp_path, section):
    """Criterion 35: a posting or asset-transfer `trigger_id` that is no
    intent, outgoing intent, fee or settlement demand."""
    data = _fixture_data()
    _rule_on(data, ISSUER, section, "no_such_trigger")
    exc = _error(tmp_path, data)
    assert exc.code == "E_FEE_TRIGGER_UNKNOWN"
    assert "no_such_trigger" in exc.message and section in exc.message


def _an_incoming_intent(data: dict, party: tuple[str, str]) -> str:
    return _profile_of(data, *party)["transaction_intents"][0]["intent_id"]


def _an_outgoing_intent(data: dict, party: tuple[str, str]) -> str:
    return next(d["outgoing_intent_id"] for i in _profile_of(data, *party)["transaction_intents"]
                for d in i.get("destinations", []))


@pytest.mark.parametrize("section", RULE_SECTIONS)
def test_a_rule_triggers_on_an_intent_an_outgoing_intent_a_fee_or_a_demand(tmp_path, section):
    """The triggers a rule may name, each as the run time matches it: the
    intent the product receives, an intent it sends on, a fee of its own
    profile, a settlement demand of its own profile, and a settlement
    demand of another profile, which runs the rule when that demand is paid
    (spec 40 §Demand-triggered follow-ups)."""
    base = _fixture_data()
    rail_fee = _fees(_profile_of(base, *RAIL))[0]["fee_id"]
    rail_demand = _demands(_profile_of(base, *RAIL))[0]["settlement_demand_id"]
    scheme_demand = _demands(_profile_of(base, *SCHEME))[0]["settlement_demand_id"]
    assert scheme_demand not in {d["settlement_demand_id"] for d in _demands(_profile_of(base, *RAIL))}
    triggers = {
        "incoming_intent": _an_incoming_intent(base, RAIL),
        "outgoing_intent_of_another_profile": _an_outgoing_intent(base, ACQUIRER),
        "fee_of_this_profile": rail_fee,
        "demand_of_this_profile": rail_demand,
        "demand_of_another_profile": scheme_demand,
    }
    for name, trigger_id in triggers.items():
        data = _fixture_data()
        _rule_on(data, RAIL, section, trigger_id)
        _load(tmp_path, data, f"{name}.yaml")

    # A fee of any fee sequence of the profile, not of the first one only.
    data = _fixture_data()
    profile = _profile_of(data, *RAIL)
    later = {**copy.deepcopy(_fees(profile)[0]), "fee_id": "fee_of_a_later_sequence"}
    profile["fee_sequences"].append({"sequence_id": "later_sequence", "fees": [later]})
    _rule_on(data, RAIL, section, later["fee_id"])
    _load(tmp_path, data, "fee_of_a_later_sequence.yaml")


@pytest.mark.parametrize("section", RULE_SECTIONS)
def test_a_rule_does_not_trigger_on_what_never_fires_it(tmp_path, section):
    """A stage run prices the fees of its own profile, so a fee id of
    another profile fires no rule. A `penalty_fee_id` is invoiced by the
    non-payment pass and runs no stage. The built-in demand of `MAL`
    absorption has no chain, so paying it runs no rule. None of the three
    is a fee or a settlement demand the rule matches."""
    data = _fixture_data()
    _rule_on(data, RAIL, section, SD_MAL_ABSORB)
    exc = _error(tmp_path, data, "mal_absorption.yaml")
    assert exc.code == "E_FEE_TRIGGER_UNKNOWN" and SD_MAL_ABSORB in exc.message

    other_fee = _fixtures_fee_of(SCHEME)
    data = _fixture_data()
    assert other_fee not in {f["fee_id"] for f in _fees(_profile_of(data, *RAIL))}
    _rule_on(data, RAIL, section, other_fee)
    exc = _error(tmp_path, data, "fee_of_another_profile.yaml")
    assert exc.code == "E_FEE_TRIGGER_UNKNOWN" and other_fee in exc.message

    data = _fixture_data()
    demand = _demand(data, SCHEME, "sd_scheme_purchase_clearing")
    demand["non_payment_sequence"] = [{
        "event_type": "penalty", "text": "late settlement", "date_policy": "same_day",
        "penalty_fee_id": "fee_late_settlement",
        "fixed_amount": {"amount": 5.0, "currency": "USD"},
    }]
    _load(tmp_path, data, "penalty_step.yaml")
    _rule_on(data, SCHEME, section, "fee_late_settlement")
    exc = _error(tmp_path, data, "penalty_fee_id.yaml")
    assert exc.code == "E_FEE_TRIGGER_UNKNOWN" and "fee_late_settlement" in exc.message


def _fixtures_fee_of(party: tuple[str, str]) -> str:
    return _fees(_profile_of(_fixture_data(), *party))[0]["fee_id"]


@pytest.mark.parametrize("trigger_id", RESERVED_INTENT_IDS)
@pytest.mark.parametrize("section", RULE_SECTIONS)
def test_a_rule_triggers_on_a_pop_root_id_or_a_channel_message_id(tmp_path, section, trigger_id):
    """The run time hands a Pop root id or a channel message id to the
    first product of a route as the trigger of its stages, whether or not
    any profile authors a `transaction_intents` entry for it. Each of those
    ids is an intent a rule may name, also in a world where no profile
    authors it (here the entry that did is put under another id)."""
    data = _default_data()
    for profile in data["pipeline"]["pipeline_profiles"]:
        for intent in profile.get("transaction_intents", []):
            if intent["intent_id"] == trigger_id:
                intent["intent_id"] = "Not-" + trigger_id
    declared = {i["intent_id"] for p in data["pipeline"]["pipeline_profiles"]
                for i in p["transaction_intents"]}
    outgoing = {d["outgoing_intent_id"] for p in data["pipeline"]["pipeline_profiles"]
                for i in p["transaction_intents"] for d in i.get("destinations", [])}
    assert trigger_id not in declared | outgoing
    profile = _profile_of(data, *SCHEME)
    for key in ("fee_sequences", "settlement_demand_sequences"):
        assert trigger_id not in yamlio.dump(profile.get(key, []))
    _rule_on(data, SCHEME, section, trigger_id)
    if trigger_id == "Load":
        # The bank of this world no longer forwards `Load`, which is a
        # money-storage code: the trigger checks, which run before, passed.
        assert _error(tmp_path, data).code == "E_LOAD_FUNDING_UNFORWARDED"
    else:
        _load(tmp_path, data)


def test_a_rule_on_the_root_fires_at_a_last_product_that_authors_no_entry_for_it(tmp_path):
    """The single-message channel of the fixture receives `Return` from the
    Pop. With no `transaction_intents` entry for it the channel is the last
    product of that route and still runs its stages for `Return`, so a
    posting it authors on `Return` loads; with the entry and no destination
    it loads the same."""
    def world(with_entry: bool) -> dict:
        data = _fixture_data()
        profile = _profile_of(data, *CHANNEL)
        entries = [i for i in profile["transaction_intents"] if i["intent_id"] != "Return"]
        assert len(entries) == len(profile["transaction_intents"]) - 1
        profile["transaction_intents"] = entries + (
            [{"intent_id": "Return", "destinations": []}] if with_entry else [])
        _rule_on(data, CHANNEL, "posting_rules", "Return")
        return data

    _load(tmp_path, world(with_entry=False), "no_entry.yaml")
    _load(tmp_path, world(with_entry=True), "entry.yaml")


@pytest.mark.parametrize("trigger_id", ["Spend", "Onboard", "Return-Clearing"])
def test_a_fee_or_a_demand_triggers_on_the_same_intents_as_a_rule(tmp_path, trigger_id):
    """One set of intents for every trigger of a profile: a fee and a
    settlement demand may name a Pop root id or a channel message id that
    no profile authors, as a rule may. The stage that runs the rule prices
    the fee and accrues the demand from the same triggers."""
    data = _default_data()
    profile = _profile_of(data, *SCHEME)
    _fees(profile)[0]["trigger_ids"].append(trigger_id)
    _demands(profile)[0]["trigger_ids"].append(trigger_id)
    _load(tmp_path, data)


def test_an_unknown_trigger_of_a_fee_or_a_demand_has_the_code_of_a_rule_trigger(tmp_path):
    """Spec 50 §Money storage, validation order: `E_FEE_TRIGGER_UNKNOWN` for
    a fee trigger, a settlement-demand trigger, a posting `trigger_id` or an
    asset-transfer `trigger_id`, before the money-storage checks."""
    as_fee = _default_data()
    _MONEY_STORAGE_DEFECTS[0].apply(as_fee)
    _fees(_profile_of(as_fee, *SCHEME))[0]["trigger_ids"] = ["no_such_trigger"]
    exc = _error(tmp_path, as_fee, "fee.yaml")
    assert exc.code == "E_FEE_TRIGGER_UNKNOWN" and "no_such_trigger" in exc.message

    as_demand = _default_data()
    _MONEY_STORAGE_DEFECTS[0].apply(as_demand)
    _demands(_profile_of(as_demand, *SCHEME))[0]["trigger_ids"] = ["no_such_trigger"]
    exc = _error(tmp_path, as_demand, "demand.yaml")
    assert exc.code == "E_FEE_TRIGGER_UNKNOWN" and "no_such_trigger" in exc.message
    assert "settlement demand" in exc.message


@pytest.mark.parametrize("section", RULE_SECTIONS)
def test_an_unknown_rule_trigger_is_reported_before_the_money_storage_checks(tmp_path, section):
    """Spec 50 §Money storage, validation order: the profile checks keep
    their place before the money-storage checks."""
    data = _default_data()
    _MONEY_STORAGE_DEFECTS[0].apply(data)
    _rule_on(data, ISSUER, section, "no_such_trigger")
    assert _error(tmp_path, data).code == "E_FEE_TRIGGER_UNKNOWN"


# ================================================================ criterion 36, decision 103: validation order

class _Defect:
    """One money-storage error authored into the default world: the code it
    gives alone, a token of the world that its message carries (three places
    of the order share one code), and the change that authors it."""

    def __init__(self, code: str, token: str, apply) -> None:
        self.code, self.token, self.apply = code, token, apply
        self.name = apply.__name__.lstrip("_")


D_ISSUER = ("vendor_alpha", "prod_prepaid_alpha")
D_ISSUER_2 = ("vendor_beta", "prod_prepaid_beta")


def _d_bank(data: dict) -> dict:
    return _custodian(data)


def _d_bank_profile(data: dict) -> dict:
    return _profile(data, _d_bank(data)["pipeline_profile_id"])


def _d_row(data: dict, holder_id: str, claim_ref: str) -> dict:
    return next(r for r in _d_bank(data)["deposit_opening_balances"]
                if (r["holder_id"], r["claim_ref"]) == (holder_id, claim_ref))


def _d_banked_pop(data: dict) -> dict:
    return next(p for p in data["world"]["pops"] if p["own_funds"].get("custodian_product"))


def _holder_container_on_the_scheme(data: dict) -> None:
    _profile_of(data, *SCHEME)["value_container_construction"].append(
        {"container_ref": "scheme_rows", "path_pattern": "[Container][{self_product}][Rows][{ctx.holder}]"})


def _correspondent_that_is_no_custodian(data: dict) -> None:
    _roles(data, *D_ISSUER_2)["correspondent_product"] = {"product_id": SCHEME[1]}


def _correspondent_unbound(data: dict) -> None:
    del _roles(data, *D_ISSUER)["correspondent_product"]


def _context_reference_as_custodian_role(data: dict) -> None:
    _product(data, *D_ISSUER_2)["claims"].append(
        {"claim_ref": "ctx_claim", "custodian_role": "ctx.origin"})


def _fee_claim_ref_that_matches_no_claim(data: dict) -> None:
    _product(data, *D_ISSUER)["fee_claim_ref"] = {
        "custodian_role": "correspondent_product", "claim_ref": "unmatched_claim"}


def _opening_list_on_a_non_custodian(data: dict) -> None:
    _product(data, *ACQUIRER)["deposit_opening_balances"] = []


def _claim_at_a_role_that_is_no_custodian(data: dict) -> None:
    _product(data, *PROCESSOR)["claims"] = [
        {"claim_ref": "claim_at_itself", "custodian_role": "self_product"}]


def _same_claim_ref_twice_at_one_custodian(data: dict) -> None:
    roles = _roles(data, *D_ISSUER_2)
    roles["second_correspondent"] = dict(_roles(_default_data(), *D_ISSUER_2)["correspondent_product"])
    _product(data, *D_ISSUER_2)["claims"] += [
        {"claim_ref": "twice_claim", "custodian_role": "correspondent_product"},
        {"claim_ref": "twice_claim", "custodian_role": "second_correspondent"}]


def _two_deposit_containers(data: dict) -> None:
    _d_bank_profile(data)["value_container_construction"].append(
        {"container_ref": "second_deposits", "path_pattern": "[Container][{product_role}][More][{ctx.holder}]"})


def _custodian_pays_from_its_deposits(data: dict) -> None:
    profile = _d_bank_profile(data)
    scoped, = [c["container_ref"] for c in _default_data_bank_profile()["value_container_construction"]
               if "{ctx.holder}" in c["path_pattern"]]
    profile["settlement_payment_policies"][0]["source_container_ref"] = scoped


def _default_data_bank_profile() -> dict:
    return _d_bank_profile(_default_data())


def _load_not_forwarded(data: dict) -> None:
    load, = [i for i in _d_bank_profile(data)["transaction_intents"] if i["intent_id"] == "Load"]
    load["destinations"] = []


def _opening_row_for_a_claim_nobody_declares(data: dict) -> None:
    _d_bank(data)["deposit_opening_balances"].append(
        {"holder_id": "undeclared_holder", "claim_ref": "own_funds", "opening_amount": 0.0,
         "currency": "USD"})


def _opening_row_in_another_currency(data: dict) -> None:
    _d_row(data, D_ISSUER[1], "fees")["currency"] = "EUR"


def _negative_opening_row(data: dict) -> None:
    _d_row(data, D_ISSUER_2[1], "fees")["opening_amount"] = -15000.0


def _pop_row_with_the_wrong_amount(data: dict) -> None:
    pop = _d_banked_pop(data)
    _d_row(data, pop["pop_id"], pop["own_funds"]["claim_ref"])["opening_amount"] -= 1000.0


def _custodian_cash_below_its_rows(data: dict) -> None:
    cash, = [b for b in _d_bank(data)["pipeline_role_bindings"]["value_container_balances"]
             if b["opening_amount"] > 0]
    cash["opening_amount"] = 1.0


def _load_demand_not_triggered_by_load_funding(data: dict) -> None:
    demand = _demand(data, RAIL, "sd_load_pop_to_rail")
    assert "Load-Funding" in demand["trigger_ids"]
    demand["trigger_ids"] = ["Load"]


def _transfer_end_with_a_claim_and_a_container(data: dict) -> None:
    profile = _profile_of(data, *D_ISSUER)
    rule = next(r for r in profile["asset_transfer_rules"] if "source_claim" in r)
    rule["source_container_ref"] = profile["value_container_construction"][0]["container_ref"]


def _no_customer_funds_cash_container(data: dict) -> None:
    """The issuers keep their cash under another ref: every reference still
    resolves, and no container is `customer_funds_cash_container`."""
    profile = _profile_of(data, *D_ISSUER)
    renamed = _rename_in(profile, "customer_funds_cash_container", "issuer_till")
    profile.clear()
    profile.update(renamed)
    for party in (D_ISSUER, D_ISSUER_2):
        bindings = _product(data, *party)["pipeline_role_bindings"]
        bindings["value_container_balances"] = _rename_in(
            bindings["value_container_balances"], "customer_funds_cash_container", "issuer_till")


def _no_posting_that_credits_a_paid_load(data: dict) -> None:
    profile = _profile_of(data, *D_ISSUER)
    profile["posting_rules"] = [r for r in profile["posting_rules"]
                                if r["trigger_id"] != LOAD_DEMAND_AT_ISSUER]


def _opening_balance_above_the_issuers_cash(data: dict) -> None:
    link = next(l for l in _d_banked_pop(data)["product_links"] if l["product_id"] == D_ISSUER[1])
    link["opening_balance"] = {"amount": 1000.0, "currency": "USD"}


def _side_naming_a_vendor_with_two_products(data: dict) -> None:
    """The rail names itself by agent only as the creditor of its load
    demand; its vendor gains a second product."""
    assert _roles(data, *RAIL)["self_agent"] == {"agent_id": RAIL[0]}
    assert _demand(data, RAIL, "sd_load_pop_to_rail")["creditor_role"] == "self_agent"
    _vendor(data, RAIL[0])["products"].append(
        {**copy.deepcopy(_product(_default_data(), *RAIL)), "product_id": "prod_rail_twin"})


def _side_naming_a_product_of_another_vendor(data: dict) -> None:
    _roles(data, *SCHEME)["unowned_product"] = {"product_id": ACQUIRER[1]}
    _fees(_profile_of(data, *SCHEME))[0]["beneficiary_product_role"] = "unowned_product"


def _payable_fee_with_no_payer(data: dict) -> None:
    fee = _fees(_profile_of(data, *RAIL))[0]
    assert not fee.get("non_payable_statement") and "payer_role" not in _roles(data, *RAIL)
    del fee["payer_role"]


def _creditor_with_no_receipt(data: dict) -> None:
    _drop_policy(data, RAIL, "settlement_demand")


# Spec 50 §Money storage validation set, **Validation order**: one entry per
# place of that order, in that order.
_MONEY_STORAGE_DEFECTS = [
    _Defect("E_HOLDER_CONTAINER_INVALID", "scheme_rows", _holder_container_on_the_scheme),
    _Defect("E_CUSTODIAN_INVALID", D_ISSUER_2[1], _correspondent_that_is_no_custodian),
    _Defect("E_CORRESPONDENT_UNBOUND", D_ISSUER[1], _correspondent_unbound),
    _Defect("E_PIPELINE_CONTEXT_REF_INVALID", "ctx.origin", _context_reference_as_custodian_role),
    _Defect("E_CLAIM_REF_INVALID", "unmatched_claim", _fee_claim_ref_that_matches_no_claim),
    _Defect("E_DEPOSIT_OPENING_INVALID", ACQUIRER[1], _opening_list_on_a_non_custodian),
    _Defect("E_CLAIM_CUSTODIAN_INVALID", "claim_at_itself", _claim_at_a_role_that_is_no_custodian),
    _Defect("E_CLAIM_REF_INVALID", "twice_claim", _same_claim_ref_twice_at_one_custodian),
    _Defect("E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", "found 2", _two_deposit_containers),
    _Defect("E_CUSTODIAN_CASH_MISSING", "context-scoped", _custodian_pays_from_its_deposits),
    _Defect("E_LOAD_FUNDING_UNFORWARDED", "Load-Funding", _load_not_forwarded),
    _Defect("E_CLAIM_REF_INVALID", "undeclared_holder", _opening_row_for_a_claim_nobody_declares),
    _Defect("E_CLAIM_OPENING_CURRENCY_INVALID", "EUR", _opening_row_in_another_currency),
    _Defect("E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK", "-15000", _negative_opening_row),
    _Defect("E_POP_CLAIM_OPENING_INVALID", "pop_main", _pop_row_with_the_wrong_amount),
    _Defect("E_CUSTODIAN_CASH_SHORT", "1.00", _custodian_cash_below_its_rows),
    _Defect("E_LOAD_FUNDING_UNTRIGGERED", "sd_load_pop_to_rail", _load_demand_not_triggered_by_load_funding),
    _Defect("E_CLAIM_SOURCE_INVALID", "source", _transfer_end_with_a_claim_and_a_container),
    _Defect("E_CUSTOMER_FUNDS_CASH_MISSING", "customer_funds_cash_container", _no_customer_funds_cash_container),
    _Defect("E_CUSTOMER_FUNDS_LEDGER_INVALID", "sd_load_rail_to_issuer", _no_posting_that_credits_a_paid_load),
    _Defect("E_OPENING_CASH_SHORT", "1000.00", _opening_balance_above_the_issuers_cash),
    _Defect("E_INVOICE_PARTY_PRODUCT_MISSING", RAIL[0], _side_naming_a_vendor_with_two_products),
    _Defect("E_INVOICE_PARTY_PRODUCT_INVALID", "unowned_product", _side_naming_a_product_of_another_vendor),
    _Defect("E_FEE_PAYER_MISSING", RAIL[1], _payable_fee_with_no_payer),
    _Defect("E_CREDITOR_RECEIPT_MISSING", RAIL[1], _creditor_with_no_receipt),
]

# The order as spec 50 writes it. The list above follows it place by place.
SPEC_50_MONEY_STORAGE_ORDER = [
    "E_HOLDER_CONTAINER_INVALID",
    "E_CUSTODIAN_INVALID",
    "E_CORRESPONDENT_UNBOUND",
    "E_PIPELINE_CONTEXT_REF_INVALID",
    "E_CLAIM_REF_INVALID",
    "E_DEPOSIT_OPENING_INVALID",
    "E_CLAIM_CUSTODIAN_INVALID",
    "E_CLAIM_REF_INVALID",
    "E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID",
    "E_CUSTODIAN_CASH_MISSING",
    "E_LOAD_FUNDING_UNFORWARDED",
    "E_CLAIM_REF_INVALID",
    "E_CLAIM_OPENING_CURRENCY_INVALID",
    "E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK",
    "E_POP_CLAIM_OPENING_INVALID",
    "E_CUSTODIAN_CASH_SHORT",
    "E_LOAD_FUNDING_UNTRIGGERED",
    "E_CLAIM_SOURCE_INVALID",
    "E_CUSTOMER_FUNDS_CASH_MISSING",
    "E_CUSTOMER_FUNDS_LEDGER_INVALID",
    "E_OPENING_CASH_SHORT",
    "E_INVOICE_PARTY_PRODUCT_MISSING",
    "E_INVOICE_PARTY_PRODUCT_INVALID",
    "E_FEE_PAYER_MISSING",
    "E_CREDITOR_RECEIPT_MISSING",
]


def _code_of(data: dict) -> tuple[str, str]:
    with pytest.raises(ConfigValidationError) as exc:
        load_config_from_string(yamlio.dump(data))
    return exc.value.code, exc.value.message


def test_the_order_tested_is_the_order_spec_50_states():
    assert [d.code for d in _MONEY_STORAGE_DEFECTS] == SPEC_50_MONEY_STORAGE_ORDER
    paragraph = next(line for line in (ROOT / "docs" / "spec" / "50-validation-rules.md")
                     .read_text(encoding="utf-8").splitlines() if line.startswith("Validation order:"))
    listed = paragraph[paragraph.index("The money-storage checks then run in this order"):]
    listed = listed[:listed.index("`E_CORRESPONDENT_UNBOUND` is reported even when")]
    position = 0
    for code in SPEC_50_MONEY_STORAGE_ORDER:
        position = listed.index(f"`{code}`", position) + 1


@pytest.mark.parametrize("defect", _MONEY_STORAGE_DEFECTS, ids=lambda d: d.name)
def test_each_money_storage_defect_alone_gives_its_code(defect):
    data = _default_data()
    defect.apply(data)
    code, message = _code_of(data)
    assert code == defect.code, message
    assert defect.token in message, message


_ORDERED_PAIRS = [(earlier, later)
                  for i, earlier in enumerate(_MONEY_STORAGE_DEFECTS)
                  for later in _MONEY_STORAGE_DEFECTS[i + 1:]]


@pytest.mark.parametrize("earlier,later", _ORDERED_PAIRS,
                         ids=[f"{a.name}-before-{b.name}" for a, b in _ORDERED_PAIRS])
def test_of_two_money_storage_codes_the_earlier_in_the_order_is_reported(earlier, later):
    """Criterion 36: a world in which two places of the order hold reports
    the earlier one, for every pair of places, adjacent or not, and
    whichever of the two errors is authored into the world first."""
    for first, second in ((earlier, later), (later, earlier)):
        data = _default_data()
        first.apply(data)
        second.apply(data)
        code, message = _code_of(data)
        assert code == earlier.code, message
        assert earlier.token in message, message


def test_a_null_opening_list_on_a_non_custodian_is_a_config_error_before_the_order(tmp_path):
    """Decision 103, third placement: `deposit_opening_balances: null` on a
    non-custodian stays `E_CONFIG_INVALID`, whatever money-storage code the
    world also shows."""
    for defect in (None, _MONEY_STORAGE_DEFECTS[0]):
        data = _default_data()
        if defect is not None:
            defect.apply(data)
        _product(data, *ACQUIRER)["deposit_opening_balances"] = None
        assert _error(tmp_path, data).code == "E_CONFIG_INVALID"


def test_an_opening_list_nested_under_the_bindings_is_reported_before_the_order(tmp_path):
    """Spec 50: the key nested under `pipeline_role_bindings` is
    `E_DEPOSIT_OPENING_INVALID`, before the money-storage checks: here
    before `E_HOLDER_CONTAINER_INVALID`, the first of them."""
    for defect in (None, _MONEY_STORAGE_DEFECTS[0]):
        data = _default_data()
        if defect is not None:
            defect.apply(data)
        _d_bank(data)["pipeline_role_bindings"]["deposit_opening_balances"] = []
        assert _error(tmp_path, data).code == "E_DEPOSIT_OPENING_INVALID"


def test_a_holder_container_is_reported_before_a_custodian_that_is_none(tmp_path):
    """Decision 103, first placement, on the Pop's side of
    `E_CUSTODIAN_INVALID` as on the issuer's."""
    data = _default_data()
    _d_banked_pop(data)["own_funds"]["custodian_product"] = {
        "vendor_id": SCHEME[0], "product_id": SCHEME[1]}
    assert _error(tmp_path, data, "custodian.yaml").code == "E_CUSTODIAN_INVALID"
    _holder_container_on_the_scheme(data)
    assert _error(tmp_path, data).code == "E_HOLDER_CONTAINER_INVALID"


def test_one_opening_row_negative_and_in_another_currency_reports_the_currency(tmp_path):
    """Decision 103, second placement, on one row."""
    data = _default_data()
    row = _d_row(data, D_ISSUER[1], "fees")
    row["opening_amount"] = -1.0
    assert _error(tmp_path, data, "negative.yaml").code == "E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK"
    row["currency"] = "EUR"
    assert _error(tmp_path, data, "both.yaml").code == "E_CLAIM_OPENING_CURRENCY_INVALID"
    del row["currency"]
    assert _error(tmp_path, data, "omitted.yaml").code == "E_CLAIM_OPENING_CURRENCY_INVALID"


def test_a_context_reference_in_a_profile_custodian_role_has_the_place_of_that_code(tmp_path):
    """A `custodian_role` of a claim end in a profile is the same field as
    on a product: after `E_CORRESPONDENT_UNBOUND`, before the claim refs."""
    def world() -> dict:
        data = _default_data()
        rule = next(r for r in _profile_of(data, *D_ISSUER)["asset_transfer_rules"]
                    if "source_claim" in r)
        rule["source_claim"]["custodian_role"] = "ctx.instrument"
        return data

    assert _error(tmp_path, world(), "alone.yaml").code == "E_PIPELINE_CONTEXT_REF_INVALID"
    after = world()
    _correspondent_unbound(after)
    assert _error(tmp_path, after, "after.yaml").code == "E_CORRESPONDENT_UNBOUND"
    before = world()
    _fee_claim_ref_that_matches_no_claim(before)
    assert _error(tmp_path, before, "before.yaml").code == "E_PIPELINE_CONTEXT_REF_INVALID"


def test_a_claim_end_that_names_no_declared_claim_has_the_place_of_claim_source(tmp_path):
    """The second condition of `E_CLAIM_SOURCE_INVALID`: a claim end names
    a claim the product does not declare at that custodian."""
    def world() -> dict:
        data = _default_data()
        rule = next(r for r in _profile_of(data, *D_ISSUER)["asset_transfer_rules"]
                    if "source_claim" in r)
        rule["source_claim"]["claim_ref"] = "undeclared_claim"
        return data

    exc = _error(tmp_path, world(), "alone.yaml")
    assert exc.code == "E_CLAIM_SOURCE_INVALID" and "undeclared_claim" in exc.message
    after = world()
    _load_demand_not_triggered_by_load_funding(after)
    assert _error(tmp_path, after, "after.yaml").code == "E_LOAD_FUNDING_UNTRIGGERED"
    before = world()
    _no_customer_funds_cash_container(before)
    assert _error(tmp_path, before, "before.yaml").code == "E_CLAIM_SOURCE_INVALID"


def _transfer_destination_both(profile: dict) -> None:
    rule = next(r for r in profile["asset_transfer_rules"] if "destination_claim" in r)
    rule["destination_container_ref"] = "customer_funds_cash_container"


def _transfer_destination_neither(profile: dict) -> None:
    rule = next(r for r in profile["asset_transfer_rules"] if "destination_claim" in r)
    del rule["destination_claim"]


def _transfer_source_neither(profile: dict) -> None:
    rule = next(r for r in profile["asset_transfer_rules"] if "source_claim" in r)
    del rule["source_claim"]


def _claim_map(profile: dict) -> dict:
    entry, = [m for m in profile["ledger_value_container_map"] if "claim_ref" in m]
    return entry


def _ledger_map_neither(profile: dict) -> None:
    entry = _claim_map(profile)
    del entry["claim_ref"], entry["custodian_role"]


def _ledger_map_both(profile: dict) -> None:
    _claim_map(profile)["container_ref"] = "customer_funds_cash_container"


def _ledger_map_claim_without_its_ref(profile: dict) -> None:
    del _claim_map(profile)["claim_ref"]


def _ledger_map_claim_without_its_custodian(profile: dict) -> None:
    del _claim_map(profile)["custodian_role"]


CLAIM_SIDE_DEFECTS = [
    ("asset_transfer_rules", _transfer_destination_both),
    ("asset_transfer_rules", _transfer_destination_neither),
    ("asset_transfer_rules", _transfer_source_neither),
    ("ledger_value_container_map", _ledger_map_neither),
    ("ledger_value_container_map", _ledger_map_both),
    ("ledger_value_container_map", _ledger_map_claim_without_its_ref),
    ("ledger_value_container_map", _ledger_map_claim_without_its_custodian),
]


@pytest.mark.parametrize("world", [_fixture_data, _default_data], ids=["fixture", "default"])
@pytest.mark.parametrize("section,mutate", CLAIM_SIDE_DEFECTS,
                         ids=[m.__name__.lstrip("_") for _, m in CLAIM_SIDE_DEFECTS])
def test_each_side_names_a_container_or_a_whole_claim(tmp_path, world, section, mutate):
    """The first condition of `E_CLAIM_SOURCE_INVALID`, on the sides the
    payment-policy cases do not reach: the destination of an asset-transfer
    rule and the target of a ledger map name a container or a claim, never
    both and never neither, and a claim names its custodian role and its
    claim ref. The loader reports it in the place of that code, before a
    customer-funds ledger that no paid load credits."""
    data = world()
    mutate(_profile_of(data, *ISSUER))
    exc = _error(tmp_path, data, "alone.yaml")
    assert exc.code == "E_CLAIM_SOURCE_INVALID", exc.message
    assert section in exc.message

    before = world()
    mutate(_profile_of(before, *ISSUER))
    _no_load_credit_posting(before)
    assert _error(tmp_path, before, "before.yaml").code == "E_CLAIM_SOURCE_INVALID"


def test_a_banked_pop_names_its_claim_also_when_it_opens_with_none(tmp_path):
    """`E_CLAIM_REF_INVALID` for a Pop's empty `claim_ref`, in a world where
    nothing else would report that code: the Pop keeps everything as cash
    (`cash_share` 1), so the bank authors no opening row for it (decision
    80) and no row is left without a declared claim."""
    def world() -> dict:
        data = _default_data()
        pop = _d_banked_pop(data)
        pop["own_funds"]["cash_share"] = 1.0
        _d_bank(data)["deposit_opening_balances"].remove(
            _d_row(data, pop["pop_id"], pop["own_funds"]["claim_ref"]))
        return data

    _load(tmp_path, world(), "named.yaml")
    for name, value in (("empty", ""), ("blank", "  ")):
        data = world()
        _d_banked_pop(data)["own_funds"]["claim_ref"] = value
        exc = _error(tmp_path, data, f"{name}.yaml")
        assert exc.code == "E_CLAIM_REF_INVALID" and "own_funds.claim_ref" in exc.message
    # Its place: with a product's own claim refs, before a claim whose role
    # is no custodian.
    data = world()
    _d_banked_pop(data)["own_funds"]["claim_ref"] = ""
    _claim_at_a_role_that_is_no_custodian(data)
    assert _error(tmp_path, data, "before.yaml").code == "E_CLAIM_REF_INVALID"


def test_the_four_party_codes_keep_their_order_between_a_bound_side_and_a_walked_side(tmp_path):
    """The last four places of the order. A side bound on a product is
    judged from the bindings and a side that is a context reference on the
    static route walk; the earlier code is reported whichever way each of
    the two errors is found."""
    data = _fixture_data()
    # On the walk: the scheme's fee names a product the issuer's vendor
    # does not own (`E_INVOICE_PARTY_PRODUCT_INVALID`).
    _roles(data, *SCHEME)["other_product"] = {"product_id": PROCESSOR[1]}
    _scheme_fee(data, beneficiary_role="ctx.instrument", beneficiary_product_role="other_product",
                payer_role="self_product")
    assert _error(tmp_path, data, "walked.yaml").code == "E_INVOICE_PARTY_PRODUCT_INVALID"
    # From the bindings, a later code: the rail has no receipt.
    later = copy.deepcopy(data)
    _drop_policy(later, RAIL, "settlement_demand")
    assert _error(tmp_path, later, "later.yaml").code == "E_INVOICE_PARTY_PRODUCT_INVALID"
    # From the bindings, an earlier code: the rail's vendor owns two products.
    earlier = copy.deepcopy(data)
    _second_product(earlier, RAIL)
    assert _error(tmp_path, earlier, "earlier.yaml").code == "E_INVOICE_PARTY_PRODUCT_MISSING"

    data = _fixture_data()
    # On the walk, the last code: the creditor met on the walk has no receipt.
    _other_party_by_agent(data, ("fee",))
    _scheme_demand(data, creditor_role=f"ctx.instrument.{OTHER_PARTY}", debtor_role="self_product")
    assert _error(tmp_path, data, "walked_receipt.yaml").code == "E_CREDITOR_RECEIPT_MISSING"
    # From the bindings, an earlier one: a payable fee of the rail has no payer.
    del _fees(_profile_of(data, *RAIL))[0]["payer_role"]
    assert _error(tmp_path, data, "payer.yaml").code == "E_FEE_PAYER_MISSING"


def test_a_party_error_is_reported_before_the_errors_of_the_route_walk(tmp_path):
    """The party codes are money-storage codes; the static route walk's own
    codes come after them, as before this order was stated."""
    data = _fixture_data()
    _roles(data, *SCHEME)["other_product"] = {"product_id": PROCESSOR[1]}
    _scheme_fee(data, beneficiary_role="ctx.instrument", beneficiary_product_role="other_product",
                payer_role="self_product")
    profile = _profile_of(data, *ISSUER)
    profile["ledger_construction"].append(
        {"ledger_ref": "probe_ledger", "path_pattern": "[Funds][{ctx.instrument.no_such_role}][Probe]"})
    profile["posting_rules"].append(
        {**_demand_triggered_postings(data)[WITHDRAW_DEMAND], "destination_ledger_ref": "probe_ledger"})
    walk_only = copy.deepcopy(data)
    _profile_of(walk_only, *SCHEME)["fee_sequences"][0]["fees"].pop()
    assert _error(tmp_path, walk_only, "walk.yaml").code == "E_PIPELINE_CONTEXT_REF_UNRESOLVED"
    assert _error(tmp_path, data, "both.yaml").code == "E_INVOICE_PARTY_PRODUCT_INVALID"
