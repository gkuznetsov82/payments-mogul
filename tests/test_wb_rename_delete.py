"""World Builder editor: references, rename and guided delete.

Spec 97 §Rename, §Delete and acceptance criteria 2, 6, 7, 19, 28 and 30;
ADR-0012 decisions 8, 9, 22, 27 and 29.

Every test applies a batch with `registry.run_batch` to a parsed document
(the shipped default config or the hermetic pipeline fixture, read and never
written) and, where the edit is meant to keep the world loadable, validates
the result with the loader through `validate_yaml_string`.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from engine.world_builder.editor import document as d
from engine.world_builder.editor import references as refs
from engine.world_builder.editor import registry
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.validation import validate_yaml_string


REPO_ROOT = Path(__file__).parent.parent
DEFAULT = REPO_ROOT / "configs" / "prototype_v3_runtime_example.yaml"
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "v3_pipeline_full.yaml"

# The bank of each document: (path, vendor_id, product_id).
BANKS = {
    "default": ("vendor_proto_bank", "prod_proto_bank_deposits"),
    "fixture": ("vendor_bank", "prod_bank_deposits"),
}


def _load(path: Path) -> dict[str, Any]:
    return d.parse_yaml(path.read_text(encoding="utf-8"))


@pytest.fixture
def default_doc() -> dict[str, Any]:
    return _load(DEFAULT)


@pytest.fixture
def fixture_doc() -> dict[str, Any]:
    return _load(FIXTURE)


@pytest.fixture(params=["default", "fixture"])
def any_doc(request) -> tuple[str, dict[str, Any]]:
    return request.param, _load(DEFAULT if request.param == "default" else FIXTURE)


def apply(doc: dict[str, Any], op: str, **args: Any) -> registry.OpContext:
    return registry.run_batch(doc, [{"op": op, "args": args}])


def refused(doc: dict[str, Any], op: str, **args: Any) -> OperationError:
    """The refusal of one operation; the input document must be untouched."""
    before = copy.deepcopy(doc)
    with pytest.raises(OperationError) as info:
        registry.run_batch(doc, [{"op": op, "args": args}])
    assert doc == before, "a refused batch changed the input document"
    return info.value


def report(ctx_or_doc: Any):
    doc = ctx_or_doc.doc if isinstance(ctx_or_doc, registry.OpContext) else ctx_or_doc
    return validate_yaml_string(d.dump_yaml(doc))


def assert_valid(ctx_or_doc: Any) -> None:
    rep = report(ctx_or_doc)
    assert rep.valid, [(e.code, e.message) for e in rep.errors]


def error_codes(ctx_or_doc: Any) -> list[str]:
    return [e.code for e in report(ctx_or_doc).errors]


def removed(ctx: registry.OpContext) -> set[tuple[str, str]]:
    return {(r["kind"], r["id"]) for r in ctx.removed}


def rebound_paths(ctx: registry.OpContext) -> set[str]:
    return {r["path"] for r in ctx.rebound}


def reference_paths(error: OperationError) -> set[str]:
    return {r["path"] for r in error.details["references"]}


def with_spare_product(doc: dict[str, Any], vendor_id: str) -> dict[str, Any]:
    """A copy of `doc` whose vendor owns a second, unreferenced product, so a
    delete of its first product does not empty it."""
    doc = copy.deepcopy(doc)
    d.products_of(d.require_vendor(doc, vendor_id)).append(
        {"product_id": "prod_spare", "product_label": "Spare", "product_class": "GenericProduct"})
    return doc


def with_solo_vendor(doc: dict[str, Any], *, linked: bool) -> dict[str, Any]:
    """A copy of `doc` with a vendor that owns one product. When `linked`, the
    first Pop links to that product."""
    doc = copy.deepcopy(doc)
    d.vendors(doc).append({
        "vendor_id": "vendor_solo", "vendor_label": "Solo", "operational": True,
        "products": [{"product_id": "prod_solo", "product_label": "Solo",
                      "product_class": "GenericProduct"}]})
    if linked:
        d.pops(doc)[0]["product_links"].append(
            {"vendor_id": "vendor_solo", "product_id": "prod_solo", "known": True, "onboarded_count": 0})
    return doc


def target_nowhere(name: str) -> dict[str, Any]:
    """A rebind target of the shape the operation declares that names nothing
    of the document."""
    group = registry.get_spec(name).params["rebind_map"]["properties"]["*"]
    return {field: "nothing" for field in group["properties"]}


#: The paths a guided delete can offer, in the order a refusal names them.
PATHS = ["rebind", "remove_dependents", "cascade"]


def assert_paths(error: OperationError, offered: list[str] = PATHS) -> None:
    """A refusal names every path once: among `choices` (after `cancel`) when
    it can be used, else in `unavailable` with a reason."""
    details = error.details
    assert details["choices"][0] == "cancel"
    usable = details["choices"][1:]
    assert sorted(usable + list(details["unavailable"])) == sorted(offered)
    assert usable == [p for p in offered if p in usable]
    assert "cascade" in usable
    assert all(isinstance(why, str) and why for why in details["unavailable"].values())
    assert isinstance(details["also_deletes"], list)
    # The message carries each reason once, with the paths it holds for.
    by_reason: dict[str, list[str]] = {}
    for path, why in details["unavailable"].items():
        by_reason.setdefault(why, []).append(path)
    for why, paths in by_reason.items():
        assert f"{' and '.join(paths)} cannot be used: {why}." in error.message


def with_calendars(doc: dict[str, Any]) -> dict[str, Any]:
    """A copy of `doc` with two calendars, two regions, and the first vendor
    and the first Pop in the first region."""
    doc = copy.deepcopy(doc)
    doc["calendars"] = [
        {"calendar_id": "cal_a", "weekend_profile": "sat_sun"},
        {"calendar_id": "cal_b", "weekend_profile": "fri_sat"},
    ]
    doc["regions"] = [
        {"region_id": "reg_a", "calendar_id": "cal_a", "label": "A"},
        {"region_id": "reg_b", "calendar_id": "cal_b"},
    ]
    d.vendors(doc)[0]["region_id"] = "reg_a"
    d.pops(doc)[0]["region_id"] = "reg_a"
    return doc


def with_second_bank(doc: dict[str, Any], vendor_id: str, product_id: str) -> dict[str, Any]:
    """A copy of `doc` with a second custodian that holds no claim yet."""
    doc = copy.deepcopy(doc)
    bank = copy.deepcopy(d.require_vendor(doc, vendor_id))
    bank["vendor_id"] = "vendor_bank_two"
    product = bank["products"][0]
    product["product_id"] = "prod_bank_two"
    product["deposit_opening_balances"] = []
    for selector in d.entity_roles(product).values():
        if selector.get("agent_id") == vendor_id:
            selector["agent_id"] = "vendor_bank_two"
        if selector.get("product_id") == product_id:
            selector["product_id"] = "prod_bank_two"
    d.vendors(doc).append(bank)
    return doc


# ================================================================ references


def test_find_references_to_an_instrument(any_doc):
    name, doc = any_doc
    bank_vendor, bank_product = BANKS[name]
    found = refs.find_references(doc, "product", {"product_id": "prod_prepaid_alpha"})
    by_kind: dict[str, list[refs.Reference]] = {}
    for ref in found:
        by_kind.setdefault(ref.kind, []).append(ref)
    # Held outside the product: Pop links and the custodian rows that open
    # its claims. Its own `product_role` selector goes with it.
    assert set(by_kind) == {"product_link", "deposit_opening_holder"}
    assert "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]" in {
        r.path for r in by_kind["product_link"]}
    assert {r.path for r in by_kind["deposit_opening_holder"]} == {
        f"world.vendor_agents[{bank_vendor}].products[{bank_product}]"
        f".deposit_opening_balances[prod_prepaid_alpha/{claim}]" for claim in ("settlement", "fees")}
    link = by_kind["product_link"][0].to_dict()
    assert link["owner"] == {"kind": "pop", "id": "pop_main"}
    assert link["target"] == {"vendor_id": "vendor_alpha", "product_id": "prod_prepaid_alpha"}
    assert link["description"]


def test_references_to_includes_the_products_own_selectors(default_doc):
    entity = refs.locate(default_doc, "product", {"product_id": "prod_prepaid_alpha"})
    own = [r for r in refs.references_to(default_doc, entity) if r.kind == "role_selector"]
    assert [r.extra["role"] for r in own] == ["product_role"]
    assert own[0].held_by({id(entity.obj)})


def test_find_references_unknown_entity_is_not_found(default_doc):
    with pytest.raises(OperationError) as info:
        refs.find_references(default_doc, "product", {"product_id": "prod_nowhere"})
    assert info.value.reason == "not_found"


def test_find_references_to_a_custodian(default_doc):
    found = refs.find_references(default_doc, "product", {"product_id": "prod_proto_bank_deposits"})
    assert sorted((r.kind, r.owner["id"]) for r in found) == [
        ("pop_custodian", "pop_main"),
        ("role_selector", "vendor_alpha/prod_prepaid_alpha"),
        ("role_selector", "vendor_beta/prod_prepaid_beta"),
    ]


def test_deposit_row_holder_tells_a_product_from_a_pop(default_doc):
    vendor, bank = d.require_product(default_doc, "prod_proto_bank_deposits")
    kinds = {row["holder_id"]: refs.deposit_row_holder(default_doc, vendor, bank, row)[0]
             for row in bank["deposit_opening_balances"]}
    assert kinds == {"prod_prepaid_alpha": "product", "prod_prepaid_beta": "product", "pop_main": "pop"}


def test_demand_trigger_in_another_profile_is_a_reference(default_doc):
    found = refs.find_references(default_doc, "demand", {
        "pipeline_profile_id": "prepaid_card_pipeline",
        "settlement_demand_id": "sd_withdraw_issuer_to_rail"})
    assert sorted((r.kind, r.owner["id"]) for r in found) == [
        ("asset_transfer_trigger", "prepaid_card_pipeline"),
        ("demand_trigger", "funding_rail_pipeline/sd_withdraw_rail_to_pop"),
        ("posting_rule_trigger", "prepaid_card_pipeline"),
    ]


def test_intent_trigger_that_stays_known_is_not_a_reference(default_doc):
    # The bank forwards Load-Funding to the rail, so the rail's own entry is
    # not what makes the id known: its triggers keep standing without it.
    assert refs.find_references(default_doc, "intent", {
        "pipeline_profile_id": "funding_rail_pipeline", "intent_id": "Load-Funding"}) == []
    # Withdraw is declared by the issuer profile alone, and forwards
    # Withdraw-Payout, which a fee of the rail profile is triggered by.
    found = refs.find_references(default_doc, "intent", {
        "pipeline_profile_id": "prepaid_card_pipeline", "intent_id": "Withdraw"})
    assert sorted((r.kind, r.current, r.owner["id"]) for r in found) == [
        ("demand_trigger", "Withdraw", "prepaid_card_pipeline/sd_withdraw_issuer_to_rail"),
        ("fee_trigger", "Withdraw-Payout", "funding_rail_pipeline/fee_funding_rail_withdraw"),
        ("posting_rule_trigger", "Withdraw", "prepaid_card_pipeline"),
    ]


# ==================================================================== rename


def test_rename_product_on_an_instrument_rewrites_links_bindings_and_holder_rows(any_doc):
    """Spec 97 acceptance criterion 6."""
    name, doc = any_doc
    _bank_vendor, bank_product = BANKS[name]
    before = copy.deepcopy(doc)
    ctx = apply(doc, "rename_product", product_id="prod_prepaid_alpha", new_product_id="prod_card_one")
    assert doc == before  # the batch runs on a copy

    out = ctx.doc
    assert d.find_product(out, "prod_prepaid_alpha") is None
    _vendor, product = d.require_product(out, "prod_card_one", "vendor_alpha")
    # Pop links.
    for pop in d.pops(out):
        linked = [(l["vendor_id"], l["product_id"]) for l in pop["product_links"]]
        assert ("vendor_alpha", "prod_prepaid_alpha") not in linked
    assert ("vendor_alpha", "prod_card_one") in [
        (l["vendor_id"], l["product_id"]) for l in d.require_pop(out, "pop_main")["product_links"]]
    # Role bindings that named it (its own self reference).
    assert d.entity_roles(product)["product_role"] == {"product_id": "prod_card_one"}
    # Custodian opening rows whose holder it is.
    _v, bank = d.require_product(out, bank_product)
    holders = [(r["holder_id"], r["claim_ref"]) for r in bank["deposit_opening_balances"]]
    assert ("prod_card_one", "settlement") in holders and ("prod_card_one", "fees") in holders
    assert "prod_prepaid_alpha" not in {h for h, _c in holders}
    assert "prod_prepaid_alpha" not in d.dump_yaml(out)
    # Every rewritten field is listed.
    assert "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]" in rebound_paths(ctx)
    assert "world.vendor_agents[vendor_alpha].products[prod_prepaid_alpha].product_id" in rebound_paths(ctx)
    assert_valid(ctx)


def test_rename_product_rewrites_roles_other_products_bind(any_doc):
    _name, doc = any_doc
    ctx = apply(doc, "rename_product", product_id="prod_bank_transfer", new_product_id="prod_rail")
    _v, issuer = d.require_product(ctx.doc, "prod_prepaid_alpha")
    assert d.entity_roles(issuer)["funding_rail_product"] == {"product_id": "prod_rail"}
    _v, rail = d.require_product(ctx.doc, "prod_rail")
    assert d.entity_roles(rail)["self_product"] == {"product_id": "prod_rail"}
    assert_valid(ctx)


def test_rename_product_on_a_custodian_rewrites_pop_custodian_and_correspondents(default_doc):
    ctx = apply(default_doc, "rename_product", product_id="prod_proto_bank_deposits",
                new_product_id="prod_bank")
    pop = d.require_pop(ctx.doc, "pop_main")
    assert pop["own_funds"]["custodian_product"] == {
        "vendor_id": "vendor_proto_bank", "product_id": "prod_bank"}
    for product_id in ("prod_prepaid_alpha", "prod_prepaid_beta"):
        _v, issuer = d.require_product(ctx.doc, product_id)
        assert d.entity_roles(issuer)["correspondent_product"] == {"product_id": "prod_bank"}
    assert "world.pops[pop_main].own_funds.custodian_product" in rebound_paths(ctx)
    assert_valid(ctx)


def test_rename_product_collision_and_missing(default_doc):
    assert refused(default_doc, "rename_product", product_id="prod_prepaid_alpha",
                   new_product_id="prod_prepaid_beta").reason == "id_in_use"
    assert refused(default_doc, "rename_product", product_id="prod_nowhere",
                   new_product_id="prod_x").reason == "not_found"
    assert refused(default_doc, "rename_product", product_id="prod_prepaid_alpha",
                   new_product_id="prod_prepaid_alpha").reason == "nothing_to_change"
    assert refused(default_doc, "rename_product", product_id="prod_prepaid_alpha",
                   vendor_id="vendor_beta", new_product_id="prod_x").reason == "not_found"


def test_rename_vendor_rewrites_links_selectors_and_custodian(any_doc):
    name, doc = any_doc
    bank_vendor, bank_product = BANKS[name]
    ctx = apply(doc, "rename_vendor", vendor_id="vendor_alpha", new_vendor_id="vendor_one")
    out = ctx.doc
    assert d.find_vendor(out, "vendor_alpha") is None
    _vendor, issuer = d.require_product(out, "prod_prepaid_alpha", "vendor_one")
    roles = d.entity_roles(issuer)
    assert roles["self_agent"] == {"agent_id": "vendor_one"}
    assert roles["cardholder_counterparty"] == {"agent_id": "vendor_one"}
    assert ("vendor_one", "prod_prepaid_alpha") in [
        (l["vendor_id"], l["product_id"]) for l in d.require_pop(out, "pop_main")["product_links"]]
    assert "vendor_alpha" not in d.dump_yaml(out)
    assert "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha].vendor_id" in rebound_paths(ctx)
    assert_valid(ctx)

    ctx = apply(doc, "rename_vendor", vendor_id="vendor_merchants_row", new_vendor_id="vendor_shops")
    assert ("vendor_shops", "prod_card_acceptance") in [
        (l["vendor_id"], l["product_id"]) for l in d.require_pop(ctx.doc, "pop_main")["channel_links"]]
    assert_valid(ctx)

    if name == "default":
        ctx = apply(doc, "rename_vendor", vendor_id=bank_vendor, new_vendor_id="vendor_bank_renamed")
        assert d.require_pop(ctx.doc, "pop_main")["own_funds"]["custodian_product"] == {
            "vendor_id": "vendor_bank_renamed", "product_id": bank_product}
        assert_valid(ctx)


def test_rename_vendor_to_a_taken_id_or_to_the_mal_id_is_refused(default_doc):
    error = refused(default_doc, "rename_vendor", vendor_id="vendor_alpha", new_vendor_id="vendor_beta")
    assert error.reason == "id_in_use"
    # MAL is not authored in the default world: its id is the built-in default.
    error = refused(default_doc, "rename_vendor", vendor_id="vendor_alpha", new_vendor_id=d.mal_id(default_doc))
    assert error.reason == "id_in_use"
    assert error.details["codes"] == ["E_MAL_ID_INVALID"]
    renamed_mal = apply(default_doc, "set_mal", mal_id="market_rest").doc
    assert refused(renamed_mal, "rename_vendor", vendor_id="vendor_alpha",
                   new_vendor_id="market_rest").reason == "id_in_use"
    assert refused(default_doc, "rename_vendor", vendor_id="vendor_nowhere",
                   new_vendor_id="vendor_x").reason == "not_found"


def test_rename_pop_rewrites_its_custodian_opening_row(default_doc):
    ctx = apply(default_doc, "rename_pop", pop_id="pop_main", new_pop_id="pop_city")
    assert d.find_pop(ctx.doc, "pop_main") is None and d.find_pop(ctx.doc, "pop_city") is not None
    _v, bank = d.require_product(ctx.doc, "prod_proto_bank_deposits")
    holders = [r["holder_id"] for r in bank["deposit_opening_balances"]]
    assert "pop_city" in holders and "pop_main" not in holders
    # The issuers' rows are not the Pop's.
    assert holders.count("prod_prepaid_alpha") == 2
    assert_valid(ctx)


def test_rename_pop_collision_is_refused(fixture_doc):
    assert refused(fixture_doc, "rename_pop", pop_id="pop_main", new_pop_id="pop_qr").reason == "id_in_use"
    ctx = apply(fixture_doc, "rename_pop", pop_id="pop_qr", new_pop_id="pop_wallets")
    assert_valid(ctx)


def test_rename_profile_rewrites_every_product_binding(any_doc):
    _name, doc = any_doc
    ctx = apply(doc, "rename_profile", pipeline_profile_id="prepaid_card_pipeline",
                new_pipeline_profile_id="issuer_pipeline")
    bound = [p["product_id"] for _v, p in d.iter_products(ctx.doc)
             if p.get("pipeline_profile_id") == "issuer_pipeline"]
    assert "prod_prepaid_alpha" in bound
    assert not refs.products_bound_to(ctx.doc, "prepaid_card_pipeline")
    assert d.find_profile(ctx.doc, "prepaid_card_pipeline") is None
    assert_valid(ctx)
    assert refused(doc, "rename_profile", pipeline_profile_id="prepaid_card_pipeline",
                   new_pipeline_profile_id="funding_rail_pipeline").reason == "id_in_use"


def test_rename_fee_rewrites_triggers_of_the_same_profile(any_doc):
    _name, doc = any_doc
    ctx = apply(doc, "rename_fee", pipeline_profile_id="scheme_access_pipeline",
                fee_id="fee_scheme_access", new_fee_id="fee_scheme_volume")
    profile = d.require_profile(ctx.doc, "scheme_access_pipeline")
    assert d.find_fee(profile, "fee_scheme_access") is None
    assert d.find_fee(profile, "fee_scheme_volume") is not None
    triggers = [r["trigger_id"] for r in profile["posting_rules"]]
    assert "fee_scheme_volume" in triggers and "fee_scheme_access" not in triggers
    assert "pipeline.pipeline_profiles[scheme_access_pipeline].posting_rules[0].trigger_id" in rebound_paths(ctx)
    assert_valid(ctx)


def test_rename_fee_rewrites_a_later_fee_and_an_asset_transfer(default_doc):
    doc = copy.deepcopy(default_doc)
    profile = d.require_profile(doc, "prepaid_card_pipeline")
    # A second fee of the same sequence, triggered by the first.
    seq, fee = d.find_fee(profile, "fee_issuer_cardholder_2pct")
    later = copy.deepcopy(fee)
    later.update({"fee_id": "fee_on_fee", "trigger_ids": ["fee_issuer_cardholder_2pct"]})
    seq["fees"].append(later)
    ctx = apply(doc, "rename_fee", pipeline_profile_id="prepaid_card_pipeline",
                fee_id="fee_issuer_cardholder_2pct", new_fee_id="fee_cardholder")
    profile = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert d.require_fee(profile, "fee_on_fee")["trigger_ids"] == ["fee_cardholder"]
    assert "fee_cardholder" in [r["trigger_id"] for r in profile["posting_rules"]]
    assert "fee_cardholder" in [r["trigger_id"] for r in profile["asset_transfer_rules"]]
    assert "fee_issuer_cardholder_2pct" not in d.dump_yaml(ctx.doc)
    assert_valid(ctx)


def test_rename_fee_collisions_are_refused(default_doc):
    scheme = {"pipeline_profile_id": "scheme_access_pipeline", "fee_id": "fee_scheme_access"}
    for taken in ("fee_scheme_access_refund",            # another fee
                  "sd_scheme_purchase_clearing",         # a settlement demand of the profile
                  "fee_scheme_missed_settlement"):       # a penalty_fee_id of the profile
        error = refused(default_doc, "rename_fee", **scheme, new_fee_id=taken)
        assert error.reason == "id_in_use", taken
    assert refused(default_doc, "rename_fee", pipeline_profile_id="scheme_access_pipeline",
                   fee_id="fee_nowhere", new_fee_id="fee_x").reason == "not_found"
    assert refused(default_doc, "rename_fee", pipeline_profile_id="pipeline_nowhere",
                   fee_id="fee_scheme_access", new_fee_id="fee_x").reason == "not_found"


def _with_fee_named_like_an_intent(doc: dict[str, Any]) -> dict[str, Any]:
    """A copy of `doc` whose scheme profile has a fee whose id is the id of
    the intent that triggers it. The loader accepts it; the editor does not
    author it."""
    doc = copy.deepcopy(doc)
    seq, fee = d.find_fee(d.require_profile(doc, "scheme_access_pipeline"), "fee_scheme_access_refund")
    extra = copy.deepcopy(fee)
    extra.update({"fee_id": "Refund-Clearing-Scheme", "trigger_ids": ["Refund-Clearing-Scheme"]})
    extra.pop("non_payment_sequence", None)
    seq["fees"].append(extra)
    return doc


def test_rename_fee_intent_id_collision_is_refused(any_doc):
    """Finding rename-fee-intent-id-collision: a trigger names fee, demand and
    intent ids alike, so a fee or a demand is not renamed to an id an intent
    entry of any profile declares or forwards."""
    _name, doc = any_doc
    scheme = {"pipeline_profile_id": "scheme_access_pipeline"}
    for taken in ("Purchase-Clearing-Scheme",      # an intent_id of the same profile
                  "Purchase-Clearing-Issuer",      # an outgoing_intent_id of another profile
                  "Onboard"):                      # an intent_id of another profile
        for error in (
            refused(doc, "rename_fee", **scheme, fee_id="fee_scheme_access", new_fee_id=taken),
            refused(doc, "rename_demand", **scheme, settlement_demand_id="sd_scheme_purchase_clearing",
                    new_settlement_demand_id=taken),
        ):
            assert error.reason == "id_in_use", taken
            # The same keys the add side gives: which field holds the id, and in which profile.
            assert "taken_by" not in error.details, error.details
            assert error.details["pipeline_profile_id"] == "scheme_access_pipeline"
            holder = d.require_profile(doc, error.details["used_in_profile"])
            held = {"intent_id": [], "outgoing_intent_id": []}
            for intent in holder["transaction_intents"]:
                held["intent_id"].append(intent["intent_id"])
                held["outgoing_intent_id"] += [
                    leg.get("outgoing_intent_id") for leg in intent.get("destinations") or []]
            assert taken in held[error.details["used_by"]], (taken, error.details)
            assert f"profile '{error.details['used_in_profile']}'" in error.message, error.message
    # An id only a destination forwards is known to a trigger the same way.
    doc = copy.deepcopy(doc)
    intent = d.require_profile(doc, "scheme_access_pipeline")["transaction_intents"][0]
    intent["destinations"][0]["outgoing_intent_id"] = "Only-Forwarded"
    assert refused(doc, "rename_fee", **scheme, fee_id="fee_scheme_access",
                   new_fee_id="Only-Forwarded").reason == "id_in_use"


# One refusal, one shape: an id that is taken is refused by the operation that
# adds an entity and by the rename onto that id with the same details.
_ADD_FEE = {
    "pipeline_profile_id": "scheme_access_pipeline", "sequence_id": "scheme_fee_sequence",
    "trigger_ids": ["Purchase-Clearing-Scheme"], "beneficiary_role": "self_agent",
    "beneficiary_product_role": "self_product", "payer_role": "ctx.instrument",
    "settlement_value_date_policy": "same_day", "amount_percentage": 0.1,
}
_ADD_DEMAND = {
    "pipeline_profile_id": "scheme_access_pipeline", "sequence_id": "scheme_settlement_demand_sequence",
    "trigger_ids": ["Purchase-Clearing-Scheme"], "creditor_role": "self_agent",
    "debtor_role": "ctx.instrument", "invoice_issue_date_policy": "same_day",
    "payment_due_date_policy": "same_day", "amount_percentage": 1.0,
}
_SCHEME = {"pipeline_profile_id": "scheme_access_pipeline"}
_ISSUER = {"pipeline_profile_id": "prepaid_card_pipeline"}

# (taken id, where the refusal says the id is held: used_by, and used_in_profile for an intent)
_TAKEN_CONTRACT_IDS = [
    ("fee_scheme_access_refund", "fee", None),
    ("sd_scheme_refund_clearing", "settlement demand", None),
    ("fee_scheme_missed_settlement", "penalty_fee_id", None),
    ("Purchase-Clearing-Scheme", "intent_id", "scheme_access_pipeline"),
    ("Onboard", "intent_id", "prepaid_card_pipeline"),
    ("Only-Forwarded", "outgoing_intent_id", "acquiring_pipeline"),
]


def _with_an_id_only_forwarded(doc: dict[str, Any]) -> dict[str, Any]:
    """A copy of `doc` where one destination of another profile relabels into
    an id no profile declares as an intent."""
    doc = copy.deepcopy(doc)
    intent = d.require_profile(doc, "acquiring_pipeline")["transaction_intents"][0]
    intent["destinations"][0]["outgoing_intent_id"] = "Only-Forwarded"
    return doc


@pytest.mark.parametrize("taken,used_by,used_in", _TAKEN_CONTRACT_IDS)
def test_rename_onto_a_taken_contract_id_is_refused_as_the_add_is(default_doc, taken, used_by, used_in):
    """Review round 2: `rename_fee` and `rename_demand` onto a taken id carry
    the details `add_fee` and `add_settlement_demand` carry for that id
    (`used_by`, and `used_in_profile` where an intent holds it), and the
    message names the profile that holds the id."""
    doc = _with_an_id_only_forwarded(default_doc)
    pairs = (
        (refused(doc, "add_fee", **_ADD_FEE, fee_id=taken),
         refused(doc, "rename_fee", **_SCHEME, fee_id="fee_scheme_access", new_fee_id=taken)),
        (refused(doc, "add_settlement_demand", **_ADD_DEMAND, settlement_demand_id=taken),
         refused(doc, "rename_demand", **_SCHEME, settlement_demand_id="sd_scheme_purchase_clearing",
                 new_settlement_demand_id=taken)),
    )
    for added, renamed in pairs:
        assert added.reason == renamed.reason == "id_in_use"
        assert added.details["used_by"] == used_by, added.details
        assert renamed.details == added.details
        assert renamed.details.get("used_in_profile") == used_in
        holder = used_in or "scheme_access_pipeline"
        assert f"profile '{holder}'" in renamed.message, renamed.message
        # One function refuses for both sides: the message is the same too.
        assert renamed.message == added.message
        assert f"is already {'an' if used_by[0] in 'io' else 'a'} {used_by} of profile '{holder}'" in added.message


@pytest.mark.parametrize("add,rename", [
    (("create_profile", {"pipeline_profile_id": "acquiring_pipeline"}),
     ("rename_profile", {**_SCHEME, "new_pipeline_profile_id": "acquiring_pipeline"})),
    (("add_ledger", {**_ISSUER, "ledger_ref": "customer_funds", "path_pattern": "[X]"}),
     ("rename_ledger", {**_ISSUER, "ledger_ref": "withdrawn_funds", "new_ledger_ref": "customer_funds"})),
    (("add_container", {**_ISSUER, "container_ref": "customer_funds_cash_container", "path_pattern": "[X]"}),
     ("rename_container", {**_ISSUER, "container_ref": "customer_funds_container",
                           "new_container_ref": "customer_funds_cash_container"})),
    (("create_product", {"vendor_id": "vendor_alpha", "product_id": "prod_prepaid_beta",
                         "product_label": "Probe", "product_class": "GenericProduct"}),
     ("rename_product", {"product_id": "prod_prepaid_alpha", "new_product_id": "prod_prepaid_beta"})),
], ids=["profile", "ledger", "container", "product"])
def test_rename_onto_a_taken_id_is_refused_as_the_add_is(default_doc, add, rename):
    """Review round 2: every `id_in_use` a rename raises has the details and
    the message of the operation that adds an entity of that kind."""
    added, renamed = refused(default_doc, add[0], **add[1]), refused(default_doc, rename[0], **rename[1])
    assert added.reason == renamed.reason == "id_in_use"
    assert renamed.details == added.details
    assert renamed.message == added.message


def test_rename_fee_intent_id_collision_leaves_the_intents_triggers(default_doc):
    """Finding rename-fee-intent-id-collision: where a fee already has the id
    of an intent, a trigger on that id is the intent's. The rename changes the
    fee's id, rewrites no trigger, says so, and the world stays loadable."""
    doc = _with_fee_named_like_an_intent(default_doc)
    assert_valid(doc)
    scheme = {"pipeline_profile_id": "scheme_access_pipeline"}
    profile = d.require_profile(doc, "scheme_access_pipeline")
    entity = refs.locate(doc, "fee", {**scheme, "fee_id": "Refund-Clearing-Scheme"})
    assert refs.references_to(doc, entity) == []
    left_alone = {r.path for r in refs.triggers_left_alone(doc, entity)}
    base = "pipeline.pipeline_profiles[scheme_access_pipeline]"
    assert {f"{base}.fee_sequences[scheme_fee_sequence].fees[fee_scheme_access_refund]"
            ".trigger_ids[Refund-Clearing-Scheme]",
            f"{base}.settlement_demand_sequences[scheme_settlement_demand_sequence]"
            ".settlement_demands[sd_scheme_refund_clearing].trigger_ids[Refund-Clearing-Scheme]"} <= left_alone

    ctx = apply(doc, "rename_fee", **scheme, fee_id="Refund-Clearing-Scheme", new_fee_id="fee_refund_extra")
    profile = d.require_profile(ctx.doc, "scheme_access_pipeline")
    # Only the fee's own id is rewritten.
    assert [(r["from"], r["to"]) for r in ctx.rebound] == [("Refund-Clearing-Scheme", "fee_refund_extra")]
    assert ctx.rebound[0]["path"].endswith("fees[Refund-Clearing-Scheme].fee_id")
    assert d.require_fee(profile, "fee_refund_extra")["trigger_ids"] == ["Refund-Clearing-Scheme"]
    assert d.require_fee(profile, "fee_scheme_access_refund")["trigger_ids"] == ["Refund-Clearing-Scheme"]
    assert d.require_demand(profile, "sd_scheme_refund_clearing")["trigger_ids"] == ["Refund-Clearing-Scheme"]
    notes = [n for n in ctx.notes if n["kind"] == "rename"]
    assert len(notes) == 1 and set(notes[0]["paths"]) == left_alone
    assert "an intent also carries the id" in notes[0]["message"]
    assert_valid(ctx)
    # The same reading for a delete: the id stays known, nothing refers to the fee.
    ctx = apply(doc, "delete_fee", **scheme, fee_id="Refund-Clearing-Scheme")
    assert removed(ctx) == {("fee", "scheme_access_pipeline/Refund-Clearing-Scheme")}
    assert_valid(ctx)


def test_rename_demand_intent_id_collision_leaves_the_intents_triggers(default_doc):
    """Finding rename-fee-intent-id-collision, the demand side."""
    doc = copy.deepcopy(default_doc)
    scheme = {"pipeline_profile_id": "scheme_access_pipeline"}
    profile = d.require_profile(doc, "scheme_access_pipeline")
    # Hand-authored: the demand carries the id of the intent that triggers it.
    d.require_demand(profile, "sd_scheme_refund_clearing")["settlement_demand_id"] = "Refund-Clearing-Scheme"
    assert_valid(doc)
    ctx = apply(doc, "rename_demand", **scheme, settlement_demand_id="Refund-Clearing-Scheme",
                new_settlement_demand_id="sd_scheme_refunds")
    profile = d.require_profile(ctx.doc, "scheme_access_pipeline")
    assert [(r["from"], r["to"]) for r in ctx.rebound] == [("Refund-Clearing-Scheme", "sd_scheme_refunds")]
    assert d.require_demand(profile, "sd_scheme_refunds")["trigger_ids"] == ["Refund-Clearing-Scheme"]
    assert d.require_fee(profile, "fee_scheme_access_refund")["trigger_ids"] == ["Refund-Clearing-Scheme"]
    assert [n["kind"] for n in ctx.notes] == ["rename"]
    assert_valid(ctx)


def test_rename_demand_leaves_triggers_of_a_profile_that_declares_a_fee_of_that_id(default_doc):
    """Finding rename-fee-intent-id-collision: a trigger is the demand's only
    when that is the one reading. In a profile that declares a fee of the id,
    the trigger is that fee's."""
    doc = copy.deepcopy(default_doc)
    issuer = d.require_profile(doc, "prepaid_card_pipeline")
    seq, fee = next(d.iter_fees(issuer))
    same_id = copy.deepcopy(fee)
    same_id["fee_id"] = "sd_load_pop_to_rail"
    same_id.pop("non_payment_sequence", None)
    seq["fees"].insert(0, same_id)
    ctx = apply(doc, "rename_demand", pipeline_profile_id="funding_rail_pipeline",
                settlement_demand_id="sd_load_pop_to_rail", new_settlement_demand_id="sd_load_first_rail")
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert d.require_demand(issuer, "sd_load_rail_to_issuer")["trigger_ids"] == ["sd_load_pop_to_rail"]
    notes = [n for n in ctx.notes if n["kind"] == "rename"]
    assert len(notes) == 1 and any("sd_load_rail_to_issuer" in p for p in notes[0]["paths"])
    # The fee of that profile owns them: its rename rewrites them.
    ctx = apply(doc, "rename_fee", pipeline_profile_id="prepaid_card_pipeline",
                fee_id="sd_load_pop_to_rail", new_fee_id="fee_first")
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert d.require_demand(issuer, "sd_load_rail_to_issuer")["trigger_ids"] == ["fee_first"]


def test_rename_demand_rewrites_triggers_in_every_profile(any_doc):
    _name, doc = any_doc
    ctx = apply(doc, "rename_demand", pipeline_profile_id="prepaid_card_pipeline",
                settlement_demand_id="sd_withdraw_issuer_to_rail",
                new_settlement_demand_id="sd_issuer_pays_rail")
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    rail = d.require_profile(ctx.doc, "funding_rail_pipeline")
    assert d.find_demand(issuer, "sd_issuer_pays_rail") is not None
    # The later demand of another profile, the posting and the transfer.
    assert d.require_demand(rail, "sd_withdraw_rail_to_pop")["trigger_ids"] == ["sd_issuer_pays_rail"]
    assert "sd_issuer_pays_rail" in [r["trigger_id"] for r in issuer["posting_rules"]]
    assert "sd_issuer_pays_rail" in [r["trigger_id"] for r in issuer["asset_transfer_rules"]]
    assert "sd_withdraw_issuer_to_rail" not in d.dump_yaml(ctx.doc)
    # The id is one the contract fixes for a funding demand: the rename is
    # written and the loader says what the world now lacks.
    assert error_codes(ctx) == ["E_POP_SETTLEMENT_INVALID"]


def test_rename_demand_keeps_the_world_valid_when_the_id_is_free(any_doc):
    _name, doc = any_doc
    ctx = apply(doc, "rename_demand", pipeline_profile_id="scheme_access_pipeline",
                settlement_demand_id="sd_scheme_refund_clearing",
                new_settlement_demand_id="sd_scheme_refunds")
    assert d.find_demand(d.require_profile(ctx.doc, "scheme_access_pipeline"), "sd_scheme_refunds")
    assert_valid(ctx)
    assert refused(doc, "rename_demand", pipeline_profile_id="scheme_access_pipeline",
                   settlement_demand_id="sd_scheme_refund_clearing",
                   new_settlement_demand_id="sd_scheme_purchase_clearing").reason == "id_in_use"
    assert refused(doc, "rename_demand", pipeline_profile_id="scheme_access_pipeline",
                   settlement_demand_id="sd_scheme_refund_clearing",
                   new_settlement_demand_id="fee_scheme_access").reason == "id_in_use"


def test_rename_demand_leaves_triggers_alone_when_another_profile_declares_the_id(default_doc):
    doc = copy.deepcopy(default_doc)
    # A second rail profile that declares the same contract demand ids.
    second = copy.deepcopy(d.require_profile(doc, "funding_rail_pipeline"))
    second["pipeline_profile_id"] = "second_rail_pipeline"
    d.profiles(doc).append(second)
    ctx = apply(doc, "rename_demand", pipeline_profile_id="funding_rail_pipeline",
                settlement_demand_id="sd_load_pop_to_rail", new_settlement_demand_id="sd_load_first_rail")
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    # The issuer's trigger still names an id a profile declares.
    assert d.require_demand(issuer, "sd_load_rail_to_issuer")["trigger_ids"] == ["sd_load_pop_to_rail"]
    assert d.find_demand(d.require_profile(ctx.doc, "second_rail_pipeline"), "sd_load_pop_to_rail")
    notes = [n for n in ctx.notes if n["kind"] == "rename"]
    assert len(notes) == 1 and any("sd_load_rail_to_issuer" in p for p in notes[0]["paths"])


def test_rename_ledger_rewrites_posting_rules_and_ledger_maps(any_doc):
    _name, doc = any_doc
    ctx = apply(doc, "rename_ledger", pipeline_profile_id="prepaid_card_pipeline",
                ledger_ref="withdrawn_funds", new_ledger_ref="paid_out_funds")
    profile = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert "paid_out_funds" in [l["ledger_ref"] for l in profile["ledger_construction"]]
    ends = [(r["source_ledger_ref"], r["destination_ledger_ref"]) for r in profile["posting_rules"]]
    assert ("settlement_funds", "paid_out_funds") in ends
    assert "withdrawn_funds" not in d.dump_yaml(ctx.doc)
    assert_valid(ctx)
    assert refused(doc, "rename_ledger", pipeline_profile_id="prepaid_card_pipeline",
                   ledger_ref="withdrawn_funds", new_ledger_ref="customer_funds").reason == "id_in_use"


def test_rename_ledger_rewrites_a_ledger_map(default_doc):
    doc = copy.deepcopy(default_doc)
    profile = d.require_profile(doc, "scheme_access_pipeline")
    profile["ledger_value_container_map"] = [{
        "ledger_ref": "scheme_fee_receivable", "container_ref": "scheme_settlement_container",
        "mapping_mode": "aggregate"}]
    assert_valid(doc)
    ctx = apply(doc, "rename_ledger", pipeline_profile_id="scheme_access_pipeline",
                ledger_ref="scheme_fee_receivable", new_ledger_ref="scheme_receivable")
    profile = d.require_profile(ctx.doc, "scheme_access_pipeline")
    assert profile["ledger_value_container_map"][0]["ledger_ref"] == "scheme_receivable"
    assert {(r["source_ledger_ref"], r["destination_ledger_ref"]) for r in profile["posting_rules"]} == {
        ("scheme_receivable", "scheme_receivable")}
    assert_valid(ctx)

    ctx = apply(doc, "rename_container", pipeline_profile_id="scheme_access_pipeline",
                container_ref="scheme_settlement_container", new_container_ref="scheme_vault")
    profile = d.require_profile(ctx.doc, "scheme_access_pipeline")
    assert profile["ledger_value_container_map"][0]["container_ref"] == "scheme_vault"
    assert {p["source_container_ref"] for p in profile["settlement_payment_policies"]} == {"scheme_vault"}
    assert_valid(ctx)


def test_rename_container_rewrites_rules_openings_and_balance_container_ref(any_doc):
    _name, doc = any_doc
    ctx = apply(doc, "rename_container", pipeline_profile_id="prepaid_card_pipeline",
                container_ref="customer_funds_container", new_container_ref="balances")
    profile = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert "balances" in [c["container_ref"] for c in profile["value_container_construction"]]
    ends = [r.get(side) for r in profile["asset_transfer_rules"]
            for side in ("source_container_ref", "destination_container_ref")]
    assert "balances" in ends and "customer_funds_container" not in ends
    for _vendor, product in refs.products_bound_to(ctx.doc, "prepaid_card_pipeline"):
        assert product["balance_container_ref"] == "balances"
    assert "world.vendor_agents[vendor_alpha].products[prod_prepaid_alpha].balance_container_ref" in rebound_paths(ctx)
    assert_valid(ctx)
    assert refused(doc, "rename_container", pipeline_profile_id="prepaid_card_pipeline",
                   container_ref="customer_funds_container",
                   new_container_ref="customer_funds_cash_container").reason == "id_in_use"


def test_rename_container_rewrites_opening_rows_and_payment_policies(any_doc):
    name, doc = any_doc
    _bank_vendor, bank_product = BANKS[name]
    _v, bank = d.require_product(doc, bank_product)
    profile_id = bank["pipeline_profile_id"]
    cash_ref = d.container_openings(bank)[0]["container_ref"]
    ctx = apply(doc, "rename_container", pipeline_profile_id=profile_id,
                container_ref=cash_ref, new_container_ref="bank_cash")
    _v, bank = d.require_product(ctx.doc, bank_product)
    assert [row["container_ref"] for row in d.container_openings(bank)] == ["bank_cash"]
    profile = d.require_profile(ctx.doc, profile_id)
    assert {p["source_container_ref"] for p in profile["settlement_payment_policies"]} == {"bank_cash"}
    assert_valid(ctx)


#: (operation, arguments, the id that must be gone afterwards).
RENAMES_THAT_KEEP_THE_DEFAULT_VALID = [
    ("rename_vendor", {"vendor_id": "vendor_scheme", "new_vendor_id": "vendor_network"}, "vendor_scheme"),
    ("rename_product", {"product_id": "prod_scheme_access", "new_product_id": "prod_network"},
     "prod_scheme_access"),
    ("rename_pop", {"pop_id": "pop_main", "new_pop_id": "pop_everyone"}, "pop_main"),
    ("rename_profile", {"pipeline_profile_id": "custodian_deposit_pipeline",
                        "new_pipeline_profile_id": "bank_pipeline"}, "custodian_deposit_pipeline"),
    ("rename_fee", {"pipeline_profile_id": "processor_services_pipeline",
                    "fee_id": "fee_processor_services", "new_fee_id": "fee_processing"},
     "fee_processor_services"),
    ("rename_demand", {"pipeline_profile_id": "scheme_access_pipeline",
                       "settlement_demand_id": "sd_scheme_purchase_clearing",
                       "new_settlement_demand_id": "sd_scheme_purchases"}, "sd_scheme_purchase_clearing"),
    ("rename_ledger", {"pipeline_profile_id": "funding_rail_pipeline",
                       "ledger_ref": "rail_fee_receivable", "new_ledger_ref": "rail_receivable"},
     "rail_fee_receivable"),
    ("rename_container", {"pipeline_profile_id": "funding_rail_pipeline",
                          "container_ref": "rail_settlement_container", "new_container_ref": "rail_vault"},
     "rail_settlement_container"),
]


@pytest.mark.parametrize("op,args,old_id", RENAMES_THAT_KEEP_THE_DEFAULT_VALID,
                         ids=[row[0] for row in RENAMES_THAT_KEEP_THE_DEFAULT_VALID])
def test_every_rename_keeps_the_default_config_valid(default_doc, op, args, old_id):
    assert old_id in d.dump_yaml(default_doc)
    ctx = apply(default_doc, op, **args)
    # No field still holds the old id. A longer id that merely starts with it
    # (a penalty_fee_id built on the fee id) is another id and stays.
    assert old_id not in d.dump_yaml(ctx.doc).replace(f"{old_id}_", "")
    assert ctx.rebound, "a rename lists what it rewrote"
    assert_valid(ctx)


def test_renames_chain_in_one_batch(default_doc):
    ctx = registry.run_batch(default_doc, [
        {"op": "rename_vendor", "args": {"vendor_id": "vendor_alpha", "new_vendor_id": "vendor_one"}},
        {"op": "rename_product", "args": {"product_id": "prod_prepaid_alpha", "vendor_id": "vendor_one",
                                           "new_product_id": "prod_one"}},
        {"op": "rename_pop", "args": {"pop_id": "pop_main", "new_pop_id": "pop_one"}},
    ])
    link = d.require_pop(ctx.doc, "pop_one")["product_links"][0]
    assert (link["vendor_id"], link["product_id"]) == ("vendor_one", "prod_one")
    assert_valid(ctx)


# ============================================================ delete: products


def test_delete_product_is_refused_while_a_pop_link_names_it(any_doc):
    """Spec 97 acceptance criterion 7, first half: on a vendor with two
    products the default `on_reference` refuses and the refusal lists the
    link."""
    _name, doc = any_doc
    doc = with_spare_product(doc, "vendor_alpha")
    error = refused(doc, "delete_product", product_id="prod_prepaid_alpha")
    assert error.reason == "references_remain"
    assert error.operation == "delete_product"
    link = next(r for r in error.details["references"] if r["kind"] == "product_link"
                and r["owner"] == {"kind": "pop", "id": "pop_main"})
    assert link["path"] == "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]"
    assert link["description"]
    # The vendor keeps a product, so the dependents can be removed. No other
    # product declares the claims its opening rows open, so a rebind has no
    # target for them, and the refusal says so before the author chooses.
    assert error.details["choices"] == ["cancel", "remove_dependents", "cascade"]
    assert list(error.details["unavailable"]) == ["rebind"]
    why = error.details["unavailable"]["rebind"]
    assert "deposit_opening_balances[prod_prepaid_alpha/settlement]" in why
    assert "deposit_opening_balances[prod_prepaid_alpha/fees]" in why
    assert link["path"] not in why  # the link could name the other product
    assert error.details["also_deletes"] == []
    assert_paths(error)
    assert error.details["target"] == {
        "kind": "product", "vendor_id": "vendor_alpha", "product_id": "prod_prepaid_alpha"}
    # The same with the default spelled out.
    assert refused(doc, "delete_product", product_id="prod_prepaid_alpha",
                   on_reference="refuse").reason == "references_remain"


def test_delete_product_with_remove_dependents_lists_the_link_it_removes(any_doc):
    """Spec 97 acceptance criterion 7, second half."""
    name, doc = any_doc
    _bank_vendor, bank_product = BANKS[name]
    doc = with_spare_product(doc, "vendor_alpha")
    before = copy.deepcopy(doc)
    ctx = apply(doc, "delete_product", product_id="prod_prepaid_alpha", on_reference="remove_dependents")
    assert doc == before

    listed = removed(ctx)
    assert ("product", "vendor_alpha/prod_prepaid_alpha") in listed
    assert ("product_link", "pop_main -> vendor_alpha/prod_prepaid_alpha") in listed
    link = next(r for r in ctx.removed if r["kind"] == "product_link" and r["id"].startswith("pop_main"))
    assert link["path"] == "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]"
    assert link["why"] and link["operation"] == "delete_product"
    # The custodian rows that opened its claims are dependents too.
    assert ("deposit_opening", "prod_prepaid_alpha/settlement") in listed
    assert ("deposit_opening", "prod_prepaid_alpha/fees") in listed

    out = ctx.doc
    assert d.find_product(out, "prod_prepaid_alpha") is None
    assert d.find_product(out, "prod_spare") is not None  # the vendor stands
    for pop in d.pops(out):
        assert all(l["product_id"] != "prod_prepaid_alpha" for l in pop["product_links"])
    _v, bank = d.require_product(out, bank_product)
    assert all(r["holder_id"] != "prod_prepaid_alpha" for r in bank["deposit_opening_balances"])
    # Nothing was removed that the preview does not list: the document only
    # lost what `removed` names.
    assert "prod_prepaid_alpha" not in d.dump_yaml(out)


def test_delete_product_with_remove_dependents_can_leave_a_loadable_world(default_doc):
    doc = with_spare_product(default_doc, "vendor_beta")
    ctx = apply(doc, "delete_product", product_id="prod_prepaid_beta", on_reference="remove_dependents")
    assert ("product_link", "pop_main -> vendor_beta/prod_prepaid_beta") in removed(ctx)
    assert_valid(ctx)


# ---------------------------------------------- the last product of a vendor
#
# Spec 97 §Delete "Last product of a vendor", ADR-0012 decision 27, acceptance
# criterion 28. Both shipped documents give every vendor one product.


def _assert_last_product_paths(error: OperationError, vendor_id: str, product_id: str) -> None:
    details = error.details
    assert details["choices"] == ["cancel", "cascade"]
    assert set(details["unavailable"]) == {"rebind", "remove_dependents"}
    for why in details["unavailable"].values():
        assert f"'{product_id}' is the last product of vendor '{vendor_id}'" in why
        assert "adds another product to the vendor or deletes the vendor" in why
    assert details["also_deletes"] == [{"kind": "vendor", "vendor_id": vendor_id}]
    assert details["target"] == {"kind": "product", "vendor_id": vendor_id, "product_id": product_id}


def test_delete_of_a_linked_last_product_offers_cascade_and_says_why_not_the_other_paths(any_doc):
    """Criterion 28, the refusal: on the shipped documents unchanged, the
    delete of a linked product offers `cascade` and gives the reason `rebind`
    and `remove_dependents` cannot be used."""
    _name, doc = any_doc
    error = refused(doc, "delete_product", product_id="prod_prepaid_alpha")
    assert error.reason == "references_remain"
    assert "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]" in reference_paths(error)
    _assert_last_product_paths(error, "vendor_alpha", "prod_prepaid_alpha")
    assert "Choose on_reference: cascade." in error.message
    assert "rebind and remove_dependents cannot be used" in error.message
    assert "cascade also deletes vendor 'vendor_alpha'" in error.message


def test_cascade_on_a_last_product_also_deletes_the_vendor_and_lists_it(any_doc):
    """Criterion 28, the cascade: the preview lists the vendor, and both go."""
    name, doc = any_doc
    _bank_vendor, bank_product = BANKS[name]
    before = copy.deepcopy(doc)
    ctx = apply(doc, "delete_product", product_id="prod_prepaid_alpha", on_reference="cascade")
    assert doc == before

    assert [(r["kind"], r["id"]) for r in ctx.removed[:2]] == [
        ("product", "vendor_alpha/prod_prepaid_alpha"), ("vendor", "vendor_alpha")]
    assert ctx.removed[0]["why"] == "deleted by delete_product"
    assert ctx.removed[1]["why"] == "the delete leaves it with no product"
    assert ctx.removed[1]["path"] == "world.vendor_agents[vendor_alpha]"
    assert all(r["operation"] == "delete_product" for r in ctx.removed)
    listed = removed(ctx)
    assert ("product_link", "pop_main -> vendor_alpha/prod_prepaid_alpha") in listed
    assert ("deposit_opening", "prod_prepaid_alpha/settlement") in listed
    assert ("deposit_opening", "prod_prepaid_alpha/fees") in listed

    out = ctx.doc
    assert d.find_vendor(out, "vendor_alpha") is None
    assert d.find_product(out, "prod_prepaid_alpha") is None
    text = d.dump_yaml(out)
    assert "vendor_alpha" not in text and "prod_prepaid_alpha" not in text
    _v, bank = d.require_product(out, bank_product)
    assert all(r["holder_id"] != "prod_prepaid_alpha" for r in bank["deposit_opening_balances"])
    if name == "default":
        assert_valid(ctx)  # the other issuer still serves the Pop


def test_a_last_product_is_refused_on_every_path_but_cascade(default_doc):
    doc = with_spare_product(with_solo_vendor(default_doc, linked=True), "vendor_alpha")
    link_path = "world.pops[pop_main].product_links[vendor_solo/prod_solo]"
    paths = {
        "remove_dependents": {},
        # A rebind that is valid in itself: the link moves to another product.
        "rebind": {"rebind_map": {link_path: {"vendor_id": "vendor_alpha", "product_id": "prod_spare"}}},
    }
    for mode, extra in paths.items():
        error = refused(doc, "delete_product", product_id="prod_solo", on_reference=mode, **extra)
        assert error.reason == "would_leave_vendor_without_product", mode
        assert error.operation == "delete_product" and error.index == 0
        _assert_last_product_paths(error, "vendor_solo", "prod_solo")
        assert [r["path"] for r in error.details["references"]] == [link_path]
        assert error.details["vendor_id"] == "vendor_solo" and error.details["product_id"] == "prod_solo"
        assert error.details["companion"] == "create_product | delete_vendor"
        assert error.details["codes"] == ["E_WORLD_MISSING_VENDOR"]
        assert "cascade" in error.message


def test_an_unreferenced_last_product_is_refused_by_default_and_cascade_deletes_the_vendor(default_doc):
    """Spec 97 §Delete: the last-product rule holds also when nothing
    references the product, and the cascade settles the references to the
    vendor by the cascade rules."""
    doc = with_solo_vendor(default_doc, linked=False)
    # Another product binds a role to the vendor itself (by agent_id).
    _v, beta = d.require_product(doc, "prod_prepaid_beta")
    d.entity_roles(beta)["partner_vendor"] = {"agent_id": "vendor_solo"}

    for mode in (None, "refuse", "remove_dependents"):
        extra = {} if mode is None else {"on_reference": mode}
        error = refused(doc, "delete_product", product_id="prod_solo", **extra)
        assert error.reason == "would_leave_vendor_without_product", mode
        assert error.details["references"] == []
        _assert_last_product_paths(error, "vendor_solo", "prod_solo")

    ctx = apply(doc, "delete_product", product_id="prod_solo", on_reference="cascade")
    assert removed(ctx) == {
        ("product", "vendor_solo/prod_solo"), ("vendor", "vendor_solo"),
        ("role_binding", "vendor_beta/prod_prepaid_beta.partner_vendor")}
    assert d.find_vendor(ctx.doc, "vendor_solo") is None
    assert "partner_vendor" not in d.entity_roles(d.require_product(ctx.doc, "prod_prepaid_beta")[1])
    assert ctx.doc == default_doc  # exactly what was added is gone
    assert_valid(ctx)


def test_delete_of_the_last_product_passes_when_the_batch_adds_another_product(default_doc):
    doc = with_solo_vendor(default_doc, linked=True)
    delete = {"op": "delete_product", "args": {"product_id": "prod_solo", "on_reference": "remove_dependents"}}
    create = {"op": "create_product", "args": {
        "vendor_id": "vendor_solo", "product_id": "prod_solo_two", "product_label": "Solo two",
        "product_class": "SinkProduct", "pipeline_profile_id": "acquiring_pipeline",
        "entity_roles": {"self_agent": {"agent_id": "vendor_solo"},
                         "self_product": {"product_id": "prod_solo_two"}},
        "default_product_role": "self_product"}}
    for batch in ([delete, create], [create, delete]):
        ctx = registry.run_batch(doc, batch)
        products = [p["product_id"] for p in d.products_of(d.require_vendor(ctx.doc, "vendor_solo"))]
        assert products == ["prod_solo_two"]
        assert ("vendor", "vendor_solo") not in removed(ctx)
    # With another product in place first, the default refusal offers every
    # path: only a link names the product, and the link can name another one.
    with pytest.raises(OperationError) as info:
        registry.run_batch(doc, [create, {"op": "delete_product", "args": {"product_id": "prod_solo"}}])
    assert info.value.reason == "references_remain" and info.value.index == 1
    assert info.value.details["choices"] == ["cancel", "rebind", "remove_dependents", "cascade"]
    assert info.value.details["unavailable"] == {} and info.value.details["also_deletes"] == []


def test_delete_of_the_last_product_passes_when_the_batch_deletes_the_vendor(default_doc):
    ctx = registry.run_batch(default_doc, [
        {"op": "delete_product", "args": {"product_id": "prod_prepaid_beta",
                                           "on_reference": "remove_dependents"}},
        {"op": "delete_vendor", "args": {"vendor_id": "vendor_beta"}},
    ])
    assert d.find_vendor(ctx.doc, "vendor_beta") is None
    assert {("product", "vendor_beta/prod_prepaid_beta"), ("vendor", "vendor_beta")} <= removed(ctx)
    assert_valid(ctx)


# ------------------------------------------ the paths of a refusal in a batch
#
# Spec 97 §Delete: "The refusal lists the paths that can be used. For each
# path that cannot, it gives the reason." Inside a batch that is true of the
# batch: another operation may add the product that lets the vendor stand,
# or fail once a cascade has removed what it addresses.


def _op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


def _second_product(vendor_id: str, product_id: str) -> dict[str, Any]:
    return _op("create_product", vendor_id=vendor_id, product_id=product_id, product_label="Second",
               product_class="SinkProduct", pipeline_profile_id="acquiring_pipeline",
               entity_roles={"self_agent": {"agent_id": vendor_id}, "self_product": {"product_id": product_id}},
               default_product_role="self_product")


def _asks_for_a_path(error: OperationError) -> bool:
    return isinstance(error.details.get("choices"), list) and isinstance(error.details.get("unavailable"), dict)


def _with_path(batch: list[dict[str, Any]], index: int, path: str, **extra: Any) -> list[dict[str, Any]]:
    out = copy.deepcopy(batch)
    out[index]["args"].update(on_reference=path, **extra)
    return out


def _stands(doc: dict[str, Any], batch: list[dict[str, Any]]) -> bool:
    """Whether the batch can be applied, once every path question another
    operation of it still asks is answered with a path that refusal offers."""
    try:
        registry.run_batch(doc, batch)
        return True
    except OperationError as error:
        if not _asks_for_a_path(error) or "on_reference" in batch[error.index]["args"]:
            return False
        return any(_stands(doc, _with_path(batch, error.index, path))
                   for path in error.details["choices"][1:] if path != "rebind")


def question_in_batch(doc: dict[str, Any], batch: list[dict[str, Any]]) -> OperationError:
    """The path question a batch is refused with, checked against the batch:
    every path it offers stands when it is asked for, and no path it calls
    unavailable does (`rebind` apart: it needs a map)."""
    before = copy.deepcopy(doc)
    with pytest.raises(OperationError) as info:
        registry.run_batch(doc, batch)
    assert doc == before
    error = info.value
    assert _asks_for_a_path(error), error.to_dict()
    details = error.details
    assert details["choices"][0] == "cancel"
    assert not set(details["choices"]) & set(details["unavailable"])
    for path in details["choices"][1:]:
        if path != "rebind":
            assert _stands(doc, _with_path(batch, error.index, path)), f"{path} is offered and fails"
    for path, why in details["unavailable"].items():
        assert isinstance(why, str) and why
        if path != "rebind":
            assert not _stands(doc, _with_path(batch, error.index, path)), f"{path} is called unusable and stands"
    # The message says the same.
    by_reason: dict[str, list[str]] = {}
    for path, why in details["unavailable"].items():
        by_reason.setdefault(why, []).append(path)
    for why, paths in by_reason.items():
        assert f"{' and '.join(paths)} cannot be used: {why}." in error.message
    usable = details["choices"][1:]
    if usable:
        assert "Choose on_reference: " in error.message
        assert all(path in error.message.split("Choose on_reference: ")[1].split(".")[0] for path in usable)
    else:
        assert "No on_reference path can be used as the batch stands." in error.message
    return error


def test_refusal_in_a_batch_whose_later_operation_adds_the_vendors_other_product(default_doc):
    """A later `create_product` on the same vendor lets it stand:
    `remove_dependents` can be used, and a cascade cannot, because it deletes
    the vendor the later operation adds a product to."""
    delete = _op("delete_product", product_id="prod_prepaid_beta")
    create = _second_product("vendor_beta", "prod_beta_two")
    error = question_in_batch(default_doc, [delete, create])
    assert error.reason == "references_remain" and error.index == 0 and error.operation == "delete_product"
    details = error.details
    assert details["choices"] == ["cancel", "remove_dependents"]
    assert list(details["unavailable"]) == ["rebind", "cascade"]
    why = details["unavailable"]["cascade"]
    assert why.startswith("with this path the batch is refused at operation 2 (create_product): ")
    assert "vendor 'vendor_beta' is not in the document" in why
    # The last-product reason does not hold in this batch. What stops a
    # rebind is what the references are: no other holder declares the claims.
    assert "last product" not in details["unavailable"]["rebind"]
    assert "the document holds none for" in details["unavailable"]["rebind"]
    assert "last product" not in error.message
    assert "world.pops[pop_main].product_links[vendor_beta/prod_prepaid_beta]" in reference_paths(error)
    # The path it offers is applied, and the vendor keeps the new product.
    ctx = registry.run_batch(default_doc, _with_path([delete, create], 0, "remove_dependents"))
    assert [p["product_id"] for p in d.products_of(d.require_vendor(ctx.doc, "vendor_beta"))] == ["prod_beta_two"]
    # The cascade it calls unusable is refused where it says.
    with pytest.raises(OperationError) as info:
        registry.run_batch(default_doc, _with_path([delete, create], 0, "cascade"))
    assert info.value.reason == "not_found" and info.value.index == 1


def test_refusal_in_a_batch_whose_earlier_operation_added_the_vendors_other_product(default_doc):
    """The same two operations in the other order: the product is no last
    one when the delete runs, so a cascade deletes it alone and can be used."""
    delete = _op("delete_product", product_id="prod_prepaid_beta")
    create = _second_product("vendor_beta", "prod_beta_two")
    error = question_in_batch(default_doc, [create, delete])
    assert error.reason == "references_remain" and error.index == 1
    assert error.details["choices"] == ["cancel", "remove_dependents", "cascade"]
    assert list(error.details["unavailable"]) == ["rebind"]
    assert "the document holds none for" in error.details["unavailable"]["rebind"]
    assert error.details["also_deletes"] == []
    for path in ("remove_dependents", "cascade"):
        ctx = registry.run_batch(default_doc, _with_path([create, delete], 1, path))
        assert ("vendor", "vendor_beta") not in removed(ctx)
        assert d.find_product(ctx.doc, "prod_prepaid_beta") is None


@pytest.mark.parametrize("asked", ["remove_dependents", None], ids=["remove_dependents", "default"])
def test_the_delete_that_leaves_the_vendor_empty_is_the_one_refused(default_doc, asked):
    """Delete the last product, add another, delete that one too. The first
    delete is allowed: the batch adds another product after it. The third
    operation empties the vendor, so the refusal is raised for it, names its
    product, and offers the cascade, which stands."""
    first = _op("delete_product", product_id="prod_prepaid_beta", on_reference="remove_dependents")
    create = _second_product("vendor_beta", "prod_beta_two")
    last = _op("delete_product", product_id="prod_beta_two", **({"on_reference": asked} if asked else {}))
    batch = [first, create, last]
    error = question_in_batch(default_doc, batch)
    assert error.reason == "would_leave_vendor_without_product"
    assert error.index == 2 and error.operation == "delete_product"
    _assert_last_product_paths(error, "vendor_beta", "prod_beta_two")
    assert error.details["references"] == []
    assert f"on_reference={asked or 'refuse'} would leave vendor 'vendor_beta' with no product" in error.message
    assert "Choose on_reference: cascade." in error.message
    assert "cascade also deletes vendor 'vendor_beta'." in error.message
    assert "prod_prepaid_beta" not in error.message
    # The path it offers is applied: both products and the vendor go, all listed.
    ctx = registry.run_batch(default_doc, _with_path(batch, 2, "cascade"))
    assert d.find_vendor(ctx.doc, "vendor_beta") is None
    assert {("product", "vendor_beta/prod_prepaid_beta"), ("product", "vendor_beta/prod_beta_two"),
            ("vendor", "vendor_beta")} <= set(removed(ctx))
    # The same three operations with the product added first: the same refusal.
    other_order = question_in_batch(default_doc, [create, first, last])
    assert other_order.index == 2
    assert other_order.details == error.details


def test_a_product_added_after_the_last_delete_lets_every_earlier_delete_stand(default_doc):
    """Each delete removes the last product the vendor has at that moment,
    and the batch ends by adding one: no delete is refused."""
    batch = [
        _op("delete_product", product_id="prod_prepaid_beta", on_reference="remove_dependents"),
        _second_product("vendor_beta", "prod_beta_two"),
        _op("delete_product", product_id="prod_beta_two", on_reference="remove_dependents"),
        _second_product("vendor_beta", "prod_beta_three"),
    ]
    ctx = registry.run_batch(default_doc, batch)
    assert [p["product_id"] for p in d.products_of(d.require_vendor(ctx.doc, "vendor_beta"))] == ["prod_beta_three"]
    assert ("vendor", "vendor_beta") not in removed(ctx)


def test_the_first_question_of_a_batch_that_empties_the_vendor_later_is_its_own(default_doc):
    """The first delete asks for a path, and a later delete empties the
    vendor. The first is no last-product delete in this batch: it can take
    `remove_dependents`, and no reason calls its product a last one. Once it
    is answered, the delete that empties the vendor asks its own question."""
    first = _op("delete_product", product_id="prod_prepaid_beta")
    batch = [first, _second_product("vendor_beta", "prod_beta_two"),
             _op("delete_product", product_id="prod_beta_two")]
    error = question_in_batch(default_doc, batch)
    assert error.reason == "references_remain" and error.index == 0
    assert error.details["choices"] == ["cancel", "remove_dependents"]
    assert list(error.details["unavailable"]) == ["rebind", "cascade"]
    assert "last product" not in error.message
    assert error.details["unavailable"]["cascade"].startswith(
        "with this path the batch is refused at operation 2 (create_product): ")
    answered = _with_path(batch, 0, "remove_dependents")
    second = question_in_batch(default_doc, answered)
    assert second.index == 2 and second.reason == "would_leave_vendor_without_product"
    _assert_last_product_paths(second, "vendor_beta", "prod_beta_two")
    assert d.find_vendor(registry.run_batch(default_doc, _with_path(answered, 2, "cascade")).doc,
                         "vendor_beta") is None


def test_rebind_is_offered_on_a_last_product_when_the_batch_adds_another(default_doc):
    """`rebind` cannot be tried without a map, so it keeps the judgment of
    the references: here a link, which another product can take."""
    doc = with_solo_vendor(default_doc, linked=True)
    link_path = "world.pops[pop_main].product_links[vendor_solo/prod_solo]"
    delete = _op("delete_product", product_id="prod_solo")
    create = _second_product("vendor_solo", "prod_solo_two")
    error = question_in_batch(doc, [delete, create])
    assert error.details["choices"] == ["cancel", "rebind", "remove_dependents"]
    assert list(error.details["unavailable"]) == ["cascade"]
    assert "Choose on_reference: rebind (with rebind_map) or remove_dependents." in error.message
    assert "cascade also deletes" not in error.message
    ctx = registry.run_batch(doc, _with_path(
        [delete, create], 0, "rebind", rebind_map={link_path: {"product_id": "prod_acquiring"}}))
    assert rebound_paths(ctx) == {link_path}
    # Alone, the same delete is a last product's: only the cascade is offered.
    alone = refused(doc, "delete_product", product_id="prod_solo")
    _assert_last_product_paths(alone, "vendor_solo", "prod_solo")


def test_refusal_in_a_batch_whose_later_operation_asks_a_question_of_its_own(default_doc):
    """A later guided delete that is refused for its own references leaves
    the first question as it is alone, and is asked once the first is
    answered."""
    first = _op("delete_product", product_id="prod_prepaid_beta")
    later = _op("delete_profile", pipeline_profile_id="acquiring_pipeline")
    batch = [first, later]
    error = question_in_batch(default_doc, batch)
    assert error.reason == "references_remain" and error.index == 0 and error.operation == "delete_product"
    _assert_last_product_paths(error, "vendor_beta", "prod_prepaid_beta")
    assert error.details == refused(default_doc, "delete_product", product_id="prod_prepaid_beta").details
    # `remove_dependents` on the first is not what the batch stops at next,
    # and it still cannot be used: once the later question is answered the
    # vendor is left with no product.
    with pytest.raises(OperationError) as info:
        registry.run_batch(default_doc, _with_path(batch, 0, "remove_dependents"))
    assert info.value.index == 1 and info.value.reason == "references_remain"
    with pytest.raises(OperationError) as info:
        registry.run_batch(default_doc, _with_path(_with_path(batch, 0, "remove_dependents"), 1, "cascade"))
    assert info.value.index == 0 and info.value.reason == "would_leave_vendor_without_product"
    # With the first answered, the later delete asks, and its paths are its own.
    answered = _with_path(batch, 0, "cascade")
    second = question_in_batch(default_doc, answered)
    assert second.reason == "references_remain" and second.index == 1 and second.operation == "delete_profile"
    assert second.details["target"] == {"kind": "profile", "pipeline_profile_id": "acquiring_pipeline"}
    alone = refused(default_doc, "delete_profile", pipeline_profile_id="acquiring_pipeline")
    assert second.details["choices"] == alone.details["choices"]
    assert reference_paths(second) == reference_paths(alone)
    # The other order asks the profile's question first, with the same paths.
    swapped = question_in_batch(default_doc, [later, first])
    assert swapped.index == 0 and swapped.operation == "delete_profile"
    assert swapped.details["choices"] == alone.details["choices"]


def test_a_refusal_raised_at_the_end_of_a_batch_is_judged_in_the_batch_too(default_doc):
    """The last-product refusal comes from a check deferred to the end of the
    batch. A later operation on the vendor makes the cascade unusable too,
    and the refusal then says no path is left."""
    doc = with_solo_vendor(default_doc, linked=False)
    delete = _op("delete_product", product_id="prod_solo", on_reference="remove_dependents")
    rename = _op("rename_vendor", vendor_id="vendor_solo", new_vendor_id="vendor_single")
    before = copy.deepcopy(doc)
    with pytest.raises(OperationError) as info:
        registry.run_batch(doc, [delete, rename])
    assert doc == before
    error = info.value
    assert error.reason == "would_leave_vendor_without_product" and error.index == 0
    assert error.details["choices"] == ["cancel"]
    assert list(error.details["unavailable"]) == ["rebind", "remove_dependents", "cascade"]
    # Raised after the rename: the vendor is named by the id it has now, and by the one it had.
    last = "'prod_solo' is the last product of vendor 'vendor_single' (vendor 'vendor_solo' when the operation ran)"
    assert last in error.details["unavailable"]["rebind"] and last in error.details["unavailable"]["remove_dependents"]
    assert error.details["unavailable"]["cascade"].startswith(
        "with this path the batch is refused at operation 2 (rename_vendor): ")
    assert "No on_reference path can be used as the batch stands." in error.message
    with pytest.raises(OperationError) as info:
        registry.run_batch(doc, _with_path([delete, rename], 0, "cascade"))
    assert info.value.reason == "not_found" and info.value.index == 1
    # An unrelated later operation changes nothing of the answer.
    unrelated = _op("rename_pop", pop_id="pop_main", new_pop_id="pop_first")
    with pytest.raises(OperationError) as info:
        registry.run_batch(doc, [delete, unrelated])
    assert info.value.index == 0
    _assert_last_product_paths(info.value, "vendor_solo", "prod_solo")
    assert registry.run_batch(doc, _with_path([delete, unrelated], 0, "cascade")).doc != doc


def test_a_refusal_raised_at_the_end_of_a_batch_names_the_vendor_a_later_operation_renamed(default_doc):
    """The last-product refusal is built when the delete runs and raised
    after the batch. A vendor renamed in between is named by the id it has
    at the end of the batch; the text gives both ids."""
    doc = with_solo_vendor(default_doc, linked=True)
    delete = _op("delete_product", product_id="prod_solo", on_reference="remove_dependents")
    key_when_run = {"kind": "product", "vendor_id": "vendor_solo", "product_id": "prod_solo"}
    link = "world.pops[pop_main].product_links[vendor_solo/prod_solo]"

    def refusal(*later: dict[str, Any], first: dict[str, Any] = delete) -> OperationError:
        before = copy.deepcopy(doc)
        with pytest.raises(OperationError) as info:
            registry.run_batch(doc, [first, *later])
        assert doc == before
        error = info.value
        assert (error.reason, error.index, error.operation) == (
            "would_leave_vendor_without_product", 0, "delete_product")
        return error

    # Nothing renamed: the ids the delete ran with, and no second key.
    for later in ([], [_op("set_scenario", seed=7)], [_op("rename_pop", pop_id="pop_main", new_pop_id="pop_first")]):
        error = refusal(*later)
        _assert_last_product_paths(error, "vendor_solo", "prod_solo")
        assert error.details["vendor_id"] == "vendor_solo" and "target_when_run" not in error.details
        assert "would leave vendor 'vendor_solo' with no product." in error.message
        assert "when the operation ran" not in error.message

    # Renamed once, and renamed again: the last id, whatever stands between.
    once = [_op("rename_vendor", vendor_id="vendor_solo", new_vendor_id="vendor_single")]
    chain = [*once, _op("rename_pop", pop_id="pop_main", new_pop_id="pop_first"),
             _op("rename_vendor", vendor_id="vendor_single", new_vendor_id="vendor_one")]
    for later, now in ((once, "vendor_single"), (chain, "vendor_one")):
        error = refusal(*later)
        details = error.details
        assert details["target"] == {"kind": "product", "vendor_id": now, "product_id": "prod_solo"}
        assert details["target_when_run"] == key_when_run
        assert (details["vendor_id"], details["product_id"]) == (now, "prod_solo")
        assert details["also_deletes"] == [{"kind": "vendor", "vendor_id": now}]
        both = f"vendor '{now}' (vendor 'vendor_solo' when the operation ran)"
        assert f"delete_product: on_reference=remove_dependents would leave {both} with no product." in error.message
        for path in ("rebind", "remove_dependents"):
            assert f"'prod_solo' is the last product of {both}" in details["unavailable"][path]
            assert details["unavailable"][path] in error.message
        # The cascade is no way out either: the rename that follows finds no vendor.
        assert details["choices"] == ["cancel"]
        assert details["unavailable"]["cascade"].startswith(
            "with this path the batch is refused at operation 2 (rename_vendor): ")
        # The references are those the delete listed when it ran.
        assert reference_paths(error) == {link}
        assert details["references"][0]["target"] == {"vendor_id": "vendor_solo", "product_id": "prod_solo"}

    # A rebind that is valid in itself is refused the same way, after the batch.
    rebind = _op("delete_product", product_id="prod_solo", on_reference="rebind",
                 rebind_map={link: {"product_id": "prod_acquiring"}})
    error = refusal(*once, first=rebind)
    assert error.details["target"]["vendor_id"] == "vendor_single"
    assert error.details["target_when_run"] == key_when_run
    assert ("delete_product: on_reference=rebind would leave vendor 'vendor_single' "
            "(vendor 'vendor_solo' when the operation ran) with no product.") in error.message

    # A vendor renamed before the delete ran was never known by another id.
    renamed_first = [once[0], _op("delete_product", product_id="prod_solo", vendor_id="vendor_single",
                                  on_reference="remove_dependents")]
    with pytest.raises(OperationError) as info:
        registry.run_batch(doc, renamed_first)
    assert info.value.index == 1 and "target_when_run" not in info.value.details
    _assert_last_product_paths(info.value, "vendor_single", "prod_solo")
    assert "when the operation ran" not in info.value.message

    # The batch that lets the vendor stand is applied under the new id.
    ctx = registry.run_batch(doc, [delete, *once, _second_product("vendor_single", "prod_solo_two")])
    assert [p["product_id"] for p in d.products_of(d.require_vendor(ctx.doc, "vendor_single"))] == ["prod_solo_two"]


def test_a_single_operation_is_judged_once(default_doc, monkeypatch):
    """A batch of one operation keeps the delete's own answer: nothing is tried."""
    tried = []
    monkeypatch.setattr(registry, "_try_path", lambda *args: tried.append(args))
    refused(default_doc, "delete_product", product_id="prod_prepaid_beta")
    refused(default_doc, "delete_product", product_id="prod_prepaid_beta", on_reference="remove_dependents")
    assert tried == []


def test_a_trial_starts_no_trial(default_doc, monkeypatch):
    """Each path is tried once in the batch, whatever the other operations ask."""
    tried = []
    real = registry._try_path

    def counting(doc, operations, index, path):
        tried.append((index, path))
        return real(doc, operations, index, path)

    monkeypatch.setattr(registry, "_try_path", counting)
    with pytest.raises(OperationError):
        registry.run_batch(default_doc, [
            _op("delete_product", product_id="prod_prepaid_beta"),
            _op("delete_profile", pipeline_profile_id="acquiring_pipeline"),
            _op("delete_pop", pop_id="pop_main")])
    assert tried == [(0, "remove_dependents"), (0, "cascade")]


# ------------------------------------------- rebind asked on a last product


def test_rebind_asked_on_a_last_product_is_refused_as_a_last_product_whatever_the_map(default_doc):
    """Spec 97 §Delete: on a last product `rebind` is refused, and the
    refusal offers `cascade` and gives the reason. No map changes that, so a
    caller is not sent to look for a better one."""
    maps = {
        "no map": {},
        "a target that is not there": {"rebind_map": {"*": {"product_id": "prod_nowhere"}}},
        "a target the references cannot name": {"rebind_map": {"*": {"product_id": "prod_prepaid_alpha"}}},
        "a path that is no reference": {"rebind_map": {"world.pops[nobody]": {"product_id": "prod_prepaid_alpha"}}},
    }
    alone = refused(default_doc, "delete_product", product_id="prod_prepaid_beta")
    for what, extra in maps.items():
        error = refused(default_doc, "delete_product", product_id="prod_prepaid_beta",
                        on_reference="rebind", **extra)
        assert error.reason == "would_leave_vendor_without_product", what
        assert error.operation == "delete_product" and error.index == 0
        _assert_last_product_paths(error, "vendor_beta", "prod_prepaid_beta")
        assert error.details["references"] == alone.details["references"]
        assert "on_reference=rebind would leave vendor 'vendor_beta' with no product" in error.message
        assert "Choose on_reference: cascade." in error.message
        assert "rebind and remove_dependents cannot be used" in error.message
        assert "cascade also deletes vendor 'vendor_beta'" in error.message


def test_rebind_asked_on_a_last_product_is_judged_on_its_map_when_the_batch_lets_the_vendor_stand(default_doc):
    """With another product added in the same batch the last-product reason
    does not hold, and a rebind is refused for what its map lacks."""
    doc = with_solo_vendor(default_doc, linked=True)
    link_path = "world.pops[pop_main].product_links[vendor_solo/prod_solo]"
    create = _second_product("vendor_solo", "prod_solo_two")

    def rebind(**extra: Any) -> dict[str, Any]:
        return _op("delete_product", product_id="prod_solo", on_reference="rebind", **extra)

    for batch in ([rebind(), create], [create, rebind()]):
        with pytest.raises(OperationError) as info:
            registry.run_batch(doc, batch)
        assert info.value.reason == "missing_argument" and info.value.details["missing"] == ["rebind_map"]
        assert info.value.operation == "delete_product" and info.value.index == batch.index(rebind())
    nowhere = rebind(rebind_map={"*": {"product_id": "prod_nowhere"}})
    for batch in ([nowhere, create], [create, nowhere]):
        with pytest.raises(OperationError) as info:
            registry.run_batch(doc, batch)
        assert info.value.reason == "rebind_target_invalid" and info.value.details["path"] == link_path
        assert info.value.index == batch.index(nowhere)
    # A later operation that does not let the vendor stand leaves the last-product refusal.
    with pytest.raises(OperationError) as info:
        registry.run_batch(doc, [nowhere, _op("rename_pop", pop_id="pop_main", new_pop_id="pop_first")])
    assert info.value.reason == "would_leave_vendor_without_product" and info.value.index == 0
    _assert_last_product_paths(info.value, "vendor_solo", "prod_solo")
    # A map that is valid in itself is applied when the vendor stands.
    valid = rebind(rebind_map={link_path: {"product_id": "prod_acquiring"}})
    for batch in ([valid, create], [create, valid]):
        ctx = registry.run_batch(doc, batch)
        assert rebound_paths(ctx) == {link_path}
        assert [p["product_id"] for p in d.products_of(d.require_vendor(ctx.doc, "vendor_solo"))] == ["prod_solo_two"]


# ------------------------------------------------ a malformed products list


@pytest.mark.parametrize("junk", ["junk", None, 7, ["prod_x"]])
def test_an_entry_of_products_that_is_no_mapping_is_no_product(default_doc, junk):
    """A draft may hold anything. An entry of `products` that is not a
    mapping is no product: the refusal, the cascade and the check at the end
    of the batch all read the vendor's one product as its last."""
    doc = copy.deepcopy(default_doc)
    d.products_of(d.require_vendor(doc, "vendor_beta")).append(junk)
    error = refused(doc, "delete_product", product_id="prod_prepaid_beta")
    assert error.reason == "references_remain"
    _assert_last_product_paths(error, "vendor_beta", "prod_prepaid_beta")
    for mode in ("remove_dependents", "rebind"):
        asked = refused(doc, "delete_product", product_id="prod_prepaid_beta", on_reference=mode)
        assert asked.reason == "would_leave_vendor_without_product", mode
        _assert_last_product_paths(asked, "vendor_beta", "prod_prepaid_beta")
    ctx = apply(doc, "delete_product", product_id="prod_prepaid_beta", on_reference="cascade")
    assert [(r["kind"], r["id"]) for r in ctx.removed[:2]] == [
        ("product", "vendor_beta/prod_prepaid_beta"), ("vendor", "vendor_beta")]
    assert d.find_vendor(ctx.doc, "vendor_beta") is None
    # The same document a delete of the vendor leaves.
    assert ctx.doc == apply(doc, "delete_vendor", vendor_id="vendor_beta", on_reference="cascade").doc
    # A vendor that holds only such entries is not swept up by another cascade.
    d.vendors(doc).append({"vendor_id": "vendor_hollow", "vendor_label": "Hollow", "products": [junk]})
    ctx = apply(doc, "delete_product", product_id="prod_prepaid_beta", on_reference="cascade")
    assert d.find_vendor(ctx.doc, "vendor_hollow") is not None


def test_delete_product_unknown_is_not_found(default_doc):
    assert refused(default_doc, "delete_product", product_id="prod_nowhere").reason == "not_found"
    assert refused(default_doc, "delete_product", product_id="prod_prepaid_alpha",
                   on_reference="sometimes").reason == "invalid_argument"


# ============================================================== delete: rebind


def test_delete_with_rebind_to_a_missing_target_fails_and_changes_nothing(any_doc):
    """Spec 97 acceptance criterion 19."""
    _name, doc = any_doc
    doc = with_spare_product(doc, "vendor_alpha")
    before = copy.deepcopy(doc)
    with pytest.raises(OperationError) as info:
        apply(doc, "delete_product", product_id="prod_prepaid_alpha", on_reference="rebind",
              rebind_map={"*": {"product_id": "prod_nowhere"}})
    assert info.value.reason == "rebind_target_invalid"
    assert info.value.details["target"] == {"product_id": "prod_nowhere"}
    assert info.value.details["references"]
    assert doc == before


def test_delete_with_rebind_refuses_other_invalid_targets(default_doc):
    doc = with_spare_product(default_doc, "vendor_alpha")
    delete = {"product_id": "prod_prepaid_alpha", "on_reference": "rebind"}
    # The entity being deleted.
    assert refused(doc, "delete_product", **delete,
                   rebind_map={"*": {"product_id": "prod_prepaid_alpha"}}).reason == "rebind_target_invalid"
    # A link the Pop already has.
    error = refused(doc, "delete_product", **delete, rebind_map={"*": {"product_id": "prod_prepaid_beta"}})
    assert error.reason == "rebind_target_invalid" and "already links" in error.message
    # No map at all, and a map that covers only some references.
    error = refused(doc, "delete_product", **delete)
    assert error.reason == "missing_argument" and error.details["missing"] == ["rebind_map"]
    link_path = "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]"
    spare = {"product_id": "prod_spare"}
    error = refused(doc, "delete_product", **delete, rebind_map={link_path: spare})
    assert error.reason == "rebind_target_invalid" and "no target" in error.message
    # A path that is not a remaining reference.
    error = refused(doc, "delete_product", **delete,
                    rebind_map={"*": spare, "world.pops[pop_main].nothing": spare})
    assert error.reason == "rebind_target_invalid"
    assert error.details["unknown_paths"] == ["world.pops[pop_main].nothing"]


def test_a_rebind_target_has_one_closed_shape_per_operation(default_doc):
    """A target is the group of pickers the catalog declares for the
    operation. Anything else is refused on the arguments, before the delete
    looks at the document."""
    doc = with_spare_product(default_doc, "vendor_alpha")
    delete = {"product_id": "prod_prepaid_alpha", "on_reference": "rebind"}
    # A bare id is not a target.
    error = refused(doc, "delete_product", **delete, rebind_map={"*": "prod_spare"})
    assert error.reason == "invalid_argument" and error.details["argument"] == "rebind_map"
    link_path = "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]"
    error = refused(doc, "delete_product", **delete, rebind_map={link_path: "prod_spare"})
    assert error.reason == "invalid_argument" and error.details["argument"] == "rebind_map"
    # A product target carries its product_id.
    error = refused(doc, "delete_product", **delete, rebind_map={"*": {"vendor_id": "vendor_alpha"}})
    assert error.reason == "invalid_argument" and error.details["missing"] == ["product_id"]
    # A key the group does not have.
    error = refused(doc, "delete_product", **delete,
                    rebind_map={"*": {"product_id": "prod_spare", "pop_id": "pop_main"}})
    assert error.reason == "unknown_argument" and error.details["unknown"] == ["pop_id"]
    for path in ("*", link_path):
        error = refused(doc, "delete_ledger", pipeline_profile_id="prepaid_card_pipeline",
                        ledger_ref="customer_funds", on_reference="rebind",
                        rebind_map={path: {"ledger_ref": "settlement_funds",
                                           "container_ref": "customer_funds_container"}})
        assert error.reason == "unknown_argument" and error.details["accepted"] == ["ledger_ref"]
    # delete_vendor and delete_profile name targets of several kinds; a
    # reference whose kind the target does not carry has no target.
    error = refused(default_doc, "delete_vendor", vendor_id="vendor_merchants_row", on_reference="rebind",
                    rebind_map={"*": {"vendor_id": "vendor_acquirer"}})
    assert error.reason == "rebind_target_invalid" and "carries its product_id" in error.message


def test_delete_with_rebind_refuses_a_target_of_the_wrong_class(default_doc):
    # A Pop's custodian and a correspondent are custodians.
    error = refused(default_doc, "delete_vendor", vendor_id="vendor_proto_bank", on_reference="rebind",
                    rebind_map={"*": {"product_id": "prod_bank_transfer"}})
    assert error.reason == "rebind_target_invalid"
    assert error.details["codes"] == ["E_CUSTODIAN_INVALID"]
    # A channel link names a channel.
    error = refused(default_doc, "delete_vendor", vendor_id="vendor_merchants_row", on_reference="rebind",
                    rebind_map={"*": {"product_id": "prod_acquiring"}})
    assert error.reason == "rebind_target_invalid"
    assert error.details["codes"] == ["E_CHANNEL_LINK_CLASS_INVALID"]


def test_rebind_accepts_invalid_target_a_holder_that_already_has_the_row(default_doc):
    """Finding rebind-accepts-invalid-target (a): an opening claim row is not
    handed to a holder the custodian already opens that claim for."""
    doc = with_spare_product(default_doc, "vendor_alpha")
    link_path = "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]"
    error = refused(doc, "delete_product", product_id="prod_prepaid_alpha", on_reference="rebind",
                    rebind_map={link_path: {"product_id": "prod_spare"},
                                "*": {"product_id": "prod_prepaid_beta"}})
    assert error.reason == "rebind_target_invalid"
    assert error.details["codes"] == ["E_CLAIM_REF_INVALID"]
    assert "already has an opening row" in error.message
    assert error.details["path"].endswith("deposit_opening_balances[prod_prepaid_alpha/settlement]")
    # The rows can still go with the product.
    assert_valid(apply(doc, "delete_product", product_id="prod_prepaid_alpha",
                       on_reference="remove_dependents"))


def test_rebind_accepts_invalid_target_a_holder_that_declares_no_such_claim(default_doc):
    """Finding rebind-accepts-invalid-target (b): an opening claim row is not
    handed to a holder that declares no such claim at that custodian."""
    error = refused(default_doc, "delete_vendor", vendor_id="vendor_beta", on_reference="rebind",
                    rebind_map={"*": {"product_id": "prod_acquiring"}})
    assert error.reason == "rebind_target_invalid"
    assert error.details["codes"] == ["E_CLAIM_REF_INVALID"]
    assert "declares no claim" in error.message


def test_rebind_accepts_invalid_target_two_rows_handed_to_one_holder(default_doc):
    """Finding rebind-accepts-invalid-target (a), within one delete: two rows
    of one claim_ref are not both handed to the same holder."""
    doc = copy.deepcopy(default_doc)
    d.vendors(doc).append({"vendor_id": "vendor_gamma", "vendor_label": "Gamma", "operational": True,
                           "products": []})
    _v, beta = d.require_product(doc, "prod_prepaid_beta")
    _v, bank = d.require_product(doc, "prod_proto_bank_deposits")
    for product_id in ("prod_gamma_one", "prod_gamma_two", "prod_gamma_three"):
        d.products_of(d.require_vendor(doc, "vendor_gamma")).append({
            "product_id": product_id, "product_label": product_id, "product_class": "GenericProduct",
            "pipeline_role_bindings": {"entity_roles": {
                "correspondent_product": dict(d.entity_roles(beta)["correspondent_product"])}},
            "claims": [{"claim_ref": "fees", "custodian_role": "correspondent_product"}]})
    for product_id in ("prod_gamma_one", "prod_gamma_two"):
        bank["deposit_opening_balances"].append(
            {"holder_id": product_id, "claim_ref": "fees", "opening_amount": 0.0, "currency": "USD"})
    batch = [{"op": "delete_product", "args": {
        "product_id": product_id, "on_reference": "rebind", "rebind_map": {"*": {"product_id": "prod_gamma_three"}}}}
        for product_id in ("prod_gamma_one", "prod_gamma_two")]
    ctx = registry.run_batch(doc, batch[:1])
    assert [r["to"] for r in ctx.rebound] == ["vendor_gamma/prod_gamma_three"]
    with pytest.raises(OperationError) as info:
        registry.run_batch(doc, batch)
    assert info.value.reason == "rebind_target_invalid" and "already has an opening row" in info.value.message


def test_rebind_accepts_invalid_target_a_context_scoped_container(default_doc):
    """Finding rebind-accepts-invalid-target (c): an opening row and a payment
    policy source are not pointed at a context-scoped container."""
    error = refused(default_doc, "delete_container", pipeline_profile_id="prepaid_card_pipeline",
                    container_ref="customer_funds_cash_container", on_reference="rebind",
                    rebind_map={"*": {"container_ref": "customer_funds_container"}})
    assert error.reason == "rebind_target_invalid"
    assert error.details["codes"] == ["E_CONTEXT_CONTAINER_MISUSE"]
    assert error.details["path"].endswith("value_container_balances[customer_funds_cash_container]")
    # A payment policy source, on its own path.
    key = {"pipeline_profile_id": "custodian_deposit_pipeline", "container_ref": "custodian_cash_container"}
    doc = copy.deepcopy(default_doc)
    d.require_profile(doc, "custodian_deposit_pipeline")["value_container_construction"].append(
        {"container_ref": "second_cash_container", "path_pattern": "[Container][{product_role}][Cash-2]"})
    paths = reference_paths(refused(doc, "delete_container", **key))
    policy_paths = {p for p in paths if "settlement_payment_policies" in p}
    assert policy_paths and policy_paths != paths
    error = refused(doc, "delete_container", **key, on_reference="rebind",
                    rebind_map={"*": {"container_ref": "second_cash_container"},
                                **{p: {"container_ref": "deposit_container"} for p in policy_paths}})
    assert error.reason == "rebind_target_invalid"
    assert error.details["path"] in policy_paths
    assert "E_CONTEXT_CONTAINER_MISUSE" in error.details["codes"]
    # A container that is not context-scoped is a target for both.
    ctx = apply(doc, "delete_container", **key, on_reference="rebind",
                rebind_map={"*": {"container_ref": "second_cash_container"}})
    assert rebound_paths(ctx) == paths
    assert_valid(ctx)


def test_delete_product_with_rebind_points_every_reference_at_the_target(default_doc):
    doc = with_spare_product(default_doc, "vendor_alpha")
    # The target of an opening claim row declares that claim at the custodian.
    _v, issuer = d.require_product(doc, "prod_prepaid_alpha")
    _v, spare = d.require_product(doc, "prod_spare")
    spare["claims"] = copy.deepcopy(issuer["claims"])
    spare["pipeline_role_bindings"] = {"entity_roles": {
        "correspondent_product": dict(d.entity_roles(issuer)["correspondent_product"])}}
    paths = sorted(reference_paths(refused(doc, "delete_product", product_id="prod_prepaid_alpha")))
    ctx = apply(doc, "delete_product", product_id="prod_prepaid_alpha", on_reference="rebind",
                rebind_map={path: {"product_id": "prod_spare", "vendor_id": "vendor_alpha"} for path in paths})
    assert rebound_paths(ctx) == set(paths)
    assert all(r["to"] in ("vendor_alpha/prod_spare", "prod_spare") for r in ctx.rebound)
    out = ctx.doc
    assert d.find_product(out, "prod_prepaid_alpha") is None
    assert ("vendor_alpha", "prod_spare") in [
        (l["vendor_id"], l["product_id"]) for l in d.require_pop(out, "pop_main")["product_links"]]
    _v, bank = d.require_product(out, "prod_proto_bank_deposits")
    assert [r["holder_id"] for r in bank["deposit_opening_balances"]].count("prod_spare") == 2
    assert removed(ctx) == {("product", "vendor_alpha/prod_prepaid_alpha")}
    # The opening rows now open another holder's claims: each amount is named.
    assert sorted((f["amount"], f["holder"], f["opening_amount"]) for f in ctx.money_facts) == [
        ("Opening claim at a custodian", "holder_id 'prod_spare', claim_ref 'fees'", 15000.0),
        ("Opening claim at a custodian", "holder_id 'prod_spare', claim_ref 'settlement'", 10000000.0)]
    assert all(f["profile_and_field"] and f["payment_source"] and f["runtime_resolution"]
               for f in ctx.money_facts)


def test_delete_vendor_with_rebind_moves_a_channel_link_and_stays_valid(fixture_doc):
    ctx = apply(fixture_doc, "delete_vendor", vendor_id="vendor_qr_row", on_reference="rebind",
                rebind_map={"*": {"product_id": "prod_card_acceptance", "vendor_id": "vendor_merchants_row"}})
    link = d.require_pop(ctx.doc, "pop_qr")["channel_links"][0]
    assert (link["vendor_id"], link["product_id"]) == ("vendor_merchants_row", "prod_card_acceptance")
    assert ctx.rebound == [{
        "path": "world.pops[pop_qr].channel_links[vendor_qr_row/prod_qr_acceptance]",
        "from": "vendor_qr_row/prod_qr_acceptance", "to": "vendor_merchants_row/prod_card_acceptance",
        "operation": "delete_vendor"}]
    assert removed(ctx) == {("vendor", "vendor_qr_row"), ("product", "vendor_qr_row/prod_qr_acceptance")}
    assert_valid(ctx)


def test_delete_custodian_offers_rebind_only_when_another_custodian_can_take_the_references(any_doc):
    """The refusal says before the author chooses whether a rebind has a
    target: a custodian reference takes a custodian, and nothing else."""
    name, doc = any_doc
    bank_vendor, bank_product = BANKS[name]
    error = refused(doc, "delete_vendor", vendor_id=bank_vendor)
    assert error.details["choices"] == ["cancel", "remove_dependents", "cascade"]
    assert list(error.details["unavailable"]) == ["rebind"]
    for path in reference_paths(error):
        assert path in error.details["unavailable"]["rebind"]
    assert_paths(error)
    # With a second custodian in the document every reference has a target.
    error = refused(with_second_bank(doc, bank_vendor, bank_product), "delete_vendor", vendor_id=bank_vendor)
    assert error.details["choices"] == ["cancel", "rebind", "remove_dependents", "cascade"]
    assert error.details["unavailable"] == {}


def test_delete_custodian_with_rebind_names_the_opening_rows_still_to_author(any_doc):
    name, doc = any_doc
    bank_vendor, bank_product = BANKS[name]
    doc = with_second_bank(doc, bank_vendor, bank_product)
    ctx = apply(doc, "delete_vendor", vendor_id=bank_vendor, on_reference="rebind",
                rebind_map={"*": {"product_id": "prod_bank_two"}})
    _v, issuer = d.require_product(ctx.doc, "prod_prepaid_alpha")
    assert d.entity_roles(issuer)["correspondent_product"] == {"product_id": "prod_bank_two"}
    if name == "default":
        assert d.require_pop(ctx.doc, "pop_main")["own_funds"]["custodian_product"] == {
            "vendor_id": "vendor_bank_two", "product_id": "prod_bank_two"}
    # The claims' opening rows were rows of the deleted custodian: listed as
    # removed, and the preview says what is still to author.
    assert ("deposit_opening", "prod_prepaid_alpha/settlement") in removed(ctx)
    notes = [n for n in ctx.notes if n["kind"] == "rebind"]
    assert notes and all(n["companion"] == "set_deposit_opening" for n in notes)
    if name == "default":
        # The banked Pop's claim has no opening row at the new custodian yet.
        assert error_codes(ctx) == ["E_POP_CLAIM_OPENING_INVALID"]
    else:
        assert_valid(ctx)  # unbanked Pops; the issuer's claims open at nothing


# ============================================================= delete: cascade


def test_cascade_lists_everything_it_removes(default_doc):
    ctx = apply(default_doc, "delete_profile", pipeline_profile_id="funding_rail_pipeline",
                on_reference="cascade")
    assert removed(ctx) == {
        ("profile", "funding_rail_pipeline"),
        # The product cannot stand without its profile, nor the vendor without a product.
        ("product", "vendor_funding_row/prod_bank_transfer"),
        ("vendor", "vendor_funding_row"),
        # The issuer demand whose only trigger was a demand of the deleted profile.
        ("demand", "prepaid_card_pipeline/sd_load_rail_to_issuer"),
        # Rules that demand triggered, and the roles that named the product.
        ("posting_rule", "prepaid_card_pipeline/posting_rules[2] <- sd_load_rail_to_issuer"),
        ("asset_transfer", "prepaid_card_pipeline/asset_transfer_rules[0] <- sd_load_rail_to_issuer"),
        ("role_binding", "vendor_alpha/prod_prepaid_alpha.funding_rail_product"),
        ("role_binding", "vendor_beta/prod_prepaid_beta.funding_rail_product"),
    }
    assert all(r["why"] and r["path"] for r in ctx.removed)
    out = ctx.doc
    assert d.find_profile(out, "funding_rail_pipeline") is None
    assert d.find_vendor(out, "vendor_funding_row") is None
    issuer = d.require_profile(out, "prepaid_card_pipeline")
    assert d.find_demand(issuer, "sd_load_rail_to_issuer") is None
    assert "sd_load_rail_to_issuer" not in d.dump_yaml(out)
    # What still stands is what remove_dependents would also have left.
    assert d.find_demand(issuer, "sd_withdraw_issuer_to_rail") is not None


def test_cascade_removes_what_the_document_loses_and_nothing_else(default_doc):
    """Every entity that is gone after a cascade is named in `removed`."""
    ctx = apply(default_doc, "delete_profile", pipeline_profile_id="processor_services_pipeline",
                on_reference="cascade")
    listed = removed(ctx)

    def ids(doc):
        out = {("vendor", v["vendor_id"]) for v in d.vendors(doc)}
        out |= {("product", f"{v['vendor_id']}/{p['product_id']}") for v, p in d.iter_products(doc)}
        out |= {("pop", p["pop_id"]) for p in d.pops(doc)}
        for profile in d.profiles(doc):
            pid = profile["pipeline_profile_id"]
            out.add(("profile", pid))
            out |= {("fee", f"{pid}/{f['fee_id']}") for _s, f in d.iter_fees(profile)}
            out |= {("demand", f"{pid}/{x['settlement_demand_id']}") for _s, x in d.iter_demands(profile)}
        return out

    gone = ids(default_doc) - ids(ctx.doc)
    # The profile's own fees go with the profile; everything else is listed.
    gone = {g for g in gone if not g[1].startswith("processor_services_pipeline/")}
    assert gone <= listed
    assert ("fee", "prepaid_card_pipeline/fee_issuer_cardholder_2pct") in gone
    assert ("vendor", "vendor_processor") in gone


def test_cascade_deletes_a_fee_only_when_no_trigger_is_left_to_it(default_doc):
    delete = {"pipeline_profile_id": "processor_services_pipeline",
              "intent_id": "Purchase-Clearing-Processor", "on_reference": "cascade"}
    # The issuer's cardholder fee is triggered only by the intent the deleted
    # entry forwarded to the issuer.
    ctx = apply(default_doc, "delete_intent", **delete)
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert d.find_fee(issuer, "fee_issuer_cardholder_2pct") is None
    assert ("fee", "prepaid_card_pipeline/fee_issuer_cardholder_2pct") in removed(ctx)
    # The posting and the transfer that fee triggered fall with it.
    assert ("posting_rule", "prepaid_card_pipeline/posting_rules[5] <- fee_issuer_cardholder_2pct") in removed(ctx)
    # The processor's own fee keeps its trigger: the scheme still forwards that
    # intent to the processor, so the loader still knows the id.
    processor = d.require_profile(ctx.doc, "processor_services_pipeline")
    assert d.require_fee(processor, "fee_processor_services")["trigger_ids"] == [
        "Purchase-Clearing-Processor", "Refund-Clearing-Processor"]

    # With a second trigger the fee stands and only loses the entry.
    doc = copy.deepcopy(default_doc)
    fee = d.require_fee(d.require_profile(doc, "prepaid_card_pipeline"), "fee_issuer_cardholder_2pct")
    fee["trigger_ids"].append("Refund-Clearing-Issuer")
    ctx = apply(doc, "delete_intent", **delete)
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert d.require_fee(issuer, "fee_issuer_cardholder_2pct")["trigger_ids"] == ["Refund-Clearing-Issuer"]
    assert ("fee_trigger", "prepaid_card_pipeline/fee_issuer_cardholder_2pct <- Purchase-Clearing-Issuer") in removed(ctx)
    assert not any(kind == "fee" for kind, _id in removed(ctx))


# ============================================================== delete: vendor


def test_delete_vendor_counts_the_references_of_its_products(any_doc):
    name, doc = any_doc
    bank_vendor, bank_product = BANKS[name]
    error = refused(doc, "delete_vendor", vendor_id="vendor_alpha")
    assert error.reason == "references_remain"
    paths = reference_paths(error)
    assert "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]" in paths
    assert (f"world.vendor_agents[{bank_vendor}].products[{bank_product}]"
            ".deposit_opening_balances[prod_prepaid_alpha/settlement]") in paths

    ctx = apply(doc, "delete_vendor", vendor_id="vendor_alpha", on_reference="remove_dependents")
    listed = removed(ctx)
    assert {("vendor", "vendor_alpha"), ("product", "vendor_alpha/prod_prepaid_alpha"),
            ("product_link", "pop_main -> vendor_alpha/prod_prepaid_alpha"),
            ("deposit_opening", "prod_prepaid_alpha/settlement"),
            ("deposit_opening", "prod_prepaid_alpha/fees")} <= listed
    assert "vendor_alpha" not in d.dump_yaml(ctx.doc)
    if name == "default":
        assert_valid(ctx)  # the other issuer still serves the Pop


def test_delete_vendor_of_a_custodian_unbinds_the_pop_and_the_correspondents(default_doc):
    ctx = apply(default_doc, "delete_vendor", vendor_id="vendor_proto_bank", on_reference="remove_dependents")
    own = d.require_pop(ctx.doc, "pop_main")["own_funds"]
    # As unbind_pop_custodian leaves it: no custodian, everything cash.
    assert "custodian_product" not in own and own["cash_share"] == 1.0
    for product_id in ("prod_prepaid_alpha", "prod_prepaid_beta"):
        _v, issuer = d.require_product(ctx.doc, product_id)
        assert "correspondent_product" not in d.entity_roles(issuer)
    listed = removed(ctx)
    assert ("pop_custodian", "pop_main -> vendor_proto_bank/prod_proto_bank_deposits") in listed
    assert ("role_binding", "vendor_alpha/prod_prepaid_alpha.correspondent_product") in listed
    # Every opening claim row that went with the custodian is named.
    assert ("deposit_opening", "pop_main/own_funds") in listed
    assert ("deposit_opening", "prod_prepaid_beta/fees") in listed
    assert "vendor_proto_bank" not in d.dump_yaml(ctx.doc)
    # cash_share is an amount field the delete wrote: the Pop cash is named.
    assert [(f["amount"], f["holder"], f["opening_amount"], f["operation"]) for f in ctx.money_facts] == [
        ("Pop cash", "Pop 'pop_main'", 2000000.0, "delete_vendor")]
    fact = ctx.money_facts[0]
    assert fact["profile_and_field"] and fact["payment_source"] and fact["runtime_resolution"]


def test_delete_vendor_removes_a_role_that_names_it_by_agent_id(default_doc):
    doc = copy.deepcopy(default_doc)
    _v, acquirer = d.require_product(doc, "prod_acquiring")
    d.entity_roles(acquirer)["scheme_party"] = {"agent_id": "vendor_scheme"}
    error = refused(doc, "delete_vendor", vendor_id="vendor_scheme")
    agent_path = ("world.vendor_agents[vendor_acquirer_row].products[prod_acquiring]"
                  ".pipeline_role_bindings.entity_roles.scheme_party.agent_id")
    assert agent_path in reference_paths(error)
    ctx = apply(doc, "delete_vendor", vendor_id="vendor_scheme", on_reference="remove_dependents")
    _v, acquirer = d.require_product(ctx.doc, "prod_acquiring")
    assert "scheme_party" not in d.entity_roles(acquirer)
    assert ("role_binding", "vendor_acquirer_row/prod_acquiring.scheme_party") in removed(ctx)
    # Rebind: the role is pointed at another vendor, product references at a product.
    ctx = apply(doc, "delete_vendor", vendor_id="vendor_scheme", on_reference="rebind",
                rebind_map={"*": {"vendor_id": "vendor_processor", "product_id": "prod_processor_services"}})
    _v, acquirer = d.require_product(ctx.doc, "prod_acquiring")
    assert d.entity_roles(acquirer)["scheme_party"] == {"agent_id": "vendor_processor"}


def test_delete_vendor_unknown_is_not_found(default_doc):
    assert refused(default_doc, "delete_vendor", vendor_id="vendor_nowhere").reason == "not_found"
    # MAL is not a vendor.
    assert refused(default_doc, "delete_vendor", vendor_id=d.mal_id(default_doc)).reason == "not_found"


# ================================================================= delete: pop


def _with_second_pop(doc: dict[str, Any]) -> dict[str, Any]:
    """A copy of the default world with a second Pop that is banked like the
    first and opens with no claim (`cash_share` 1), so the world stays
    loadable once the first Pop and its row are gone."""
    doc = copy.deepcopy(doc)
    second = copy.deepcopy(d.require_pop(doc, "pop_main"))
    second.update({"pop_id": "pop_second", "pop_label": "Second"})
    second["own_funds"]["cash_share"] = 1.0
    d.pops(doc).append(second)
    return doc


POP_ROW_PATH = ("world.vendor_agents[vendor_proto_bank].products[prod_proto_bank_deposits]"
                ".deposit_opening_balances[pop_main/own_funds]")


def test_delete_pop_on_a_banked_pop_does_not_offer_rebind(default_doc):
    """Spec 97 acceptance criterion 30 and §Delete `delete_pop` (ADR-0012
    decision 29)."""
    error = refused(default_doc, "delete_pop", pop_id="pop_main")
    assert error.reason == "references_remain"
    assert reference_paths(error) == {POP_ROW_PATH}
    assert error.details["references"][0]["kind"] == "deposit_opening_holder"
    # Not offered and not listed as a path that cannot be used: it is no path here.
    assert error.details["choices"] == ["cancel", "remove_dependents", "cascade"]
    assert error.details["unavailable"] == {} and error.details["also_deletes"] == []
    assert "rebind" not in error.message
    assert_paths(error, offered=["remove_dependents", "cascade"])

    # The catalog entry does not offer it either.
    entry = next(e for e in registry.catalog() if e["name"] == "delete_pop")
    properties = entry["arguments"]["properties"]
    assert properties["on_reference"]["enum"] == ["refuse", "remove_dependents", "cascade"]
    assert properties["on_reference"]["default"] == "refuse"
    assert "rebind is not offered" in properties["on_reference"]["description"]
    assert set(properties) == {"pop_id", "on_reference"}
    assert not any("rebind_map" in companion for companion in entry["required_companions"])


def test_delete_pop_asked_to_rebind_is_refused_with_a_named_reason(default_doc):
    """Criterion 30: a call that asks for `rebind` is refused with
    `rebind_not_offered`, whatever else it carries."""
    doc = _with_second_pop(default_doc)
    calls = (
        {"on_reference": "rebind"},
        {"on_reference": "rebind", "rebind_map": {"*": "pop_second"}},
        {"on_reference": "rebind", "rebind_map": {POP_ROW_PATH: {"pop_id": "pop_second"}}},
    )
    for extra in calls:
        error = refused(doc, "delete_pop", pop_id="pop_main", **extra)
        assert error.reason == "rebind_not_offered", extra
        assert error.operation == "delete_pop" and error.index == 0
        assert "remove_dependents removes the Pop's opening row" in error.message
        assert error.details["choices"] == ["cancel", "remove_dependents", "cascade"]
    # Also for a Pop no row names, and for one that is not there: the path does not exist.
    assert refused(doc, "delete_pop", pop_id="pop_second", on_reference="rebind").reason == "rebind_not_offered"
    assert refused(doc, "delete_pop", pop_id="pop_nowhere", on_reference="rebind").reason == "rebind_not_offered"
    # A rebind map without the path is an argument the operation does not take.
    assert refused(doc, "delete_pop", pop_id="pop_main",
                   rebind_map={"*": "pop_second"}).reason == "unknown_argument"
    # Inside a larger batch the refusal names the operation.
    with pytest.raises(OperationError) as info:
        registry.run_batch(doc, [
            {"op": "update_pop", "args": {"pop_id": "pop_second", "pop_label": "Other"}},
            {"op": "delete_pop", "args": {"pop_id": "pop_main", "on_reference": "rebind"}}])
    assert info.value.reason == "rebind_not_offered" and info.value.index == 1


def test_delete_pop_with_remove_dependents_removes_the_opening_row(default_doc):
    """Criterion 30, the path that settles it."""
    doc = _with_second_pop(default_doc)
    assert_valid(doc)
    for mode in ("remove_dependents", "cascade"):
        ctx = apply(doc, "delete_pop", pop_id="pop_main", on_reference=mode)
        assert removed(ctx) == {("pop", "pop_main"), ("deposit_opening", "pop_main/own_funds")}
        row = next(r for r in ctx.removed if r["kind"] == "deposit_opening")
        assert row["path"] == POP_ROW_PATH and row["operation"] == "delete_pop"
        assert d.find_pop(ctx.doc, "pop_main") is None
        _v, bank = d.require_product(ctx.doc, "prod_proto_bank_deposits")
        assert "pop_main" not in [r["holder_id"] for r in bank["deposit_opening_balances"]]
        assert ctx.rebound == []
        assert_valid(ctx)


def test_delete_pop_without_an_opening_row_is_a_plain_delete(fixture_doc):
    ctx = apply(fixture_doc, "delete_pop", pop_id="pop_qr")
    assert removed(ctx) == {("pop", "pop_qr")}
    assert [p["pop_id"] for p in d.pops(ctx.doc)] == ["pop_main"]
    assert_valid(ctx)
    assert refused(fixture_doc, "delete_pop", pop_id="pop_nowhere").reason == "not_found"


# ============================================================ delete: pipeline


def test_delete_profile_refused_then_remove_dependents(any_doc):
    _name, doc = any_doc
    error = refused(doc, "delete_profile", pipeline_profile_id="scheme_access_pipeline")
    assert error.reason == "references_remain"
    binding = "world.vendor_agents[vendor_scheme].products[prod_scheme_access].pipeline_profile_id"
    assert binding in reference_paths(error)
    # The intents the scheme forwards are declared by the processor profile
    # too, so no trigger there is left unknown: the binding is the one reference.
    assert reference_paths(error) == {binding}

    ctx = apply(doc, "delete_profile", pipeline_profile_id="scheme_access_pipeline",
                on_reference="remove_dependents")
    assert d.find_profile(ctx.doc, "scheme_access_pipeline") is None
    _v, product = d.require_product(ctx.doc, "prod_scheme_access")
    assert "pipeline_profile_id" not in product  # unbound; the product stands
    assert removed(ctx) == {
        ("profile", "scheme_access_pipeline"),
        ("profile_binding", "vendor_scheme/prod_scheme_access -> scheme_access_pipeline")}


def test_delete_profile_counts_triggers_on_what_only_it_declares_or_forwards(default_doc):
    # The processor forwards the clearing to the issuer; the issuer profile
    # declares no such intent, so its rules on it would be left unknown.
    error = refused(default_doc, "delete_profile", pipeline_profile_id="processor_services_pipeline")
    kinds = sorted(r["kind"] for r in error.details["references"])
    assert kinds == ["asset_transfer_trigger", "asset_transfer_trigger", "fee_trigger",
                     "posting_rule_trigger", "posting_rule_trigger", "profile_binding"]
    assert all(r["owner"]["id"].startswith("prepaid_card_pipeline") for r in error.details["references"]
               if r["kind"] != "profile_binding")
    # And a settlement demand of the profile that a demand of another profile is triggered by.
    error = refused(default_doc, "delete_profile", pipeline_profile_id="funding_rail_pipeline")
    assert any(r["kind"] == "demand_trigger" and r["current"] == "sd_load_pop_to_rail"
               for r in error.details["references"])
    ctx = apply(default_doc, "delete_profile", pipeline_profile_id="processor_services_pipeline",
                on_reference="rebind", rebind_map={"*": {
                    "pipeline_profile_id": "acquiring_pipeline", "intent_id": "Purchase-Presentment"}})
    _v, product = d.require_product(ctx.doc, "prod_processor_services")
    assert product["pipeline_profile_id"] == "acquiring_pipeline"
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert d.require_fee(issuer, "fee_issuer_cardholder_2pct")["trigger_ids"] == ["Purchase-Presentment"]


def test_delete_profile_remove_dependents_also_drops_what_only_the_profile_resolves(default_doc):
    ctx = apply(default_doc, "delete_profile", pipeline_profile_id="prepaid_card_pipeline",
                on_reference="remove_dependents")
    _v, issuer = d.require_product(ctx.doc, "prod_prepaid_alpha")
    assert "balance_container_ref" not in issuer
    assert "value_container_balances" not in d.bindings(issuer)
    listed = removed(ctx)
    assert ("container_opening", "vendor_alpha/prod_prepaid_alpha.customer_funds_cash_container") in listed
    assert ("balance_container", "vendor_alpha/prod_prepaid_alpha.customer_funds_container") in listed


def test_delete_profile_with_rebind(default_doc):
    doc = copy.deepcopy(default_doc)
    clone = copy.deepcopy(d.require_profile(doc, "acquiring_pipeline"))
    clone["pipeline_profile_id"] = "acquiring_pipeline_two"
    d.profiles(doc).append(clone)
    ctx = apply(doc, "delete_profile", pipeline_profile_id="acquiring_pipeline", on_reference="rebind",
                rebind_map={"*": {"pipeline_profile_id": "acquiring_pipeline_two"}})
    _v, product = d.require_product(ctx.doc, "prod_acquiring")
    assert product["pipeline_profile_id"] == "acquiring_pipeline_two"
    assert_valid(ctx)
    assert refused(doc, "delete_profile", pipeline_profile_id="acquiring_pipeline", on_reference="rebind",
                   rebind_map={"*": {"pipeline_profile_id": "pipeline_nowhere"}}).reason == "rebind_target_invalid"
    assert refused(default_doc, "delete_profile", pipeline_profile_id="pipeline_nowhere").reason == "not_found"


def test_delete_intent_refused_then_remove_dependents(any_doc):
    _name, doc = any_doc
    key = {"pipeline_profile_id": "prepaid_card_pipeline", "intent_id": "Withdraw"}
    error = refused(doc, "delete_intent", **key)
    assert error.reason == "references_remain"
    kinds = sorted(r["kind"] for r in error.details["references"])
    assert kinds == ["demand_trigger", "fee_trigger", "posting_rule_trigger"]

    ctx = apply(doc, "delete_intent", **key, on_reference="remove_dependents")
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert "Withdraw" not in [i["intent_id"] for i in issuer["transaction_intents"]]
    assert "Withdraw" not in [r["trigger_id"] for r in issuer["posting_rules"]]
    # The demand and the rail's fee stand, with no trigger left.
    assert d.require_demand(issuer, "sd_withdraw_issuer_to_rail")["trigger_ids"] == []
    rail = d.require_profile(ctx.doc, "funding_rail_pipeline")
    assert d.require_fee(rail, "fee_funding_rail_withdraw")["trigger_ids"] == []
    listed = removed(ctx)
    assert ("intent", "prepaid_card_pipeline/Withdraw") in listed
    assert ("demand_trigger", "prepaid_card_pipeline/sd_withdraw_issuer_to_rail <- Withdraw") in listed
    assert ("fee_trigger", "funding_rail_pipeline/fee_funding_rail_withdraw <- Withdraw-Payout") in listed
    assert any(kind == "posting_rule" for kind, _id in listed)
    assert "E_FEE_TRIGGER_UNKNOWN" not in error_codes(ctx)

    # Rebind: the triggers move to an intent the loader still knows.
    ctx = apply(doc, "delete_intent", **key, on_reference="rebind",
                rebind_map={"*": {"intent_id": "Onboard"}})
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert d.require_demand(issuer, "sd_withdraw_issuer_to_rail")["trigger_ids"] == ["Onboard"]
    assert refused(doc, "delete_intent", **key, on_reference="rebind",
                   rebind_map={"*": {"intent_id": "Withdraw-Payout"}}).reason == "rebind_target_invalid"
    assert refused(doc, "delete_intent", pipeline_profile_id="prepaid_card_pipeline",
                   intent_id="Nowhere").reason == "not_found"


def test_delete_ledger_refused_then_remove_dependents(any_doc):
    _name, doc = any_doc
    key = {"pipeline_profile_id": "prepaid_card_pipeline", "ledger_ref": "withdrawn_funds"}
    error = refused(doc, "delete_ledger", **key)
    assert error.reason == "references_remain"
    assert [r["kind"] for r in error.details["references"]] == ["posting_rule_ledger"]
    assert error.details["references"][0]["path"].endswith(".destination_ledger_ref")

    ctx = apply(doc, "delete_ledger", **key, on_reference="remove_dependents")
    profile = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert "withdrawn_funds" not in d.dump_yaml(ctx.doc)
    assert len(profile["posting_rules"]) == len(
        d.require_profile(doc, "prepaid_card_pipeline")["posting_rules"]) - 1
    assert {kind for kind, _id in removed(ctx)} == {"ledger", "posting_rule"}
    assert_valid(ctx)

    ctx = apply(doc, "delete_ledger", **key, on_reference="rebind",
                rebind_map={"*": {"ledger_ref": "settlement_funds"}})
    assert "withdrawn_funds" not in d.dump_yaml(ctx.doc)
    assert refused(doc, "delete_ledger", **key, on_reference="rebind",
                   rebind_map={"*": {"ledger_ref": "ledger_nowhere"}}).reason == "rebind_target_invalid"
    assert refused(doc, "delete_ledger", pipeline_profile_id="prepaid_card_pipeline",
                   ledger_ref="ledger_nowhere").reason == "not_found"


def test_delete_ledger_removes_a_rule_that_names_it_twice_once(default_doc):
    key = {"pipeline_profile_id": "scheme_access_pipeline", "ledger_ref": "scheme_fee_receivable"}
    error = refused(default_doc, "delete_ledger", **key)
    assert len(error.details["references"]) == 4  # two rules, both ends each
    ctx = apply(default_doc, "delete_ledger", **key, on_reference="remove_dependents")
    assert d.require_profile(ctx.doc, "scheme_access_pipeline")["posting_rules"] == []
    assert sorted(kind for kind, _id in removed(ctx)) == ["ledger", "posting_rule", "posting_rule"]
    assert_valid(ctx)


def test_delete_container_refused_then_remove_dependents(any_doc):
    _name, doc = any_doc
    key = {"pipeline_profile_id": "prepaid_card_pipeline", "container_ref": "customer_funds_container"}
    error = refused(doc, "delete_container", **key)
    assert error.reason == "references_remain"
    kinds = {r["kind"] for r in error.details["references"]}
    assert kinds == {"asset_transfer_container", "balance_container"}
    assert "world.vendor_agents[vendor_alpha].products[prod_prepaid_alpha].balance_container_ref" in reference_paths(error)

    ctx = apply(doc, "delete_container", **key, on_reference="remove_dependents")
    assert "customer_funds_container" not in d.dump_yaml(ctx.doc)
    listed = removed(ctx)
    assert ("container", "prepaid_card_pipeline/customer_funds_container") in listed
    assert ("balance_container", "vendor_alpha/prod_prepaid_alpha.customer_funds_container") in listed
    assert any(kind == "asset_transfer" for kind, _id in listed)
    assert refused(doc, "delete_container", pipeline_profile_id="prepaid_card_pipeline",
                   container_ref="container_nowhere").reason == "not_found"


def test_delete_container_settles_opening_rows_and_payment_policies(default_doc):
    key = {"pipeline_profile_id": "custodian_deposit_pipeline", "container_ref": "custodian_cash_container"}
    error = refused(default_doc, "delete_container", **key)
    assert sorted(r["kind"] for r in error.details["references"]) == [
        "container_opening", "payment_policy_source", "payment_policy_source"]
    ctx = apply(default_doc, "delete_container", **key, on_reference="remove_dependents")
    _v, bank = d.require_product(ctx.doc, "prod_proto_bank_deposits")
    assert d.container_openings(bank) == []
    assert d.require_profile(ctx.doc, "custodian_deposit_pipeline")["settlement_payment_policies"] == []
    assert ("container_opening", "vendor_proto_bank/prod_proto_bank_deposits.custodian_cash_container") in removed(ctx)
    # Rebind inside the profile; a container of another profile is not a target.
    doc = copy.deepcopy(default_doc)
    d.require_profile(doc, "custodian_deposit_pipeline")["value_container_construction"].append(
        {"container_ref": "second_cash_container", "path_pattern": "[Container][{product_role}][Cash-2]"})
    ctx = apply(doc, "delete_container", **key, on_reference="rebind",
                rebind_map={"*": {"container_ref": "second_cash_container"}})
    _v, bank = d.require_product(ctx.doc, "prod_proto_bank_deposits")
    assert [r["container_ref"] for r in d.container_openings(bank)] == ["second_cash_container"]
    assert [(f["amount"], f["opening_amount"], f["payment_source"]) for f in ctx.money_facts] == [
        ("Container opening balance", 21630000.0, "container 'second_cash_container' of that product")]
    assert_valid(ctx)
    assert refused(default_doc, "delete_container", **key, on_reference="rebind",
                   rebind_map={"*": {"container_ref": "rail_settlement_container"}}).reason == "rebind_target_invalid"


def test_delete_fee_refused_then_remove_dependents(any_doc):
    _name, doc = any_doc
    key = {"pipeline_profile_id": "scheme_access_pipeline", "fee_id": "fee_scheme_access"}
    error = refused(doc, "delete_fee", **key)
    assert error.reason == "references_remain"
    assert reference_paths(error) == {
        "pipeline.pipeline_profiles[scheme_access_pipeline].posting_rules[0].trigger_id"}

    ctx = apply(doc, "delete_fee", **key, on_reference="remove_dependents")
    profile = d.require_profile(ctx.doc, "scheme_access_pipeline")
    assert d.find_fee(profile, "fee_scheme_access") is None
    assert "fee_scheme_access" not in [r["trigger_id"] for r in profile["posting_rules"]]
    assert removed(ctx) == {
        ("fee", "scheme_access_pipeline/fee_scheme_access"),
        ("posting_rule", "scheme_access_pipeline/posting_rules[0] <- fee_scheme_access")}
    assert_valid(ctx)
    assert refused(doc, "delete_fee", pipeline_profile_id="scheme_access_pipeline",
                   fee_id="fee_nowhere").reason == "not_found"


def test_delete_fee_with_rebind_stays_in_the_profile(default_doc):
    key = {"pipeline_profile_id": "scheme_access_pipeline", "fee_id": "fee_scheme_access"}
    ctx = apply(default_doc, "delete_fee", **key, on_reference="rebind",
                rebind_map={"*": {"fee_id": "fee_scheme_access_refund"}})
    profile = d.require_profile(ctx.doc, "scheme_access_pipeline")
    assert [r["trigger_id"] for r in profile["posting_rules"]] == ["fee_scheme_access_refund"] * 2
    assert_valid(ctx)
    # A fee of another profile is not a target.
    assert refused(default_doc, "delete_fee", **key, on_reference="rebind",
                   rebind_map={"*": {"fee_id": "fee_processor_services"}}).reason == "rebind_target_invalid"


def test_delete_settlement_demand_refused_then_remove_dependents(any_doc):
    _name, doc = any_doc
    key = {"pipeline_profile_id": "funding_rail_pipeline", "settlement_demand_id": "sd_load_pop_to_rail"}
    error = refused(doc, "delete_settlement_demand", **key)
    assert error.reason == "references_remain"
    # A later demand of another profile.
    assert reference_paths(error) == {(
        "pipeline.pipeline_profiles[prepaid_card_pipeline].settlement_demand_sequences"
        "[issuer_funding_settlement_sequence].settlement_demands[sd_load_rail_to_issuer]"
        ".trigger_ids[sd_load_pop_to_rail]")}

    ctx = apply(doc, "delete_settlement_demand", **key, on_reference="remove_dependents")
    rail = d.require_profile(ctx.doc, "funding_rail_pipeline")
    assert d.find_demand(rail, "sd_load_pop_to_rail") is None
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert d.require_demand(issuer, "sd_load_rail_to_issuer")["trigger_ids"] == []
    assert removed(ctx) == {
        ("demand", "funding_rail_pipeline/sd_load_pop_to_rail"),
        ("demand_trigger", "prepaid_card_pipeline/sd_load_rail_to_issuer <- sd_load_pop_to_rail")}
    # The contract needs that demand: the loader says so.
    assert error_codes(ctx) == ["E_POP_SETTLEMENT_INVALID"]

    ctx = apply(doc, "delete_settlement_demand", **key, on_reference="rebind",
                rebind_map={"*": {"settlement_demand_id": "sd_withdraw_rail_to_pop"}})
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert d.require_demand(issuer, "sd_load_rail_to_issuer")["trigger_ids"] == ["sd_withdraw_rail_to_pop"]
    assert refused(doc, "delete_settlement_demand", **key, on_reference="rebind",
                   rebind_map={"*": {"settlement_demand_id": "sd_nowhere"}}).reason == "rebind_target_invalid"
    assert refused(doc, "delete_settlement_demand", pipeline_profile_id="funding_rail_pipeline",
                   settlement_demand_id="sd_nowhere").reason == "not_found"


def test_delete_settlement_demand_keeps_valid_when_nothing_needs_it(any_doc):
    _name, doc = any_doc
    ctx = apply(doc, "delete_settlement_demand", pipeline_profile_id="scheme_access_pipeline",
                settlement_demand_id="sd_scheme_refund_clearing")
    assert removed(ctx) == {("demand", "scheme_access_pipeline/sd_scheme_refund_clearing")}
    assert_valid(ctx)


def test_delete_fee_sequence_refused_then_remove_dependents(any_doc):
    _name, doc = any_doc
    key = {"pipeline_profile_id": "scheme_access_pipeline", "sequence_id": "scheme_fee_sequence"}
    error = refused(doc, "delete_fee_sequence", **key)
    assert error.reason == "references_remain"
    assert all(r["kind"] == "posting_rule_trigger" for r in error.details["references"])

    ctx = apply(doc, "delete_fee_sequence", **key, on_reference="remove_dependents")
    profile = d.require_profile(ctx.doc, "scheme_access_pipeline")
    assert profile["fee_sequences"] == [] and profile["posting_rules"] == []
    listed = removed(ctx)
    assert ("fee_sequence", "scheme_access_pipeline/scheme_fee_sequence") in listed
    assert ("fee", "scheme_access_pipeline/fee_scheme_access") in listed  # the fees go with it
    assert_valid(ctx)
    assert refused(doc, "delete_fee_sequence", pipeline_profile_id="scheme_access_pipeline",
                   sequence_id="sequence_nowhere").reason == "not_found"


def test_delete_settlement_demand_sequence_refused_then_remove_dependents(any_doc):
    _name, doc = any_doc
    key = {"pipeline_profile_id": "prepaid_card_pipeline",
           "sequence_id": "issuer_funding_settlement_sequence"}
    error = refused(doc, "delete_settlement_demand_sequence", **key)
    assert error.reason == "references_remain"
    owners = {r["owner"]["id"] for r in error.details["references"]}
    assert owners == {"prepaid_card_pipeline", "funding_rail_pipeline/sd_withdraw_rail_to_pop"}

    ctx = apply(doc, "delete_settlement_demand_sequence", **key, on_reference="remove_dependents")
    issuer = d.require_profile(ctx.doc, "prepaid_card_pipeline")
    assert issuer["settlement_demand_sequences"] == []
    rail = d.require_profile(ctx.doc, "funding_rail_pipeline")
    assert d.require_demand(rail, "sd_withdraw_rail_to_pop")["trigger_ids"] == []
    listed = removed(ctx)
    assert ("demand_sequence", "prepaid_card_pipeline/issuer_funding_settlement_sequence") in listed
    assert ("demand", "prepaid_card_pipeline/sd_load_rail_to_issuer") in listed
    assert ("demand", "prepaid_card_pipeline/sd_withdraw_issuer_to_rail") in listed
    assert "sd_load_rail_to_issuer" not in d.dump_yaml(ctx.doc)

    # A sequence nothing outside it names is a plain delete.
    ctx = apply(doc, "delete_settlement_demand_sequence", pipeline_profile_id="scheme_access_pipeline",
                sequence_id="scheme_settlement_demand_sequence")
    assert d.require_profile(ctx.doc, "scheme_access_pipeline")["settlement_demand_sequences"] == []
    assert_valid(ctx)
    assert refused(doc, "delete_settlement_demand_sequence", pipeline_profile_id="scheme_access_pipeline",
                   sequence_id="sequence_nowhere").reason == "not_found"


def test_a_delete_with_no_reference_is_the_same_for_every_on_reference(default_doc):
    """A leaf delete accepts `on_reference` and behaves the same for each value."""
    results = []
    for mode in (None, "refuse", "rebind", "remove_dependents", "cascade"):
        args = {"pipeline_profile_id": "funding_rail_pipeline", "intent_id": "Load-Funding"}
        if mode is not None:
            args["on_reference"] = mode
        ctx = apply(default_doc, "delete_intent", **args)
        assert removed(ctx) == {("intent", "funding_rail_pipeline/Load-Funding")}
        results.append(ctx.doc)
    assert all(doc == results[0] for doc in results)
    assert results[0] != default_doc
    assert_valid(results[0])


# ================================================ delete: calendars and regions


def test_delete_calendar_follows_the_guided_delete(default_doc):
    doc = with_calendars(default_doc)
    assert_valid(doc)
    error = refused(doc, "delete_calendar", calendar_id="cal_a")
    assert error.reason == "references_remain"
    assert error.details["references"] == [{
        "path": "regions[reg_a].calendar_id", "kind": "region_calendar",
        "description": "region 'reg_a' uses calendar 'cal_a'",
        "owner": {"kind": "region", "id": "reg_a"}, "target_kind": "calendar",
        "target": {"calendar_id": "cal_a"}, "current": "cal_a"}]

    # A region cannot stand without a calendar: there is no dependent row to remove.
    error = refused(doc, "delete_calendar", calendar_id="cal_a", on_reference="remove_dependents")
    assert error.reason == "references_remain"
    assert error.details["choices"] == ["cancel", "rebind", "cascade"]
    assert list(error.details["unavailable"]) == ["remove_dependents"]
    assert "no dependent row to remove: regions[reg_a].calendar_id" in error.details["unavailable"][
        "remove_dependents"]
    assert error.details["also_deletes"] == [{"kind": "region", "region_id": "reg_a"}]
    assert "blocked" not in error.details
    # The default refusal says the same before the author chooses.
    first = refused(doc, "delete_calendar", calendar_id="cal_a")
    assert first.details["choices"] == error.details["choices"]
    assert first.details["unavailable"] == error.details["unavailable"]
    assert "remove_dependents cannot be used" in first.message
    assert "cascade also deletes region 'reg_a'" in first.message
    # With no other calendar in the document, a rebind has no target either.
    alone = copy.deepcopy(doc)
    alone["regions"] = [r for r in alone["regions"] if r["calendar_id"] == "cal_a"]
    alone["calendars"] = [c for c in alone["calendars"] if c["calendar_id"] == "cal_a"]
    only = refused(alone, "delete_calendar", calendar_id="cal_a")
    assert only.details["choices"] == ["cancel", "cascade"]
    assert set(only.details["unavailable"]) == {"rebind", "remove_dependents"}
    assert "holds none for regions[reg_a].calendar_id" in only.details["unavailable"]["rebind"]

    ctx = apply(doc, "delete_calendar", calendar_id="cal_a", on_reference="rebind",
                rebind_map={"regions[reg_a].calendar_id": {"calendar_id": "cal_b"}})
    assert [r["calendar_id"] for r in ctx.doc["regions"]] == ["cal_b", "cal_b"]
    assert [c["calendar_id"] for c in ctx.doc["calendars"]] == ["cal_b"]
    assert_valid(ctx)
    assert refused(doc, "delete_calendar", calendar_id="cal_a", on_reference="rebind",
                   rebind_map={"*": {"calendar_id": "cal_nowhere"}}).reason == "rebind_target_invalid"
    assert refused(doc, "delete_calendar", calendar_id="cal_a", on_reference="rebind",
                   rebind_map={"*": {"calendar_id": "cal_a"}}).reason == "rebind_target_invalid"

    # Cascade deletes the region, and the region_id of the vendor and the Pop in it.
    ctx = apply(doc, "delete_calendar", calendar_id="cal_a", on_reference="cascade")
    assert removed(ctx) == {
        ("calendar", "cal_a"), ("region", "reg_a"),
        ("vendor_region", "vendor_alpha -> reg_a"), ("pop_region", "pop_main -> reg_a")}
    assert [r["region_id"] for r in ctx.doc["regions"]] == ["reg_b"]
    assert "region_id" not in d.vendors(ctx.doc)[0] and "region_id" not in d.pops(ctx.doc)[0]
    assert_valid(ctx)

    # An unused calendar is a plain delete.
    ctx = apply(apply(doc, "delete_region", region_id="reg_b").doc, "delete_calendar", calendar_id="cal_b")
    assert removed(ctx) == {("calendar", "cal_b")}
    assert_valid(ctx)


def test_delete_region_follows_the_guided_delete(default_doc):
    doc = with_calendars(default_doc)
    error = refused(doc, "delete_region", region_id="reg_a")
    assert error.reason == "references_remain"
    assert reference_paths(error) == {
        "world.vendor_agents[vendor_alpha].region_id", "world.pops[pop_main].region_id"}
    assert error.details["choices"] == ["cancel", "rebind", "remove_dependents", "cascade"]
    assert error.details["unavailable"] == {}
    # With no other region, a rebind has no target: the refusal says so.
    alone = copy.deepcopy(doc)
    alone["regions"] = [r for r in alone["regions"] if r["region_id"] == "reg_a"]
    only = refused(alone, "delete_region", region_id="reg_a")
    assert only.details["choices"] == ["cancel", "remove_dependents", "cascade"]
    assert list(only.details["unavailable"]) == ["rebind"]
    for path in reference_paths(only):
        assert path in only.details["unavailable"]["rebind"]

    ctx = apply(doc, "delete_region", region_id="reg_a", on_reference="remove_dependents")
    assert removed(ctx) == {
        ("region", "reg_a"), ("vendor_region", "vendor_alpha -> reg_a"), ("pop_region", "pop_main -> reg_a")}
    assert "region_id" not in d.vendors(ctx.doc)[0]
    assert_valid(ctx)

    ctx = apply(doc, "delete_region", region_id="reg_a", on_reference="rebind",
                rebind_map={"*": {"region_id": "reg_b"}})
    assert d.vendors(ctx.doc)[0]["region_id"] == "reg_b" and d.pops(ctx.doc)[0]["region_id"] == "reg_b"
    assert rebound_paths(ctx) == {
        "world.vendor_agents[vendor_alpha].region_id", "world.pops[pop_main].region_id"}
    assert_valid(ctx)
    assert refused(doc, "delete_region", region_id="reg_a", on_reference="rebind",
                   rebind_map={"*": {"region_id": "reg_nowhere"}}).reason == "rebind_target_invalid"

    # The last region and the last calendar leave no empty section behind.
    ctx = registry.run_batch(doc, [
        {"op": "delete_region", "args": {"region_id": "reg_a", "on_reference": "remove_dependents"}},
        {"op": "delete_region", "args": {"region_id": "reg_b"}},
        {"op": "delete_calendar", "args": {"calendar_id": "cal_a"}},
        {"op": "delete_calendar", "args": {"calendar_id": "cal_b"}},
    ])
    assert "regions" not in ctx.doc and "calendars" not in ctx.doc
    assert ctx.doc == {k: v for k, v in _strip_regions(doc).items()}
    assert_valid(ctx)


def _strip_regions(doc: dict[str, Any]) -> dict[str, Any]:
    doc = copy.deepcopy(doc)
    doc.pop("calendars"), doc.pop("regions")
    d.vendors(doc)[0].pop("region_id"), d.pops(doc)[0].pop("region_id")
    return doc


# =================================================================== catalog


MY_MODULES = ("rename_ops", "delete_ops")

#: Spec 97 acceptance criterion 2: one run of every operation of these two
#: families on the default config. `True`: it applies. A string: it is refused
#: with that reason.
DEFAULT_RUNS: dict[str, tuple[dict[str, Any], Any]] = {
    "rename_vendor": ({"vendor_id": "vendor_alpha", "new_vendor_id": "vendor_one"}, True),
    "rename_product": ({"product_id": "prod_prepaid_alpha", "new_product_id": "prod_one"}, True),
    "rename_pop": ({"pop_id": "pop_main", "new_pop_id": "pop_one"}, True),
    "rename_profile": ({"pipeline_profile_id": "prepaid_card_pipeline",
                        "new_pipeline_profile_id": "issuer_pipeline"}, True),
    "rename_fee": ({"pipeline_profile_id": "scheme_access_pipeline", "fee_id": "fee_scheme_access",
                    "new_fee_id": "fee_scheme"}, True),
    "rename_demand": ({"pipeline_profile_id": "scheme_access_pipeline",
                       "settlement_demand_id": "sd_scheme_purchase_clearing",
                       "new_settlement_demand_id": "sd_scheme_purchases"}, True),
    "rename_ledger": ({"pipeline_profile_id": "scheme_access_pipeline",
                       "ledger_ref": "scheme_fee_receivable", "new_ledger_ref": "scheme_receivable"}, True),
    "rename_container": ({"pipeline_profile_id": "scheme_access_pipeline",
                          "container_ref": "scheme_settlement_container",
                          "new_container_ref": "scheme_vault"}, True),
    # The default world authors no calendar and no region.
    "delete_calendar": ({"calendar_id": "cal_a"}, "not_found"),
    "delete_region": ({"region_id": "reg_a"}, "not_found"),
    "delete_vendor": ({"vendor_id": "vendor_beta"}, "references_remain"),
    "delete_product": ({"product_id": "prod_prepaid_beta"}, "references_remain"),
    "delete_pop": ({"pop_id": "pop_main"}, "references_remain"),
    "delete_profile": ({"pipeline_profile_id": "acquiring_pipeline"}, "references_remain"),
    "delete_intent": ({"pipeline_profile_id": "prepaid_card_pipeline", "intent_id": "Onboard"},
                      "references_remain"),
    "delete_ledger": ({"pipeline_profile_id": "prepaid_card_pipeline", "ledger_ref": "customer_funds"},
                      "references_remain"),
    "delete_container": ({"pipeline_profile_id": "funding_rail_pipeline",
                          "container_ref": "rail_settlement_container"}, "references_remain"),
    "delete_fee": ({"pipeline_profile_id": "funding_rail_pipeline", "fee_id": "fee_funding_rail_load"},
                   "references_remain"),
    "delete_settlement_demand": ({"pipeline_profile_id": "scheme_access_pipeline",
                                  "settlement_demand_id": "sd_scheme_refund_clearing"}, True),
    "delete_fee_sequence": ({"pipeline_profile_id": "processor_services_pipeline",
                             "sequence_id": "processor_fee_sequence"}, "references_remain"),
    "delete_settlement_demand_sequence": ({"pipeline_profile_id": "scheme_access_pipeline",
                                           "sequence_id": "scheme_settlement_demand_sequence"}, True),
}


def _my_specs() -> list[registry.OperationSpec]:
    return [s for s in registry.all_specs() if s.handler.__module__.rsplit(".", 1)[-1] in MY_MODULES]


def test_every_operation_of_the_two_families_has_a_run_on_the_default_config():
    assert {s.name for s in _my_specs()} == set(DEFAULT_RUNS)


@pytest.mark.parametrize("name", sorted(DEFAULT_RUNS))
def test_operation_runs_on_the_default_config(default_doc, name):
    """Spec 97 acceptance criterion 2 for the rename and delete operations."""
    args, expected = DEFAULT_RUNS[name]
    if expected is True:
        ctx = apply(default_doc, name, **args)
        assert ctx.doc != default_doc
        assert_valid(ctx)
    else:
        error = refused(default_doc, name, **args)
        assert error.reason == expected
        assert error.message and error.operation == name
        if expected == "references_remain":
            # Every such refusal names the paths that can be used and why the others cannot.
            assert_paths(error, offered=PATHS[1:] if name == "delete_pop" else PATHS)


@pytest.mark.parametrize("name", sorted(n for n in DEFAULT_RUNS if n.startswith("delete_")))
def test_every_delete_that_is_refused_can_be_settled_on_the_default_config(default_doc, name):
    """Every delete of the default world that is refused for its references
    is applied by `remove_dependents` or by `cascade`, and lists what it
    removes, the entity itself first."""
    args, expected = DEFAULT_RUNS[name]
    if expected != "references_remain":
        return  # nothing to settle
    details = refused(default_doc, name, **args).details
    choices = details["choices"]
    assert "cascade" in choices
    # A vendor's last product goes on cascade only.
    assert ("remove_dependents" in choices) == (name != "delete_product")
    for mode in choices:
        if mode in ("cancel", "rebind"):
            continue
        ctx = apply(default_doc, name, **args, on_reference=mode)
        assert len(ctx.removed) >= 2
        assert ctx.removed[0]["operation"] == name
        assert ctx.removed[0]["why"] == f"deleted by {name}"
        # What the refusal said a cascade also deletes is what it deletes,
        # and no other path deletes any of it.
        also = {(e["kind"], "/".join(str(e[f]) for f in refs.ID_FIELDS[e["kind"]]))
                for e in details["also_deletes"]}
        assert (also <= removed(ctx)) == (mode == "cascade" or not also)
        if mode != "cascade":
            assert not (also & removed(ctx))
    # A path the refusal says cannot be used is refused when asked for.
    for mode in details["unavailable"]:
        extra = {"rebind_map": {"*": target_nowhere(name)}} if mode == "rebind" else {}
        assert refused(default_doc, name, **args, on_reference=mode, **extra).reason in (
            "references_remain", "rebind_target_invalid", "would_leave_vendor_without_product")


def test_catalog_declares_the_operations(default_doc):
    by_name = {entry["name"]: entry for entry in registry.catalog()}
    for spec in _my_specs():
        entry = by_name[spec.name]
        assert entry["summary"]
        assert entry["group"] == ("rename" if spec.name.startswith("rename_") else spec.group)
        properties = entry["arguments"]["properties"]
        assert all(p.get("description") for p in properties.values()), spec.name
        assert entry["validation_codes"], spec.name
        if spec.name.startswith("delete_"):
            # `delete_pop` offers no rebind (spec 97 §Delete).
            rebinds = spec.name != "delete_pop"
            assert properties["on_reference"]["enum"] == [
                "refuse", *(["rebind"] if rebinds else []), "remove_dependents", "cascade"]
            assert properties["on_reference"]["default"] == "refuse"
            assert ("rebind_map" in properties) == rebinds
            assert "on_reference" not in entry["arguments"]["required"]
    groups = {s.name: s.group for s in _my_specs()}
    assert groups["delete_calendar"] == groups["delete_region"] == "calendars_regions"
    assert groups["delete_vendor"] == groups["delete_product"] == "vendors_products"
    assert groups["delete_pop"] == "pops"
    assert {groups[n] for n in groups if n.startswith("delete_") and n not in (
        "delete_calendar", "delete_region", "delete_vendor", "delete_product", "delete_pop")} == {"pipeline"}


def test_unknown_argument_is_refused_before_the_handler(default_doc):
    assert refused(default_doc, "delete_pop", pop_id="pop_main", force=True).reason == "unknown_argument"
    assert refused(default_doc, "rename_pop", pop_id="pop_main").reason == "missing_argument"


# ------------------------------------------------- renames later in the batch
#
# The batch records every id a rename changes (`OpContext.renamed`), and a
# deferred check or a money fact of an earlier operation asks `OpContext.ids`
# for the id an entity has at the end of the batch.


def batch(doc: dict[str, Any], *operations: tuple[str, dict[str, Any]]) -> registry.OpContext:
    return registry.run_batch(doc, [{"op": name, "args": args} for name, args in operations])


def test_final_ids_follow_a_chain_from_the_moment_asked():
    renames = [
        registry.Rename("pop", "a", "b"),
        registry.Rename("pop", "b", "c"),
        registry.Rename("vendor", "a", "z"),          # another kind with the same id
        registry.Rename("pop", "c", "a"),             # back to the first id
        registry.Rename("pop", "a", "d"),
    ]
    assert registry.FinalIds(renames, 0).of("pop", "a") == "d"
    assert registry.FinalIds(renames, 1).of("pop", "a") == "d"   # the Pop that was `a` after the first rename
    assert registry.FinalIds(renames, 2).of("pop", "c") == "d"
    assert registry.FinalIds(renames, 5).of("pop", "a") == "a"   # nothing renamed since
    assert registry.FinalIds(renames, 0).of("pop", "never") == "never"
    assert registry.FinalIds(renames, 0).of("vendor", "a") == "z"
    # An id that names an entity of one of several kinds.
    assert registry.FinalIds(renames[:3], 0).of(("pop", "product"), "a") == "c"


def test_final_ids_scope_a_product_by_its_vendor_and_a_contract_by_its_profile():
    renames = [
        registry.Rename("product", "p", "q", parent_id="v1"),
        registry.Rename("vendor", "v1", "v2"),
        registry.Rename("product", "q", "r", parent_id="v2"),
        registry.Rename("product", "p", "other", parent_id="v9"),
        registry.Rename("fee", "f", "g", parent_id="profile_a"),
        registry.Rename("profile", "profile_a", "profile_b"),
        registry.Rename("fee", "g", "h", parent_id="profile_b"),
    ]
    ids = registry.FinalIds(renames, 0)
    assert ids.product("p", "v1") == ("v2", "r")
    assert ids.product("p") == (None, "r")              # no vendor given: the id is followed
    assert ids.product("p", "v9") == ("v9", "other")
    assert ids.ref({"vendor_id": "v1", "product_id": "p"}) == {"vendor_id": "v2", "product_id": "r"}
    assert ids.ref({"product_id": "untouched"}) == {"product_id": "untouched"}
    assert ids.pair("fee", "f", "profile_a") == ("profile_b", "h")
    assert ids.pair("fee", "f", "profile_z") == ("profile_z", "f")   # a fee of that id in another profile
    assert ids.of("profile", "profile_a") == "profile_b"


@pytest.mark.parametrize("name,args,kind,old,new,parent", [
    ("rename_vendor", {"vendor_id": "vendor_alpha", "new_vendor_id": "v_x"}, "vendor", "vendor_alpha", "v_x", None),
    ("rename_product", {"product_id": "prod_prepaid_alpha", "new_product_id": "p_x"},
     "product", "prod_prepaid_alpha", "p_x", "vendor_alpha"),
    ("rename_pop", {"pop_id": "pop_main", "new_pop_id": "pop_x"}, "pop", "pop_main", "pop_x", None),
    ("rename_profile", {"pipeline_profile_id": "scheme_access_pipeline", "new_pipeline_profile_id": "s_x"},
     "profile", "scheme_access_pipeline", "s_x", None),
    ("rename_fee", {**_SCHEME, "fee_id": "fee_scheme_access", "new_fee_id": "fee_x"},
     "fee", "fee_scheme_access", "fee_x", "scheme_access_pipeline"),
    ("rename_demand", {**_SCHEME, "settlement_demand_id": "sd_scheme_purchase_clearing",
                       "new_settlement_demand_id": "sd_x"},
     "demand", "sd_scheme_purchase_clearing", "sd_x", "scheme_access_pipeline"),
    ("rename_ledger", {**_ISSUER, "ledger_ref": "withdrawn_funds", "new_ledger_ref": "l_x"},
     "ledger", "withdrawn_funds", "l_x", "prepaid_card_pipeline"),
    ("rename_container", {**_ISSUER, "container_ref": "customer_funds_cash_container", "new_container_ref": "c_x"},
     "container", "customer_funds_cash_container", "c_x", "prepaid_card_pipeline"),
])
def test_every_rename_operation_reports_the_id_it_changed(default_doc, name, args, kind, old, new, parent):
    ctx = apply(default_doc, name, **args)
    assert ctx._renames == [registry.Rename(kind, old, new, parent)]
    assert ctx.ids.of(kind, old, parent) == old, "inside a handler nothing was renamed since"
    assert registry.FinalIds(ctx._renames, 0).pair(kind, old, parent) == (parent, new)


def test_every_rename_operation_of_the_catalog_reports(default_doc):
    reported = {"rename_vendor", "rename_product", "rename_pop", "rename_profile", "rename_fee",
                "rename_demand", "rename_ledger", "rename_container"}
    assert {spec.name for spec in registry.all_specs() if spec.group == "rename"} == reported
    # A copy is another entity: a clone reports no rename.
    ctx = batch(default_doc,
                ("clone_product", {"product_id": "prod_prepaid_alpha", "new_product_id": "prod_copy"}),
                ("clone_profile", {"pipeline_profile_id": "acquiring_pipeline", "new_pipeline_profile_id": "a2"}))
    assert ctx._renames == []


def test_rename_in_batch_the_facts_of_a_delete_name_the_final_ids(default_doc):
    unbind = ("delete_vendor", {"vendor_id": "vendor_proto_bank", "on_reference": "remove_dependents"})
    ctx = batch(default_doc, unbind, ("rename_pop", {"pop_id": "pop_main", "new_pop_id": "pop_x"}),
                ("rename_pop", {"pop_id": "pop_x", "new_pop_id": "pop_y"}))
    (fact,) = ctx.money_facts
    assert (fact["amount"], fact["holder"], fact["pop_id"]) == ("Pop cash", "Pop 'pop_y'", "pop_y")
    assert (fact["operation"], fact["opening_amount"]) == ("delete_vendor", 2000000.0)

    # An opening claim row handed to another holder, then that holder renamed.
    doc = with_spare_product(default_doc, "vendor_alpha")
    _v, issuer = d.require_product(doc, "prod_prepaid_alpha")
    _v, spare = d.require_product(doc, "prod_spare")
    spare["claims"] = copy.deepcopy(issuer["claims"])
    spare["pipeline_role_bindings"] = {"entity_roles": {
        "correspondent_product": dict(d.entity_roles(issuer)["correspondent_product"])}}
    paths = sorted(reference_paths(refused(doc, "delete_product", product_id="prod_prepaid_alpha")))
    ctx = batch(
        doc,
        ("delete_product", {"product_id": "prod_prepaid_alpha", "on_reference": "rebind",
                            "rebind_map": {path: {"product_id": "prod_spare", "vendor_id": "vendor_alpha"}
                                           for path in paths}}),
        ("rename_product", {"product_id": "prod_spare", "new_product_id": "prod_heir"}),
        ("rename_product", {"product_id": "prod_proto_bank_deposits", "new_product_id": "bank_x"}))
    assert sorted((f["amount"], f["holder"], f["profile_and_field"]) for f in ctx.money_facts) == [
        ("Opening claim at a custodian", "holder_id 'prod_heir', claim_ref 'fees'",
         "deposit_opening_balances[] on custodian product (vendor_proto_bank, bank_x)"),
        ("Opening claim at a custodian", "holder_id 'prod_heir', claim_ref 'settlement'",
         "deposit_opening_balances[] on custodian product (vendor_proto_bank, bank_x)")]

    # A container opening handed to another container, then everything renamed.
    key = {"pipeline_profile_id": "custodian_deposit_pipeline", "container_ref": "custodian_cash_container"}
    doc = copy.deepcopy(default_doc)
    d.require_profile(doc, "custodian_deposit_pipeline")["value_container_construction"].append(
        {"container_ref": "second_cash_container", "path_pattern": "[Container][{product_role}][Cash-2]"})
    ctx = batch(
        doc,
        ("delete_container", {**key, "on_reference": "rebind",
                              "rebind_map": {"*": {"container_ref": "second_cash_container"}}}),
        ("rename_container", {"pipeline_profile_id": "custodian_deposit_pipeline",
                              "container_ref": "second_cash_container", "new_container_ref": "till"}),
        ("rename_profile", {"pipeline_profile_id": "custodian_deposit_pipeline",
                            "new_pipeline_profile_id": "bank_profile"}),
        ("rename_vendor", {"vendor_id": "vendor_proto_bank", "new_vendor_id": "bank_v"}))
    (fact,) = ctx.money_facts
    assert fact["holder"] == "product (bank_v, prod_proto_bank_deposits)"
    assert fact["payment_source"] == "container 'till' of that product"
    assert "container 'till' of profile 'bank_profile'" in fact["profile_and_field"]
