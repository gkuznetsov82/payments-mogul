"""ADR-0008 config validation ruled by decisions 84, 85, 86, 89, 90 and 91
(handoff `92-money-storage-handoff.md` criteria 24, 25, 27 and 30), and the
static walk of a posting rule triggered by a settlement demand id (spec 50
§Money storage, static route walk).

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


def test_a_fee_whose_product_role_names_another_vendors_product_has_no_receipt(tmp_path):
    """`beneficiary_role` names a vendor and `beneficiary_product_role` a
    product that vendor does not own. A vendor with one product is the
    party with that product (decision 86), so the receipt asked for is that
    product's. A vendor with two products receives through the product the
    invoice names and through no other: nothing receives, whatever receipts
    its own products have."""
    def world(products: int, receipts: tuple[str, ...]) -> dict:
        data = _fixture_data()
        _other_party_by_agent(data, receipts)
        _roles(data, *ISSUER)["other_product"] = {"product_id": SCHEME[1]}
        _probe_fee(data, beneficiary_role=OTHER_PARTY, beneficiary_product_role="other_product",
                   payer_role="ctx.instrument")
        if products == 2:
            _second_product(data, ACQUIRER)
        return data

    _load(tmp_path, world(1, ("fee",)), "one_product.yaml")
    exc = _error(tmp_path, world(1, ()), "one_product_no_receipt.yaml")
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING" and f"product '{ACQUIRER[1]}'" in exc.message
    exc = _error(tmp_path, world(2, ("fee",)), "two_products.yaml")
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
    assert ACQUIRER[0] in exc.message and SCHEME[1] in exc.message and "fee_probe" in exc.message


def test_a_demand_whose_creditor_role_names_a_product_nobody_owns_has_no_receipt(tmp_path):
    """The rail binds the role it names itself by to a product id no vendor
    owns. The creditor of its demand is then the rail's vendor with that
    product id. With one product the vendor's only product is the party;
    with two, nothing receives: the product that accrues the demand does
    not stand in for the one the invoice names."""
    data = _fixture_data()
    assert _demand(data, RAIL, "sd_load_pop_to_rail")["creditor_role"] == "self_agent"
    _roles(data, *RAIL)["self_agent"] = {"product_id": "no_such_product"}
    _load(tmp_path, data, "one_product.yaml")
    _second_product(data, RAIL)
    exc = _error(tmp_path, data)
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
    assert "no_such_product" in exc.message and RAIL[0] in exc.message
    assert "sd_load_pop_to_rail" in exc.message


def test_the_instrument_of_the_chain_does_not_stand_in_for_the_product_a_fee_names(tmp_path):
    """On the walk: the scheme's fee is for the vendor of the instrument
    (`ctx.instrument`) and its `beneficiary_product_role` names a product
    of another vendor. With one card the issuer's only product receives.
    With two cards nothing does, though the card of the chain has a fee
    claim."""
    def world(cards: int) -> dict:
        data = _fixture_data()
        if cards == 2:
            _two_cards(data)
        _roles(data, *SCHEME)["other_product"] = {"product_id": PROCESSOR[1]}
        _scheme_fee(data, beneficiary_role="ctx.instrument", beneficiary_product_role="other_product",
                    payer_role="self_product")
        return data

    assert _product(_fixture_data(), *ISSUER)["fee_claim_ref"]
    _load(tmp_path, world(1), "one_card.yaml")
    exc = _error(tmp_path, world(2))
    assert exc.code == "E_CREDITOR_RECEIPT_MISSING"
    assert ISSUER[0] in exc.message and PROCESSOR[1] in exc.message and "fee_walk_probe" in exc.message
    assert "root 'Spend'" in exc.message


@pytest.mark.parametrize("contract", ["fee", "demand"])
def test_a_creditor_that_is_no_party_of_the_world_has_no_receipt(tmp_path, contract):
    """A creditor role bound to an agent id that is no vendor, Pop or `MAL`
    of the world: no payment to it can land."""
    data = _fixture_data()
    _roles(data, *ISSUER)[OTHER_PARTY] = {"agent_id": "no_such_vendor"}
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
    # The scheme's own fee is taken out, so the penalty is all that needs it.
    _profile_of(data, *SCHEME)["fee_sequences"] = []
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
    _load(tmp_path, world(None, 2), "no_implied_payer.yaml")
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
    ledger such a posting names is resolved in the context of that root."""
    data = _fixture_data()
    profile = _profile_of(data, *ISSUER)
    profile["ledger_construction"].append(
        {"ledger_ref": "probe_ledger",
         "path_pattern": "[Funds][{ctx.instrument.no_such_role}][Probe]"})
    # Declared and named by no posting, the ledger is not walked.
    _load(tmp_path, data, "unused.yaml")
    _demand_triggered_postings(data)[demand_id]["destination_ledger_ref"] = "probe_ledger"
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
