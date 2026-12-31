"""World Builder editor: calendars, regions, vendors and products (handoff 98,
spec 97 §Calendars and regions, §Vendors and products).

Every operation of `engine/world_builder/editor/operations/world_ops.py` is run
on `configs/prototype_v3_runtime_example.yaml` (spec 97 acceptance criterion 2):
it applies, and where the edit is meant to keep the world valid the loader
accepts the result, or it is refused with a named reason. The table
`EXAMPLE_RUNS` is that record; the tests below it cover each rule.
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import pytest

from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.templates import BLANK_V3
from engine.world_builder.validation import validate_yaml_string

ROOT = Path(__file__).resolve().parents[1]

CALENDAR_REGION_OPS = (
    "create_calendar", "update_calendar", "create_region", "update_region",
    "set_vendor_region", "set_pop_region",
)
VENDOR_PRODUCT_OPS = (
    "create_vendor", "update_vendor", "clone_vendor", "create_product", "update_product",
    "clone_product", "bind_pipeline_profile", "set_role_binding", "clear_role_binding",
    "set_default_product_role", "set_container_opening", "clear_container_opening",
    "set_product_claim", "clear_product_claim", "set_settlement_claim_ref", "set_fee_claim_ref",
    "set_deposit_opening", "clear_deposit_opening",
)
ALL_OPS = CALENDAR_REGION_OPS + VENDOR_PRODUCT_OPS


def _load(relative: str) -> dict[str, Any]:
    return d.parse_yaml((ROOT / relative).read_text(encoding="utf-8"))


@pytest.fixture()
def example() -> dict[str, Any]:
    return _load("configs/prototype_v3_runtime_example.yaml")


@pytest.fixture()
def fixture_world() -> dict[str, Any]:
    return _load("tests/fixtures/v3_pipeline_full.yaml")


@pytest.fixture()
def v0_world() -> dict[str, Any]:
    return _load("configs/prototype_v0.yaml")


@pytest.fixture()
def blank() -> dict[str, Any]:
    return d.parse_yaml(BLANK_V3)


def run(doc: dict[str, Any], *ops: tuple[str, dict[str, Any]]) -> registry.OpContext:
    return registry.run_batch(doc, [{"op": name, "args": args} for name, args in ops])


def refused(doc: dict[str, Any], *ops: tuple[str, dict[str, Any]]) -> OperationError:
    before = copy.deepcopy(doc)
    with pytest.raises(OperationError) as caught:
        run(doc, *ops)
    assert doc == before, "a refused batch must leave the document unchanged"
    return caught.value


def report(ctx: registry.OpContext):
    return validate_yaml_string(d.dump_yaml(ctx.doc))


def assert_valid(ctx: registry.OpContext) -> None:
    result = report(ctx)
    assert result.valid, [(e.code, e.message) for e in result.errors]


def error_codes(ctx: registry.OpContext) -> list[str]:
    result = report(ctx)
    assert not result.valid
    return [e.code for e in result.errors]


def product(ctx_or_doc: Any, product_id: str) -> dict[str, Any]:
    doc = ctx_or_doc.doc if isinstance(ctx_or_doc, registry.OpContext) else ctx_or_doc
    return d.require_product(doc, product_id)[1]


def roles(ctx: registry.OpContext, product_id: str) -> dict[str, Any]:
    return d.entity_roles(product(ctx, product_id))


def facts(ctx: registry.OpContext, amount: str) -> list[dict[str, Any]]:
    return [f for f in ctx.money_facts if f["amount"] == amount]


def note_kinds(ctx: registry.OpContext) -> list[str]:
    return [n["kind"] for n in ctx.notes]


# Ids of the shipped example world. A test may use the ids of the world it loads.
ALPHA, ALPHA_CARD = "vendor_alpha", "prod_prepaid_alpha"
BANK, BANK_DEPOSITS = "vendor_proto_bank", "prod_proto_bank_deposits"
ACQUIRER, ACQUIRING = "vendor_acquirer_row", "prod_acquiring"
SCHEME, SCHEME_ACCESS = "vendor_scheme", "prod_scheme_access"
MERCHANTS, CARD_CHANNEL = "vendor_merchants_row", "prod_card_acceptance"
POP = "pop_main"

SINK_PRODUCT = {
    "product_id": "prod_acquiring_two", "product_label": "Second Acquiring",
    "product_class": "SinkProduct", "pipeline_profile_id": "acquiring_pipeline",
    "entity_roles": {"self_agent": {"agent_id": "vendor_acquirer_two"},
                     "self_product": {"product_id": "prod_acquiring_two"}},
    "default_product_role": "self_product",
}
CHANNEL_PRODUCT = {
    "vendor_id": MERCHANTS, "product_id": "prod_card_acceptance_two", "product_label": "Second Channel",
    "product_class": "SinkChannelProduct",
    "accepted_instrument_classes": ["RetailPayment-Card-Prepaid"], "message_pattern": "single_message",
    "served_needs": [{"geography": "domestic", "category": "grocery", "presence": "in_person"}],
    "coding_table": {"default": {"mcc": "5999", "threeds_rate": 0.1}},
    "pipeline_profile_id": "card_acceptance_pipeline",
    "entity_roles": {"self_agent": {"agent_id": MERCHANTS},
                     "self_product": {"product_id": "prod_card_acceptance_two"},
                     "acquirer_product": {"product_id": ACQUIRING}},
    "default_product_role": "self_product",
}
ISSUER_PRODUCT = {
    "product_id": "prod_prepaid_gamma", "product_label": "Gamma Prepaid Card",
    "product_class": "RetailPayment-Card-Prepaid",
    "onboarding_friction": {"min": 0.1, "max": 0.2}, "transaction_friction": {"min": 0.0, "max": 0.1},
    "balance_container_ref": "customer_funds_container", "pipeline_profile_id": "prepaid_card_pipeline",
    "entity_roles": {
        "product_role": {"product_id": "prod_prepaid_gamma"},
        "self_agent": {"agent_id": "vendor_gamma"},
        "scheme_access_product": {"product_id": SCHEME_ACCESS},
        "processor_services_product": {"product_id": "prod_processor_services"},
        "funding_rail_product": {"product_id": "prod_bank_transfer"},
        "correspondent_product": {"product_id": BANK_DEPOSITS},
        "cardholder_counterparty": {"agent_id": "vendor_gamma"},
    },
    "default_product_role": "product_role",
    "value_container_balances": [{"container_ref": "customer_funds_cash_container", "opening_amount": 250.0}],
    "claims": [{"claim_ref": "settlement", "custodian_role": "correspondent_product"},
               {"claim_ref": "fees", "custodian_role": "correspondent_product"}],
    "settlement_claim_ref": {"custodian_role": "correspondent_product", "claim_ref": "settlement"},
    "fee_claim_ref": {"custodian_role": "correspondent_product", "claim_ref": "fees"},
}


# ------------------------------------------------- criterion 2: every operation
#
# One run of each operation on the shipped example world. `outcome` is "valid"
# (applied, and the loader accepts the proposed document), a loader code
# (applied; the edit leaves that hard error for the author, as a draft may),
# or "refused:<reason>".

# The example world ships no calendar and no region; the runs that need one
# create it in the same batch.
_REGION_SETUP: list[tuple[str, dict[str, Any]]] = [
    ("create_calendar", {"calendar_id": "cal_main", "weekend_profile": "fri_sat"}),
    ("create_region", {"region_id": "region_main", "calendar_id": "cal_main"}),
]

EXAMPLE_RUNS: dict[str, tuple[list[tuple[str, dict[str, Any]]], str]] = {
    "create_calendar": ([("create_calendar", {"calendar_id": "cal_main", "weekend_profile": "fri_sat"})], "valid"),
    "update_calendar": (_REGION_SETUP[:1] + [
        ("update_calendar", {"calendar_id": "cal_main", "weekend_profile": "sat_sun",
                             "non_working_overrides": ["2026-01-01"]})], "valid"),
    "create_region": (_REGION_SETUP, "valid"),
    "update_region": (_REGION_SETUP + [("update_region", {"region_id": "region_main", "label": "Main"})], "valid"),
    "set_vendor_region": (_REGION_SETUP + [
        ("set_vendor_region", {"vendor_id": ALPHA, "region_id": "region_main"})], "valid"),
    "set_pop_region": (_REGION_SETUP + [("set_pop_region", {"pop_id": POP, "region_id": "region_main"})], "valid"),
    "create_vendor": ([("create_vendor", {"vendor_id": "vendor_acquirer_two", "vendor_label": "Second Acquirer",
                                          "product": SINK_PRODUCT})], "valid"),
    "update_vendor": ([("update_vendor", {"vendor_id": ALPHA, "vendor_label": "Alpha", "operational": False})],
                      "valid"),
    "clone_vendor": ([("clone_vendor", {"vendor_id": ALPHA, "new_vendor_id": "vendor_gamma",
                                        "product_id_map": {ALPHA_CARD: "prod_prepaid_gamma"}})], "valid"),
    "create_product": ([("create_product", CHANNEL_PRODUCT)], "valid"),
    "update_product": ([("update_product", {"product_id": ALPHA_CARD, "product_label": "Alpha Card",
                                            "onboarding_friction": {"min": 0.0, "max": 0.5}})], "valid"),
    "clone_product": ([("clone_product", {"product_id": ACQUIRING, "new_product_id": "prod_acquiring_two"})],
                      "valid"),
    "bind_pipeline_profile": ([("bind_pipeline_profile", {"product_id": ACQUIRING,
                                                          "pipeline_profile_id": "processor_services_pipeline"})],
                              "valid"),
    "set_role_binding": ([("set_role_binding", {"product_id": ACQUIRING, "role": "scheme_partner",
                                                "selector": {"agent_id": SCHEME, "product_id": SCHEME_ACCESS}})],
                         "valid"),
    "clear_role_binding": ([("clear_role_binding", {"product_id": ALPHA_CARD, "role": "funding_rail_product"})],
                           "E_FUNDING_RAIL_UNBOUND"),
    "set_default_product_role": ([("set_default_product_role", {"product_id": ALPHA_CARD,
                                                                "default_product_role": "self_agent"})], "valid"),
    "set_container_opening": ([("set_container_opening", {"product_id": SCHEME_ACCESS,
                                                          "container_ref": "scheme_settlement_container",
                                                          "opening_amount": 500.0})], "valid"),
    "clear_container_opening": ([("clear_container_opening", {"product_id": ALPHA_CARD,
                                                              "container_ref": "customer_funds_cash_container"})],
                                "valid"),
    "set_product_claim": ([("set_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "reserve",
                                                  "custodian_role": "correspondent_product"})], "valid"),
    "clear_product_claim": ([("clear_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "settlement",
                                                      "custodian_role": "correspondent_product"})],
                            "refused:references_remain"),
    "set_settlement_claim_ref": ([("set_settlement_claim_ref", {"product_id": ALPHA_CARD,
                                                                "custodian_role": "correspondent_product",
                                                                "claim_ref": "missing_claim"})],
                                 "refused:missing_companion"),
    "set_fee_claim_ref": ([("set_fee_claim_ref", {"product_id": ALPHA_CARD,
                                                  "custodian_role": "correspondent_product",
                                                  "claim_ref": "settlement"})], "valid"),
    "set_deposit_opening": ([("set_deposit_opening", {"product_id": BANK_DEPOSITS, "holder_id": ALPHA_CARD,
                                                      "claim_ref": "fees", "opening_amount": 14000.0})],
                            "valid"),
    "clear_deposit_opening": ([("clear_deposit_opening", {"product_id": BANK_DEPOSITS, "holder_id": ALPHA_CARD,
                                                          "claim_ref": "fees"})], "valid"),
}


def test_example_runs_cover_every_operation_of_the_family():
    assert set(EXAMPLE_RUNS) == set(ALL_OPS)
    assert len(ALL_OPS) == 24


@pytest.mark.parametrize("name", ALL_OPS)
def test_every_operation_previews_or_is_refused_on_the_example_world(example, name):
    batch, outcome = EXAMPLE_RUNS[name]
    assert any(op == name for op, _ in batch)
    if outcome.startswith("refused:"):
        assert refused(example, *batch).reason == outcome.split(":", 1)[1]
        return
    before = copy.deepcopy(example)
    ctx = run(example, *batch)
    assert example == before, "a preview works on a copy"
    assert ctx.doc != before
    if outcome == "valid":
        assert_valid(ctx)
    else:
        assert error_codes(ctx) == [outcome]


# --------------------------------------------------------------------- catalog


def test_catalog_declares_the_family():
    by_name = {entry["name"]: entry for entry in registry.catalog()}
    for name in ALL_OPS:
        entry = by_name[name]
        assert entry["group"] == ("calendars_regions" if name in CALENDAR_REGION_OPS else "vendors_products")
        assert entry["summary"].strip()
        assert not entry["kit"]
        properties = entry["arguments"]["properties"]
        assert properties, name
        for argument, schema in properties.items():
            assert schema.get("description"), f"{name}.{argument} has no description"
    # The deletes and renames of these entities belong to other families.
    mine = registry.get_spec("create_vendor").handler.__module__
    for name in ("delete_calendar", "delete_region", "delete_vendor", "delete_product",
                 "rename_vendor", "rename_product"):
        spec = registry.get_spec(name)
        assert spec is None or spec.handler.__module__ != mine


def test_create_vendor_product_takes_the_arguments_of_create_product():
    create_product = registry.get_spec("create_product").params
    nested = registry.get_spec("create_vendor").params["product"]
    assert set(nested["properties"]) == set(create_product) - {"vendor_id"}
    for field in ("product_label", "product_class", "onboarding_friction", "transaction_friction",
                  "pipeline_profile_id", "entity_roles", "default_product_role",
                  "value_container_balances", "accepted_instrument_classes", "message_pattern",
                  "capture_delay_days", "capture_rate", "balance_container_ref", "served_needs",
                  "coding_table", "claims", "settlement_claim_ref", "fee_claim_ref",
                  "deposit_opening_balances"):
        assert field in create_product


# --------------------------------------------------------- calendars and regions


def test_calendar_region_and_bindings_in_one_batch(example):
    ctx = run(
        example,
        ("create_calendar", {"calendar_id": "cal_gulf", "weekend_profile": "fri_sat",
                             "holiday_source_policy": "local_only",
                             "non_working_overrides": ["2026-01-01"]}),
        ("create_region", {"region_id": "region_gulf", "calendar_id": "cal_gulf", "label": "Gulf"}),
        ("set_vendor_region", {"vendor_id": ALPHA, "region_id": "region_gulf"}),
        ("set_pop_region", {"pop_id": POP, "region_id": "region_gulf"}),
        ("update_calendar", {"calendar_id": "cal_gulf", "non_working_overrides": ["2026-01-01", "2026-12-02"],
                             "holiday_sources": {"nager_date": {"enabled": False, "country_code": "AE"}},
                             "clear": ["holiday_source_policy"]}),
        ("update_region", {"region_id": "region_gulf", "label": "Gulf region"}),
    )
    assert_valid(ctx)
    assert ctx.doc["calendars"] == [{
        "calendar_id": "cal_gulf", "weekend_profile": "fri_sat",
        "non_working_overrides": ["2026-01-01", "2026-12-02"],
        "holiday_sources": {"nager_date": {"enabled": False, "country_code": "AE"}},
    }]
    assert ctx.doc["regions"] == [{"region_id": "region_gulf", "calendar_id": "cal_gulf", "label": "Gulf region"}]
    assert d.require_vendor(ctx.doc, ALPHA)["region_id"] == "region_gulf"
    assert d.require_pop(ctx.doc, POP)["region_id"] == "region_gulf"
    assert "calendars" not in example and "regions" not in example


def test_calendar_refusals(example):
    assert refused(example, ("create_calendar", {"calendar_id": "c"}),
                   ("create_calendar", {"calendar_id": "c"})).reason == "id_in_use"
    assert refused(example, ("update_calendar", {"calendar_id": "c", "weekend_profile": "sat_sun"})
                   ).reason == "not_found"
    err = refused(example, ("create_calendar", {"calendar_id": "c"}), ("update_calendar", {"calendar_id": "c"}))
    assert (err.reason, err.index) == ("nothing_to_change", 1)
    assert refused(example, ("create_calendar", {"calendar_id": "c", "weekend_profile": "sun_mon"})
                   ).reason == "invalid_argument"
    err = refused(example, ("create_calendar", {"calendar_id": "c"}),
                  ("update_calendar", {"calendar_id": "c", "weekend_profile": "fri_sat",
                                       "clear": ["weekend_profile"]}))
    assert err.reason == "invalid_argument"


def test_a_value_the_loader_rejects_is_written_and_reported(example):
    ctx = run(example, ("create_calendar", {"calendar_id": "c", "non_working_overrides": ["2026-13-45"]}))
    assert error_codes(ctx) == ["E_NON_WORKING_DATE_INVALID"]


def test_region_needs_its_calendar_after_the_batch(example):
    err = refused(example, ("create_region", {"region_id": "r", "calendar_id": "c"}))
    assert err.reason == "not_found"
    assert err.details["codes"] == ["E_CALENDAR_NOT_FOUND"]
    assert err.details["companion"] == "create_calendar"
    # The calendar may come later in the same batch.
    ctx = run(example, ("create_region", {"region_id": "r", "calendar_id": "c"}),
              ("create_calendar", {"calendar_id": "c"}))
    assert_valid(ctx)
    assert refused(ctx.doc, ("create_region", {"region_id": "r", "calendar_id": "c"})).reason == "id_in_use"
    assert refused(ctx.doc, ("update_region", {"region_id": "r", "calendar_id": "other"})).reason == "not_found"
    assert refused(ctx.doc, ("update_region", {"region_id": "r"})).reason == "nothing_to_change"
    assert refused(ctx.doc, ("update_region", {"region_id": "zz", "label": "x"})).reason == "not_found"
    labelled = run(ctx.doc, ("update_region", {"region_id": "r", "label": "North"}))
    cleared = run(labelled.doc, ("update_region", {"region_id": "r", "clear": ["label"]}))
    assert cleared.doc["regions"] == [{"region_id": "r", "calendar_id": "c"}]


def test_region_on_a_vendor_and_a_pop(example):
    err = refused(example, ("set_vendor_region", {"vendor_id": ALPHA, "region_id": "r"}))
    assert (err.reason, err.details["codes"]) == ("not_found", ["E_REGION_NOT_FOUND"])
    err = refused(example, ("set_pop_region", {"pop_id": POP, "region_id": "r"}))
    assert (err.reason, err.details["codes"]) == ("not_found", ["E_REGION_NOT_FOUND"])
    assert refused(example, ("set_vendor_region", {"vendor_id": "ghost", "region_id": "r"})).reason == "not_found"
    assert refused(example, ("set_pop_region", {"pop_id": "ghost", "region_id": "r"})).reason == "not_found"
    assert refused(example, ("set_vendor_region", {"vendor_id": ALPHA})).reason == "nothing_to_change"
    assert refused(example, ("set_vendor_region", {"vendor_id": ALPHA, "clear": True})).reason == "nothing_to_change"
    assert refused(example, ("set_pop_region", {"pop_id": POP, "clear": True})).reason == "nothing_to_change"
    assert refused(example, ("set_pop_region", {"pop_id": POP, "region_id": "r", "clear": True})
                   ).reason == "invalid_argument"
    with_region = run(
        example, ("create_calendar", {"calendar_id": "c"}),
        ("create_region", {"region_id": "r", "calendar_id": "c"}),
        ("set_vendor_region", {"vendor_id": ALPHA, "region_id": "r"}),
        ("set_pop_region", {"pop_id": POP, "region_id": "r"}))
    assert_valid(with_region)
    cleared = run(with_region.doc, ("set_vendor_region", {"vendor_id": ALPHA, "clear": True}),
                  ("set_pop_region", {"pop_id": POP, "clear": True}))
    assert_valid(cleared)
    assert "region_id" not in d.require_vendor(cleared.doc, ALPHA)
    assert "region_id" not in d.require_pop(cleared.doc, POP)


# --------------------------------------------------------------------- vendors


def test_create_vendor_on_the_blank_skeleton(blank):
    """Criterion 1: on the blank skeleton a vendor can be previewed. The
    skeleton has a pipeline section and no profile, so the first product is of
    a class that needs none, or names a profile the batch also holds."""
    ctx = run(blank, ("create_vendor", {
        "vendor_id": "vendor_one", "vendor_label": "One",
        "product": {"product_id": "prod_one", "product_label": "Card",
                    "product_class": "RetailPayment-Card-Prepaid"}}))
    assert ctx.doc["world"]["vendor_agents"] == [{
        "vendor_id": "vendor_one", "vendor_label": "One", "operational": True,
        "products": [{"product_id": "prod_one", "product_label": "Card",
                      "product_class": "RetailPayment-Card-Prepaid"}]}]
    assert blank["world"]["vendor_agents"] == []
    # A draft may be invalid: the world still has no Pop.
    assert "E_WORLD_MISSING_POP" in error_codes(ctx)

    generic = {"vendor_id": "vendor_two", "vendor_label": "Two",
               "product": {"product_id": "prod_two", "product_label": "Generic",
                           "product_class": "GenericProduct"}}
    err = refused(blank, ("create_vendor", generic))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == ["pipeline_profile_id"]
    assert err.details["companion"] == "create_profile"

    generic["product"]["pipeline_profile_id"] = "plain_profile"
    err = refused(blank, ("create_vendor", generic))
    assert (err.reason, err.details["codes"]) == ("not_found", ["E_PIPELINE_PROFILE_NOT_FOUND"])
    with_profile = copy.deepcopy(blank)
    with_profile["pipeline"]["pipeline_profiles"].append({"pipeline_profile_id": "plain_profile"})
    ctx = run(with_profile, ("create_vendor", generic))
    assert product(ctx, "prod_two")["pipeline_profile_id"] == "plain_profile"


def test_a_world_without_a_pipeline_needs_no_profile(v0_world):
    vendor_id = v0_world["world"]["vendor_agents"][0]["vendor_id"]
    ctx = run(v0_world, ("create_product", {"vendor_id": vendor_id, "product_id": "prod_plain",
                                            "product_label": "Plain", "product_class": "GenericProduct"}),
              ("create_vendor", {"vendor_id": "vendor_sink", "vendor_label": "Sink", "operational": False,
                                 "product": {"product_id": "prod_sink", "product_label": "Sink",
                                             "product_class": "SinkProduct"}}))
    assert_valid(ctx)
    assert d.require_vendor(ctx.doc, "vendor_sink")["operational"] is False


def test_create_vendor_refusals(example):
    args = {"vendor_id": "vendor_acquirer_two", "vendor_label": "Second Acquirer", "product": SINK_PRODUCT}
    assert refused(example, ("create_vendor", {**args, "vendor_id": ALPHA})).reason == "id_in_use"
    err = refused(example, ("create_vendor", {**args, "vendor_id": d.mal_id(example)}))
    assert (err.reason, err.details["codes"]) == ("id_in_use", ["E_MAL_ID_INVALID"])
    taken = {**SINK_PRODUCT, "product_id": ACQUIRING}
    assert refused(example, ("create_vendor", {**args, "product": taken})).reason == "id_in_use"
    assert refused(example, ("create_vendor", {"vendor_id": "v", "vendor_label": "V"})).reason == "missing_argument"
    err = refused(example, ("create_vendor", {**args, "product": {**SINK_PRODUCT, "daily_load": 1}}))
    assert err.reason == "unknown_argument"
    err = refused(example, ("create_vendor", {**args, "product": {**SINK_PRODUCT, "vendor_id": ALPHA}}))
    assert err.reason == "unknown_argument"
    err = refused(example, ("create_vendor", {**args, "product": {"product_id": "p", "product_label": "P"}}))
    assert err.reason == "invalid_argument"
    err = refused(example, ("create_vendor", {**args, "region_id": "nowhere"}))
    assert (err.reason, err.details["codes"]) == ("not_found", ["E_REGION_NOT_FOUND"])


def test_update_vendor(example):
    ctx = run(example, ("create_calendar", {"calendar_id": "c"}),
              ("create_region", {"region_id": "r", "calendar_id": "c"}),
              ("update_vendor", {"vendor_id": ALPHA, "vendor_label": "Alpha Bank", "operational": False,
                                 "region_id": "r"}))
    assert_valid(ctx)
    vendor = d.require_vendor(ctx.doc, ALPHA)
    assert (vendor["vendor_label"], vendor["operational"], vendor["region_id"]) == ("Alpha Bank", False, "r")
    cleared = run(ctx.doc, ("update_vendor", {"vendor_id": ALPHA, "clear": ["region_id"]}))
    assert "region_id" not in d.require_vendor(cleared.doc, ALPHA)
    assert refused(example, ("update_vendor", {"vendor_id": ALPHA})).reason == "nothing_to_change"
    assert refused(example, ("update_vendor", {"vendor_id": "ghost", "vendor_label": "x"})).reason == "not_found"
    assert refused(example, ("update_vendor", {"vendor_id": ALPHA, "region_id": "nowhere"})).reason == "not_found"
    assert refused(example, ("update_vendor", {"vendor_id": ALPHA, "vendor_id_new": "x"})).reason == "unknown_argument"


def test_clone_vendor_rewrites_bindings_to_the_copies(example):
    ctx = run(example, ("clone_vendor", {
        "vendor_id": ALPHA, "new_vendor_id": "vendor_gamma", "new_vendor_label": "Vendor Gamma",
        "product_id_map": {ALPHA_CARD: "prod_prepaid_gamma"}}))
    assert_valid(ctx)
    clone = d.require_vendor(ctx.doc, "vendor_gamma")
    assert clone["vendor_label"] == "Vendor Gamma"
    assert [p["product_id"] for p in clone["products"]] == ["prod_prepaid_gamma"]
    bound = roles(ctx, "prod_prepaid_gamma")
    # Bindings that pointed at the source vendor or its product point at the copies.
    assert bound["product_role"] == {"product_id": "prod_prepaid_gamma"}
    assert bound["self_agent"] == {"agent_id": "vendor_gamma"}
    assert bound["cardholder_counterparty"] == {"agent_id": "vendor_gamma"}
    # Bindings that pointed outside the vendor stay pointed outside.
    source_roles = roles(ctx, ALPHA_CARD)
    for role in ("scheme_access_product", "processor_services_product", "funding_rail_product",
                 "correspondent_product"):
        assert bound[role] == source_roles[role]
    # The source is untouched.
    assert d.require_vendor(ctx.doc, ALPHA) == d.require_vendor(example, ALPHA)
    # The copied opening is named; the claim openings that were not copied are noted.
    [fact] = facts(ctx, "Issuer customer-funds cash")
    assert fact["operation"] == "clone_vendor" and fact["product_id"] == "prod_prepaid_gamma"
    assert "claim_openings_not_copied" in note_kinds(ctx)
    assert not any(row["holder_id"] == "prod_prepaid_gamma"
                   for row in product(ctx, BANK_DEPOSITS)["deposit_opening_balances"])


def test_clone_vendor_of_a_custodian_keeps_rows_only_for_holders_copied_with_it(example):
    ctx = run(example, ("clone_vendor", {"vendor_id": BANK, "new_vendor_id": "vendor_bank_two",
                                         "product_id_map": {BANK_DEPOSITS: "prod_bank_two"}}))
    assert_valid(ctx)
    copy_ = product(ctx, "prod_bank_two")
    assert copy_["deposit_opening_balances"] == []
    assert len(product(ctx, BANK_DEPOSITS)["deposit_opening_balances"]) == 5
    assert "opening_rows_not_copied" in note_kinds(ctx)
    [fact] = facts(ctx, "Custodian cash")
    assert fact["opening_amount"]["amount"] == 21630000.0 and fact["opening_amount"]["at_least"] == 0

    # A holder that lives in the same vendor is copied with its custodian, so
    # its opening row follows it.
    world = copy.deepcopy(example)
    bank = d.require_vendor(world, BANK)
    bank["products"].append({
        "product_id": "prod_treasury", "product_label": "Treasury", "product_class": "GenericProduct",
        "pipeline_profile_id": "acquiring_pipeline",
        "pipeline_role_bindings": {"entity_roles": {"house_bank": {"agent_id": BANK, "product_id": BANK_DEPOSITS}}},
        "claims": [{"claim_ref": "float", "custodian_role": "house_bank"}]})
    bank["products"][0]["deposit_opening_balances"].append(
        {"holder_id": "prod_treasury", "claim_ref": "float", "opening_amount": 7.0, "currency": "USD"})
    ctx = run(world, ("clone_vendor", {
        "vendor_id": BANK, "new_vendor_id": "vendor_bank_two",
        "product_id_map": {BANK_DEPOSITS: "prod_bank_two", "prod_treasury": "prod_treasury_two"}}))
    assert product(ctx, "prod_bank_two")["deposit_opening_balances"] == [
        {"holder_id": "prod_treasury_two", "claim_ref": "float", "opening_amount": 7.0, "currency": "USD"}]
    assert roles(ctx, "prod_treasury_two")["house_bank"] == {
        "agent_id": "vendor_bank_two", "product_id": "prod_bank_two"}
    [fact] = facts(ctx, "Product claim")
    assert fact["holder_id"] == "prod_treasury_two" and fact["opening_amount"]["amount"] == 7.0


def test_clone_vendor_refusals(example):
    base = {"vendor_id": ALPHA, "new_vendor_id": "vendor_gamma", "product_id_map": {ALPHA_CARD: "prod_gamma"}}
    assert refused(example, ("clone_vendor", {**base, "vendor_id": "ghost"})).reason == "not_found"
    assert refused(example, ("clone_vendor", {**base, "new_vendor_id": BANK})).reason == "id_in_use"
    err = refused(example, ("clone_vendor", {**base, "product_id_map": {}}))
    assert (err.reason, err.details["missing"]) == ("missing_argument", [f"product_id_map.{ALPHA_CARD}"])
    err = refused(example, ("clone_vendor", {**base, "product_id_map": {ALPHA_CARD: "p", ACQUIRING: "q"}}))
    assert err.reason == "invalid_argument"
    assert refused(example, ("clone_vendor", {**base, "product_id_map": {ALPHA_CARD: ACQUIRING}})
                   ).reason == "id_in_use"
    assert refused(example, ("clone_vendor", {**base, "product_id_map": {ALPHA_CARD: ""}})
                   ).reason == "invalid_argument"


# -------------------------------------------------------------------- products


def test_create_channel_product(example):
    ctx = run(example, ("create_product", CHANNEL_PRODUCT))
    assert_valid(ctx)
    created = product(ctx, "prod_card_acceptance_two")
    assert list(created)[:3] == ["product_id", "product_label", "product_class"]
    assert created["message_pattern"] == "single_message"
    assert created["pipeline_role_bindings"]["default_product_role"] == "self_product"
    assert d.find_product(ctx.doc, "prod_card_acceptance_two", MERCHANTS) is not None


def test_channel_class_rules_name_what_is_missing(example):
    bare = {"vendor_id": MERCHANTS, "product_id": "prod_x", "product_label": "X",
            "product_class": "SinkChannelProduct", "message_pattern": "dual_message"}
    err = refused(example, ("create_product", bare))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == [
        "accepted_instrument_classes", "served_needs", "coding_table", "capture_delay_days"]
    assert err.details["product_class"] == "SinkChannelProduct"
    assert set(err.details["codes"]) == {
        "E_CHANNEL_ACCEPTANCE_INVALID", "E_CHANNEL_NEEDS_INVALID", "E_CHANNEL_CAPTURE_PARAM_INVALID"}
    err = refused(example, ("create_product", {**CHANNEL_PRODUCT, "message_pattern": None}))
    assert err.details["missing"] == ["message_pattern"]
    err = refused(example, ("create_product", {**CHANNEL_PRODUCT,
                                               "coding_table": {"grocery": {"mcc": "5411", "threeds_rate": 0}}}))
    assert err.details["missing"] == ["coding_table.default"]
    # An empty served_needs list is a channel that serves no need; the loader accepts it.
    assert_valid(run(example, ("create_product", {**CHANNEL_PRODUCT, "served_needs": []})))


def test_keys_of_another_class_are_refused(example):
    sink = {"vendor_id": ACQUIRER, "product_id": "prod_x", "product_label": "X", "product_class": "SinkProduct",
            "pipeline_profile_id": "acquiring_pipeline"}
    for key, value in (("accepted_instrument_classes", ["GenericProduct"]), ("message_pattern", "single_message"),
                       ("capture_delay_days", 1), ("capture_rate", 0.5), ("served_needs", []),
                       ("coding_table", {"default": {"mcc": "5999", "threeds_rate": 0.0}})):
        err = refused(example, ("create_product", {**sink, key: value}))
        assert (err.reason, err.details["fields"]) == ("not_allowed", [key]), key
    err = refused(example, ("create_product", {**sink, "deposit_opening_balances": []}))
    assert (err.reason, err.details["codes"]) == ("not_allowed", ["E_DEPOSIT_OPENING_INVALID"])
    err = refused(example, ("update_product", {"product_id": ACQUIRING, "message_pattern": "single_message"}))
    assert (err.reason, err.details["codes"]) == ("not_allowed", ["E_CHANNEL_MESSAGE_PATTERN_INVALID"])
    assert refused(example, ("create_product", {**sink, "product_class": "Wallet"})).reason == "invalid_argument"


def test_a_class_that_needs_a_profile_is_refused_until_the_profile_exists(example):
    for product_class in ("GenericProduct", "SinkProduct", "CustodianProduct"):
        err = refused(example, ("create_product", {"vendor_id": SCHEME, "product_id": "prod_x",
                                                   "product_label": "X", "product_class": product_class}))
        assert err.reason == "missing_required_field", product_class
        assert err.details["missing"] == ["pipeline_profile_id"]
    err = refused(example, ("create_product", {"vendor_id": SCHEME, "product_id": "prod_x", "product_label": "X",
                                               "product_class": "SinkProduct",
                                               "pipeline_profile_id": "no_such_profile"}))
    assert err.reason == "not_found"
    assert err.details["codes"] == ["E_PIPELINE_PROFILE_NOT_FOUND"]
    assert err.details["companion"] == "create_profile"
    assert refused(example, ("create_product", {"vendor_id": "ghost", "product_id": "prod_x", "product_label": "X",
                                                "product_class": "SinkProduct"})).reason == "not_found"
    assert refused(example, ("create_product", {"vendor_id": SCHEME, "product_id": ACQUIRING,
                                                "product_label": "X", "product_class": "SinkProduct"})
                   ).reason == "id_in_use"


def test_custodian_class_rules(example):
    custodian = {"product_id": "prod_bank_two", "product_label": "Second Bank Deposits",
                 "product_class": "CustodianProduct", "pipeline_profile_id": "custodian_deposit_pipeline",
                 "entity_roles": {"product_role": {"product_id": "prod_bank_two"},
                                  "self_agent": {"agent_id": "vendor_bank_two"}},
                 "default_product_role": "product_role",
                 "value_container_balances": [{"container_ref": "custodian_cash_container",
                                               "opening_amount": 1000.0, "currency": "USD"}]}
    vendor = {"vendor_id": "vendor_bank_two", "vendor_label": "Second Bank"}
    ctx = run(example, ("create_vendor", {**vendor, "product": custodian}))
    assert_valid(ctx)
    [fact] = facts(ctx, "Custodian cash")
    assert fact["operation"] == "create_vendor"
    assert fact["holder"] == "product 'prod_bank_two' of vendor 'vendor_bank_two'"
    assert fact["opening_amount"] == {"amount": 1000.0, "currency": "USD", "at_least": 0}
    assert "custodian_cash_container" in fact["payment_source"]
    assert "E_CUSTODIAN_CASH_SHORT" in fact["runtime_resolution"]

    # A profile with no deposit container and no cash container is named as what is missing.
    bad = {**custodian, "pipeline_profile_id": "acquiring_pipeline", "value_container_balances": None}
    err = refused(example, ("create_vendor", {**vendor, "product": bad}))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == [
        "pipeline_profile.value_container_construction[deposit container]",
        "pipeline_profile.value_container_construction[cash container]"]
    assert err.details["companion"] == "add_container"
    assert set(err.details["codes"]) == {"E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", "E_CUSTODIAN_CASH_MISSING"}


def test_a_new_custodian_may_open_claim_rows_for_holders_that_declare_them(example):
    custodian = {"product_id": "prod_bank_two", "product_label": "Second Bank Deposits",
                 "product_class": "CustodianProduct", "pipeline_profile_id": "custodian_deposit_pipeline",
                 "entity_roles": {"product_role": {"product_id": "prod_bank_two"},
                                  "self_agent": {"agent_id": "vendor_bank_two"}},
                 "default_product_role": "product_role",
                 "value_container_balances": [{"container_ref": "custodian_cash_container", "opening_amount": 10.0}],
                 "deposit_opening_balances": [{"holder_id": ALPHA_CARD, "claim_ref": "reserve",
                                               "opening_amount": 5.0}]}
    create = ("create_vendor", {"vendor_id": "vendor_bank_two", "vendor_label": "Second Bank",
                                "product": custodian})
    err = refused(example, create)
    assert (err.reason, err.operation) == ("missing_companion", "create_vendor")
    assert err.details["companion"] == "set_product_claim"
    ctx = run(
        example, create,
        ("set_role_binding", {"product_id": ALPHA_CARD, "role": "second_bank",
                              "selector": {"product_id": "prod_bank_two"}}),
        ("set_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "reserve", "custodian_role": "second_bank"}),
    )
    assert_valid(ctx)
    assert product(ctx, "prod_bank_two")["deposit_opening_balances"] == [
        {"holder_id": ALPHA_CARD, "claim_ref": "reserve", "opening_amount": 5.0, "currency": "USD"}]
    assert sorted(f["amount"] for f in ctx.money_facts) == ["Custodian cash", "Product claim"]
    [cash] = facts(ctx, "Custodian cash")
    assert cash["opening_amount"] == {"amount": 10.0, "currency": "USD", "at_least": 5.0}
    assert ctx.notes == []


def test_a_balance_container_needs_its_rail_correspondent_and_claims(example):
    vendor = {"vendor_id": "vendor_gamma", "vendor_label": "Vendor Gamma"}
    bare = {k: v for k, v in ISSUER_PRODUCT.items()
            if k not in ("claims", "settlement_claim_ref", "fee_claim_ref")}
    bare["entity_roles"] = {k: v for k, v in ISSUER_PRODUCT["entity_roles"].items()
                            if k not in ("funding_rail_product", "correspondent_product")}
    err = refused(example, ("create_vendor", {**vendor, "product": bare}))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == [
        "pipeline_role_bindings.entity_roles.funding_rail_product",
        "pipeline_role_bindings.entity_roles.correspondent_product",
        "claims", "settlement_claim_ref", "fee_claim_ref"]
    assert {"E_FUNDING_RAIL_UNBOUND", "E_CORRESPONDENT_UNBOUND"} <= set(err.details["codes"])

    # The companions may come from other operations of the same batch, in any order.
    ctx = run(
        example,
        ("create_vendor", {**vendor, "product": bare}),
        ("set_settlement_claim_ref", {"product_id": "prod_prepaid_gamma",
                                      "custodian_role": "correspondent_product", "claim_ref": "settlement"}),
        ("set_fee_claim_ref", {"product_id": "prod_prepaid_gamma",
                               "custodian_role": "correspondent_product", "claim_ref": "fees"}),
        ("set_product_claim", {"product_id": "prod_prepaid_gamma", "claim_ref": "settlement",
                               "custodian_role": "correspondent_product"}),
        ("set_product_claim", {"product_id": "prod_prepaid_gamma", "claim_ref": "fees",
                               "custodian_role": "correspondent_product"}),
        ("set_role_binding", {"product_id": "prod_prepaid_gamma", "role": "funding_rail_product",
                              "selector": {"product_id": "prod_bank_transfer"}}),
        ("set_role_binding", {"product_id": "prod_prepaid_gamma", "role": "correspondent_product",
                              "selector": {"product_id": BANK_DEPOSITS}}),
    )
    assert_valid(ctx)


def test_create_issuer_names_every_amount_it_writes(example):
    ctx = run(
        example,
        ("create_vendor", {"vendor_id": "vendor_gamma", "vendor_label": "Vendor Gamma", "product": ISSUER_PRODUCT}),
        ("set_deposit_opening", {"product_id": BANK_DEPOSITS, "holder_id": "prod_prepaid_gamma",
                                 "claim_ref": "settlement", "opening_amount": 1000.0}),
        ("set_deposit_opening", {"product_id": BANK_DEPOSITS, "holder_id": "prod_prepaid_gamma",
                                 "claim_ref": "fees", "opening_amount": 500.0}),
        ("set_container_opening", {"product_id": BANK_DEPOSITS, "container_ref": "custodian_cash_container",
                                   "opening_amount": 21631500.0}),
    )
    assert_valid(ctx)
    created = product(ctx, "prod_prepaid_gamma")
    assert created["pipeline_role_bindings"]["value_container_balances"] == [
        {"container_ref": "customer_funds_cash_container", "opening_amount": 250.0, "currency": "USD"}]
    assert list(created) == [
        "product_id", "product_label", "product_class", "onboarding_friction", "transaction_friction",
        "balance_container_ref", "pipeline_profile_id", "pipeline_role_bindings", "claims",
        "settlement_claim_ref", "fee_claim_ref"]

    for fact in ctx.money_facts:
        for key in ("amount", "profile_and_field", "holder", "opening_amount", "payment_source",
                    "runtime_resolution", "operation"):
            assert fact[key] not in (None, ""), (fact["amount"], key)
    [cash] = facts(ctx, "Issuer customer-funds cash")
    assert cash["operation"] == "create_vendor"
    assert cash["holder"] == "product 'prod_prepaid_gamma' of vendor 'vendor_gamma'"
    assert cash["opening_amount"] == {"amount": 250.0, "currency": "USD", "at_least": 0}
    assert "prepaid_card_pipeline" in cash["profile_and_field"]
    assert "E_OPENING_CASH_SHORT" in cash["runtime_resolution"]
    [settlement] = facts(ctx, "Issuer settlement claim")
    assert settlement["operation"] == "set_deposit_opening"
    assert settlement["opening_amount"] == {"amount": 1000.0, "currency": "USD"}
    assert settlement["holder"].startswith("product 'prod_prepaid_gamma' of vendor 'vendor_gamma'")
    assert "correspondent cash" in settlement["payment_source"]
    assert "custodian_cash_container" in settlement["payment_source"]
    assert "deposit_container" in settlement["profile_and_field"]
    [fee] = facts(ctx, "Issuer fee claim")
    assert fee["opening_amount"]["amount"] == 500.0 and "fee payments" in fee["runtime_resolution"]
    [bank_cash] = facts(ctx, "Custodian cash")
    assert bank_cash["opening_amount"]["amount"] == 21631500.0
    assert bank_cash["opening_amount"]["at_least"] == 21631500.0


def test_claims_and_claim_refs_need_their_companions(example):
    vendor = {"vendor_id": "vendor_gamma", "vendor_label": "Vendor Gamma"}
    unmatched = {**ISSUER_PRODUCT,
                 "fee_claim_ref": {"custodian_role": "correspondent_product", "claim_ref": "charges"}}
    err = refused(example, ("create_vendor", {**vendor, "product": unmatched}))
    assert err.reason == "missing_companion"
    assert err.details["companion"] == "set_product_claim"
    assert err.details["codes"] == ["E_CLAIM_REF_INVALID"]

    unbound = {**ISSUER_PRODUCT,
               "claims": ISSUER_PRODUCT["claims"] + [{"claim_ref": "float", "custodian_role": "house_bank"}]}
    err = refused(example, ("create_vendor", {**vendor, "product": unbound}))
    assert err.reason == "missing_companion"
    assert (err.details["companion"], err.details["role"]) == ("set_role_binding", "house_bank")

    twice = {**ISSUER_PRODUCT, "value_container_balances": ISSUER_PRODUCT["value_container_balances"] * 2}
    assert refused(example, ("create_vendor", {**vendor, "product": twice})).reason == "invalid_argument"


def test_update_product(example):
    ctx = run(example, ("update_product", {
        "product_id": ALPHA_CARD, "vendor_id": ALPHA, "product_label": "Alpha Card",
        "onboarding_friction": {"min": 0.0, "max": 0.5}, "clear": ["transaction_friction"]}))
    assert_valid(ctx)
    updated = product(ctx, ALPHA_CARD)
    assert updated["product_label"] == "Alpha Card"
    assert updated["onboarding_friction"] == {"min": 0.0, "max": 0.5}
    assert "transaction_friction" not in updated

    single = run(example, ("update_product", {"product_id": CARD_CHANNEL, "message_pattern": "single_message",
                                              "clear": ["capture_delay_days", "capture_rate"]}))
    assert_valid(single)
    assert product(single, CARD_CHANNEL)["message_pattern"] == "single_message"
    # Left to the loader: capture keys on a single_message channel are not in the class table.
    kept = run(example, ("update_product", {"product_id": CARD_CHANNEL, "message_pattern": "single_message"}))
    assert error_codes(kept) == ["E_CHANNEL_CAPTURE_PARAM_INVALID"]
    wider = run(example, ("update_product", {
        "product_id": CARD_CHANNEL, "accepted_instrument_classes": ["RetailPayment-Card-Prepaid", "GenericProduct"],
        "capture_delay_days": 2, "capture_rate": 0.9,
        "served_needs": [{"geography": "overseas", "category": "travel", "presence": "e_com"}],
        "coding_table": {"default": {"mcc": "4722", "threeds_rate": 0.5}}}))
    assert_valid(wider)

    assert refused(example, ("update_product", {"product_id": ALPHA_CARD})).reason == "nothing_to_change"
    assert refused(example, ("update_product", {"product_id": "ghost", "product_label": "x"})).reason == "not_found"
    assert refused(example, ("update_product", {"product_id": ALPHA_CARD, "vendor_id": BANK,
                                                "product_label": "x"})).reason == "not_found"
    assert refused(example, ("update_product", {"product_id": ALPHA_CARD, "product_class": "SinkProduct"})
                   ).reason == "unknown_argument"
    assert refused(example, ("update_product", {"product_id": ALPHA_CARD,
                                                "onboarding_friction": {"min": 0.1}})).reason == "invalid_argument"


def test_update_product_may_not_open_a_class_gap(example):
    err = refused(example, ("update_product", {"product_id": CARD_CHANNEL, "clear": ["served_needs"]}))
    assert (err.reason, err.details["missing"]) == ("missing_required_field", ["served_needs"])
    err = refused(example, ("update_product", {"product_id": CARD_CHANNEL, "clear": ["capture_delay_days"]}))
    assert err.details["missing"] == ["capture_delay_days"]

    # A balance container on an instrument that lacks the rail, the correspondent and the claims.
    world = copy.deepcopy(example)
    card = product(world, ALPHA_CARD)
    for key in ("balance_container_ref", "claims", "settlement_claim_ref", "fee_claim_ref"):
        del card[key]
    del card["pipeline_role_bindings"]["entity_roles"]["funding_rail_product"]
    err = refused(world, ("update_product", {"product_id": ALPHA_CARD,
                                             "balance_container_ref": "customer_funds_container"}))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == [
        "pipeline_role_bindings.entity_roles.funding_rail_product", "claims", "settlement_claim_ref",
        "fee_claim_ref"]

    # A gap the product already had does not block an unrelated repair step.
    broken = copy.deepcopy(example)
    del product(broken, CARD_CHANNEL)["coding_table"]
    ctx = run(broken, ("update_product", {"product_id": CARD_CHANNEL, "product_label": "Cards"}))
    assert error_codes(ctx) == ["E_CHANNEL_NEEDS_INVALID"]
    repaired = run(ctx.doc, ("update_product", {
        "product_id": CARD_CHANNEL, "coding_table": {"default": {"mcc": "5999", "threeds_rate": 0.2}}}))
    assert_valid(repaired)


def test_update_product_clears_a_stray_deposit_key_only_off_a_custodian(example):
    err = refused(example, ("update_product", {"product_id": BANK_DEPOSITS, "clear": ["deposit_opening_balances"]}))
    assert err.reason == "not_allowed"
    broken = copy.deepcopy(example)
    product(broken, ACQUIRING)["deposit_opening_balances"] = []
    assert validate_yaml_string(d.dump_yaml(broken)).errors[0].code == "E_DEPOSIT_OPENING_INVALID"
    ctx = run(broken, ("update_product", {"product_id": ACQUIRING, "clear": ["deposit_opening_balances"]}))
    assert_valid(ctx)


def test_clone_product_on_the_same_vendor(example):
    ctx = run(example, ("clone_product", {"product_id": ACQUIRING, "new_product_id": "prod_acquiring_two",
                                          "new_product_label": "Second Acquiring"}))
    assert_valid(ctx)
    owner, clone = d.require_product(ctx.doc, "prod_acquiring_two")
    assert owner["vendor_id"] == ACQUIRER and clone["product_label"] == "Second Acquiring"
    assert roles(ctx, "prod_acquiring_two") == {
        "self_agent": {"agent_id": ACQUIRER}, "self_product": {"product_id": "prod_acquiring_two"}}
    assert roles(ctx, ACQUIRING)["self_product"] == {"product_id": ACQUIRING}
    assert ctx.notes == []


def test_clone_product_onto_another_vendor(example):
    ctx = run(example, ("clone_product", {"product_id": ACQUIRING, "vendor_id": ACQUIRER,
                                          "new_product_id": "prod_acquiring_two", "target_vendor_id": SCHEME}))
    owner, _ = d.require_product(ctx.doc, "prod_acquiring_two")
    assert owner["vendor_id"] == SCHEME
    bound = roles(ctx, "prod_acquiring_two")
    assert bound["self_product"] == {"product_id": "prod_acquiring_two"}
    # A role that named the source vendor alone is not guessed at: it stays, and the preview says so.
    assert bound["self_agent"] == {"agent_id": ACQUIRER}
    [note] = [n for n in ctx.notes if n["kind"] == "role_names_source_vendor"]
    assert note["roles"] == ["self_agent"] and note["operation"] == "clone_product"

    # A selector that names the source product together with its vendor follows the copy.
    world = copy.deepcopy(example)
    d.entity_roles(product(world, ACQUIRING))["self_product"] = {"agent_id": ACQUIRER, "product_id": ACQUIRING}
    ctx = run(world, ("clone_product", {"product_id": ACQUIRING, "new_product_id": "prod_acquiring_two",
                                        "target_vendor_id": SCHEME}))
    assert roles(ctx, "prod_acquiring_two")["self_product"] == {
        "agent_id": SCHEME, "product_id": "prod_acquiring_two"}


def test_clone_product_of_a_custodian_and_of_an_issuer(example):
    ctx = run(example, ("clone_product", {"product_id": BANK_DEPOSITS, "new_product_id": "prod_bank_two"}))
    assert_valid(ctx)
    assert product(ctx, "prod_bank_two")["deposit_opening_balances"] == []
    assert roles(ctx, "prod_bank_two")["product_role"] == {"product_id": "prod_bank_two"}
    assert "opening_rows_not_copied" in note_kinds(ctx)
    assert [f["product_id"] for f in facts(ctx, "Custodian cash")] == ["prod_bank_two"]

    issuer = run(example, ("clone_product", {"product_id": ALPHA_CARD, "new_product_id": "prod_prepaid_alpha_two"}))
    assert roles(issuer, "prod_prepaid_alpha_two")["product_role"] == {"product_id": "prod_prepaid_alpha_two"}
    assert "claim_openings_not_copied" in note_kinds(issuer)
    assert [f["product_id"] for f in facts(issuer, "Issuer customer-funds cash")] == ["prod_prepaid_alpha_two"]
    # The vendor now owns two products; the loader asks each invoice side to name its product.
    assert error_codes(issuer) == ["E_INVOICE_PARTY_PRODUCT_MISSING"]

    assert refused(example, ("clone_product", {"product_id": "ghost", "new_product_id": "p"})).reason == "not_found"
    assert refused(example, ("clone_product", {"product_id": ACQUIRING, "new_product_id": ALPHA_CARD})
                   ).reason == "id_in_use"
    assert refused(example, ("clone_product", {"product_id": ACQUIRING, "new_product_id": "p",
                                               "target_vendor_id": "ghost"})).reason == "not_found"


def test_bind_pipeline_profile(example):
    ctx = run(example, ("bind_pipeline_profile", {"product_id": ACQUIRING, "vendor_id": ACQUIRER,
                                                  "pipeline_profile_id": "processor_services_pipeline"}))
    assert_valid(ctx)
    assert product(ctx, ACQUIRING)["pipeline_profile_id"] == "processor_services_pipeline"
    err = refused(example, ("bind_pipeline_profile", {"product_id": ACQUIRING, "pipeline_profile_id": "ghost"}))
    assert (err.reason, err.details["codes"]) == ("not_found", ["E_PIPELINE_PROFILE_NOT_FOUND"])
    assert refused(example, ("bind_pipeline_profile", {"product_id": ACQUIRING})).reason == "nothing_to_change"
    assert refused(example, ("bind_pipeline_profile", {"product_id": ACQUIRING, "unbind": True,
                                                       "pipeline_profile_id": "acquiring_pipeline"})
                   ).reason == "invalid_argument"
    assert refused(example, ("bind_pipeline_profile", {"product_id": "ghost", "unbind": True})).reason == "not_found"
    # A class that needs a profile keeps one.
    for product_id in (ACQUIRING, BANK_DEPOSITS):
        err = refused(example, ("bind_pipeline_profile", {"product_id": product_id, "unbind": True}))
        assert (err.reason, err.details["missing"]) == ("missing_required_field", ["pipeline_profile_id"])
    # A class the table does not ask a profile of may lose it; the loader reports what then dangles.
    ctx = run(example, ("bind_pipeline_profile", {"product_id": ALPHA_CARD, "unbind": True}))
    assert "pipeline_profile_id" not in product(ctx, ALPHA_CARD)
    assert error_codes(ctx) == ["E_BALANCE_CONTAINER_INVALID"]
    # Rebinding a custodian to a profile without its containers is refused, naming them.
    err = refused(example, ("bind_pipeline_profile", {"product_id": BANK_DEPOSITS,
                                                      "pipeline_profile_id": "acquiring_pipeline"}))
    assert err.reason == "missing_required_field" and err.details["companion"] == "add_container"


def test_bind_pipeline_profile_in_a_world_without_a_pipeline(v0_world):
    product_id = v0_world["world"]["vendor_agents"][0]["products"][0]["product_id"]
    err = refused(v0_world, ("bind_pipeline_profile", {"product_id": product_id, "pipeline_profile_id": "p"}))
    assert (err.reason, err.details["companion"]) == ("not_found", "create_pipeline")


def test_set_role_binding(example):
    ctx = run(
        example,
        ("set_role_binding", {"product_id": ACQUIRING, "role": "scheme_partner",
                              "selector": {"agent_id": SCHEME, "product_id": SCHEME_ACCESS}}),
        ("set_role_binding", {"product_id": ACQUIRING, "role": "scheme_agent", "selector": {"agent_id": SCHEME}}),
        ("set_role_binding", {"product_id": ACQUIRING, "role": "scheme_product",
                              "selector": {"product_id": SCHEME_ACCESS}}),
        ("set_role_binding", {"product_id": ACQUIRING, "role": "house", "selector": {"local": True}}),
        ("set_role_binding", {"product_id": ACQUIRING, "role": "self_product",
                              "selector": {"agent_id": ACQUIRER, "product_id": ACQUIRING}}),
    )
    assert_valid(ctx)
    assert roles(ctx, ACQUIRING) == {
        "self_agent": {"agent_id": ACQUIRER},
        "self_product": {"agent_id": ACQUIRER, "product_id": ACQUIRING},
        "scheme_partner": {"agent_id": SCHEME, "product_id": SCHEME_ACCESS},
        "scheme_agent": {"agent_id": SCHEME},
        "scheme_product": {"product_id": SCHEME_ACCESS},
        "house": {"local": True},
    }
    assert ctx.notes == []


def test_set_role_binding_refusals(example):
    base = {"product_id": ACQUIRING, "role": "partner"}
    err = refused(example, ("set_role_binding", {**base, "role": "ctx.instrument", "selector": {"agent_id": SCHEME}}))
    assert (err.reason, err.details["codes"]) == ("reserved_id", ["E_PIPELINE_ROLE_NAME_RESERVED"])
    for selector in ({}, {"local": False}, {"local": True, "product_id": SCHEME_ACCESS},
                     {"local": True, "agent_id": SCHEME}, {"agent_id": ""}):
        err = refused(example, ("set_role_binding", {**base, "selector": selector}))
        assert err.reason == "invalid_argument", selector
        assert err.details["codes"] == ["E_PIPELINE_ROLE_SELECTOR_INVALID"]
    # A misnamed selector key is an unknown argument, as a misnamed top-level one is.
    err = refused(example, ("set_role_binding", {**base, "selector": {"vendor_id": SCHEME}}))
    assert (err.reason, err.details["unknown"]) == ("unknown_argument", ["vendor_id"])
    assert refused(example, ("set_role_binding", {**base, "selector": {"agent_id": 7}})).reason == "invalid_argument"
    assert refused(example, ("set_role_binding", base)).reason == "missing_argument"
    assert refused(example, ("set_role_binding", {**base, "product_id": "ghost",
                                                  "selector": {"agent_id": SCHEME}})).reason == "not_found"
    # The same rule holds for the roles of a new product.
    err = refused(example, ("create_product", {**CHANNEL_PRODUCT, "entity_roles": {"ctx.pop": {"agent_id": SCHEME}}}))
    assert err.reason == "reserved_id"
    err = refused(example, ("create_product", {**CHANNEL_PRODUCT, "entity_roles": {"partner": {}}}))
    assert err.reason == "invalid_argument"


def test_a_role_that_names_a_missing_party_is_written_and_noted(example):
    ctx = run(example, ("set_role_binding", {"product_id": ACQUIRING, "role": "partner",
                                             "selector": {"agent_id": "vendor_ghost", "product_id": "prod_ghost"}}))
    [note] = ctx.notes
    assert (note["kind"], note["operation"], note["role"]) == ("role_target_missing", "set_role_binding", "partner")
    assert roles(ctx, ACQUIRING)["partner"] == {"agent_id": "vendor_ghost", "product_id": "prod_ghost"}


def test_clear_role_binding(example):
    added = run(example, ("set_role_binding", {"product_id": ACQUIRING, "role": "partner",
                                               "selector": {"agent_id": SCHEME}}))
    ctx = run(added.doc, ("clear_role_binding", {"product_id": ACQUIRING, "role": "partner"}))
    assert_valid(ctx)
    assert roles(ctx, ACQUIRING) == roles(run(example, ("update_vendor", {"vendor_id": ALPHA, "vendor_label": "A"})),
                                          ACQUIRING)
    assert ctx.notes == []
    assert refused(example, ("clear_role_binding", {"product_id": ACQUIRING, "role": "partner"})).reason == "not_found"
    assert refused(example, ("clear_role_binding", {"product_id": "ghost", "role": "self_agent"})).reason == "not_found"
    # Removing a role other fields still name is the author's call; the preview names them.
    ctx = run(example, ("clear_role_binding", {"product_id": ALPHA_CARD, "role": "correspondent_product"}))
    [note] = ctx.notes
    assert note["kind"] == "role_still_named"
    assert note["fields"] == [
        "claims[settlement].custodian_role", "claims[fees].custodian_role",
        "settlement_claim_ref.custodian_role", "fee_claim_ref.custodian_role",
        "balance_container_ref (the role is required while it is set)"]
    assert error_codes(ctx) == ["E_CORRESPONDENT_UNBOUND"]


def test_set_default_product_role(example):
    ctx = run(example, ("set_default_product_role", {"product_id": ALPHA_CARD, "default_product_role": "product_role"}))
    assert_valid(ctx)
    assert ctx.notes == []
    cleared = run(example, ("set_default_product_role", {"product_id": ACQUIRING, "clear": True}))
    assert "default_product_role" not in product(cleared, ACQUIRING)["pipeline_role_bindings"]
    unbound = run(example, ("set_default_product_role", {"product_id": ACQUIRING, "default_product_role": "partner"}))
    assert product(unbound, ACQUIRING)["pipeline_role_bindings"]["default_product_role"] == "partner"
    assert note_kinds(unbound) == ["default_role_unbound"]
    assert refused(example, ("set_default_product_role", {"product_id": ACQUIRING})).reason == "nothing_to_change"
    assert refused(cleared.doc, ("set_default_product_role", {"product_id": ACQUIRING, "clear": True})
                   ).reason == "nothing_to_change"
    assert refused(example, ("set_default_product_role", {"product_id": ACQUIRING, "clear": True,
                                                          "default_product_role": "x"})).reason == "invalid_argument"
    assert refused(example, ("set_default_product_role", {"product_id": "ghost", "clear": True})).reason == "not_found"


# -------------------------------------------------------------------- openings


def test_set_container_opening_names_the_amount(example):
    ctx = run(example, ("set_container_opening", {"product_id": SCHEME_ACCESS, "vendor_id": SCHEME,
                                                  "container_ref": "scheme_settlement_container",
                                                  "opening_amount": 500.0}))
    assert_valid(ctx)
    assert product(ctx, SCHEME_ACCESS)["pipeline_role_bindings"]["value_container_balances"] == [
        {"container_ref": "scheme_settlement_container", "opening_amount": 500.0, "currency": "USD"}]
    [fact] = ctx.money_facts
    assert fact["amount"] == "Path-sink or rail vault"
    assert fact["operation"] == "set_container_opening" and fact["from_kit"] is None
    assert "scheme_access_pipeline" in fact["profile_and_field"]
    assert "value_container_balances[container_ref=scheme_settlement_container].opening_amount" in fact["profile_and_field"]
    assert fact["holder"] == f"product '{SCHEME_ACCESS}' of vendor '{SCHEME}'"
    assert fact["opening_amount"] == {"amount": 500.0, "currency": "USD"}
    assert "fee and settlement_demand payments" in fact["payment_source"]
    assert "existing settlement rules" in fact["runtime_resolution"]

    # An existing row is replaced, and keeps its currency.
    ctx = run(example, ("set_container_opening", {"product_id": ALPHA_CARD,
                                                  "container_ref": "customer_funds_cash_container",
                                                  "opening_amount": 10.0}))
    assert_valid(ctx)
    assert product(ctx, ALPHA_CARD)["pipeline_role_bindings"]["value_container_balances"] == [
        {"container_ref": "customer_funds_cash_container", "opening_amount": 10.0, "currency": "USD"}]
    [fact] = ctx.money_facts
    assert fact["amount"] == "Issuer customer-funds cash"
    assert fact["payment_source"] == f"that cash container ('customer_funds_cash_container' of product '{ALPHA_CARD}')"

    ctx = run(example, ("set_container_opening", {"product_id": BANK_DEPOSITS,
                                                  "container_ref": "custodian_cash_container",
                                                  "opening_amount": 30000000.0, "currency": "USD"}))
    assert_valid(ctx)
    [fact] = ctx.money_facts
    assert fact["amount"] == "Custodian cash" and fact["opening_amount"]["at_least"] == 21630000.0


def test_the_custodian_cash_container_is_found_by_its_policy_not_its_name(fixture_world):
    ctx = run(fixture_world, ("set_container_opening", {"product_id": "prod_bank_deposits", "container_ref": "vault",
                                                        "opening_amount": 10015000.0}))
    assert_valid(ctx)
    assert [f["amount"] for f in ctx.money_facts] == ["Custodian cash"]
    err = refused(fixture_world, ("set_container_opening", {"product_id": "prod_bank_deposits",
                                                            "container_ref": "accounts", "opening_amount": 1.0}))
    assert err.reason == "not_allowed"


def test_set_container_opening_refusals(example, v0_world):
    base = {"product_id": ALPHA_CARD, "opening_amount": 10.0}
    err = refused(example, ("set_container_opening", {**base, "container_ref": "customer_funds_container"}))
    assert (err.reason, err.details["codes"]) == ("not_allowed", ["E_CONTEXT_CONTAINER_MISUSE"])
    err = refused(example, ("set_container_opening", {**base, "container_ref": "no_such_container"}))
    assert (err.reason, err.details["codes"]) == ("not_found", ["E_CONTAINER_REF_NOT_FOUND"])
    assert err.details["companion"] == "add_container"
    assert refused(example, ("set_container_opening", {**base, "product_id": "ghost", "container_ref": "c"})
                   ).reason == "not_found"
    assert refused(example, ("set_container_opening", {"product_id": ALPHA_CARD, "container_ref": "c"})
                   ).reason == "missing_argument"
    assert refused(example, ("set_container_opening", {**base, "container_ref": "c", "opening_amount": "ten"})
                   ).reason == "invalid_argument"
    # A product with no profile owns no container; a world with no money section has no default currency.
    product_id = v0_world["world"]["vendor_agents"][0]["products"][0]["product_id"]
    err = refused(v0_world, ("set_container_opening", {"product_id": product_id, "container_ref": "c",
                                                       "opening_amount": 1.0}))
    assert (err.reason, err.details["missing"]) == ("missing_money_fact", ["currency"])
    err = refused(v0_world, ("set_container_opening", {"product_id": product_id, "container_ref": "c",
                                                       "opening_amount": 1.0, "currency": "USD"}))
    assert (err.reason, err.details["companion"]) == ("missing_companion", "bind_pipeline_profile")
    # The loader, not the operation, judges the amount.
    ctx = run(example, ("set_container_opening", {**base, "container_ref": "customer_funds_cash_container",
                                                  "opening_amount": -1.0}))
    assert error_codes(ctx) == ["E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK"]


def test_clear_container_opening(example):
    ctx = run(example, ("clear_container_opening", {"product_id": ALPHA_CARD,
                                                    "container_ref": "customer_funds_cash_container"}))
    assert_valid(ctx)
    assert "value_container_balances" not in product(ctx, ALPHA_CARD)["pipeline_role_bindings"]
    assert ctx.money_facts == []
    assert refused(example, ("clear_container_opening", {"product_id": ACQUIRING, "container_ref": "c"})
                   ).reason == "not_found"
    assert refused(example, ("clear_container_opening", {"product_id": "ghost", "container_ref": "c"})
                   ).reason == "not_found"
    # Set and cleared in one batch: no row is left, so no amount is named and no check runs.
    ctx = run(example, ("set_container_opening", {"product_id": ACQUIRING, "container_ref": "c", "opening_amount": 1.0}),
              ("clear_container_opening", {"product_id": ACQUIRING, "container_ref": "c"}))
    assert_valid(ctx)
    assert ctx.money_facts == []


# ---------------------------------------------------------------------- claims


def test_set_product_claim(example):
    ctx = run(example, ("set_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "reserve",
                                              "custodian_role": "correspondent_product"}))
    assert_valid(ctx)
    assert product(ctx, ALPHA_CARD)["claims"][-1] == {"claim_ref": "reserve", "custodian_role": "correspondent_product"}
    assert refused(example, ("set_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "fees",
                                                   "custodian_role": "correspondent_product"})
                   ).reason == "nothing_to_change"
    err = refused(example, ("set_product_claim", {"product_id": ALPHA_CARD, "claim_ref": " ",
                                                  "custodian_role": "correspondent_product"}))
    assert (err.reason, err.details["codes"]) == ("invalid_argument", ["E_CLAIM_REF_INVALID"])
    assert refused(example, ("set_product_claim", {"product_id": "ghost", "claim_ref": "a",
                                                   "custodian_role": "b"})).reason == "not_found"
    # The role a claim names must be bound once the batch is done.
    claim = ("set_product_claim", {"product_id": ACQUIRING, "claim_ref": "float", "custodian_role": "house_bank"})
    err = refused(example, claim)
    assert (err.reason, err.details["companion"]) == ("missing_companion", "set_role_binding")
    assert err.details["codes"] == ["E_CLAIM_CUSTODIAN_INVALID"]
    ctx = run(example, claim, ("set_role_binding", {"product_id": ACQUIRING, "role": "house_bank",
                                                    "selector": {"product_id": BANK_DEPOSITS}}))
    assert_valid(ctx)
    assert product(ctx, ACQUIRING)["claims"] == [{"claim_ref": "float", "custodian_role": "house_bank"}]


def test_clear_product_claim_refuses_while_references_remain(example):
    args = {"product_id": ALPHA_CARD, "claim_ref": "settlement", "custodian_role": "correspondent_product"}
    err = refused(example, ("clear_product_claim", args))
    assert err.reason == "references_remain"
    assert [(r["kind"], r["path"]) for r in err.details["references"]] == [
        ("settlement_claim_ref",
         f"world.vendor_agents[{ALPHA}].products[{ALPHA_CARD}].settlement_claim_ref"),
        ("deposit_opening",
         f"world.vendor_agents[{BANK}].products[{BANK_DEPOSITS}].deposit_opening_balances[{ALPHA_CARD},settlement]"),
    ]
    # The refusal has the shape of every guided delete (spec 97 §Delete): the
    # target, the paths that can be used and, for the others, the reason.
    assert err.details["target"] == {
        "kind": "claim", "vendor_id": ALPHA, "product_id": ALPHA_CARD,
        "custodian_role": "correspondent_product", "claim_ref": "settlement"}
    assert err.details["choices"] == ["cancel", "remove_dependents"]
    assert sorted(err.details["unavailable"]) == ["cascade", "rebind"]
    assert all(isinstance(why, str) and why for why in err.details["unavailable"].values())
    assert err.details["also_deletes"] == []
    for reference in err.details["references"]:
        assert reference["target_kind"] == "claim" and reference["target"] == {
            k: v for k, v in err.details["target"].items() if k != "kind"}
        assert reference["description"] and reference["owner"]["kind"] == "product"
    own, opening = err.details["references"]
    assert own["owner"] == {"kind": "product", "vendor_id": ALPHA, "product_id": ALPHA_CARD}
    assert own["current"] == {"custodian_role": "correspondent_product", "claim_ref": "settlement"}
    assert opening["owner"] == {"kind": "product", "vendor_id": BANK, "product_id": BANK_DEPOSITS}
    assert opening["current"]["holder_id"] == ALPHA_CARD and opening["current"]["claim_ref"] == "settlement"
    # What the refusal carried before is still there.
    assert (err.details["kind"], err.details["id"], err.details["product_id"]) == ("claim", "settlement", ALPHA_CARD)
    assert err.details["codes"] == ["E_CLAIM_REF_INVALID"]
    assert opening["holder_id"] == ALPHA_CARD and opening["opening_amount"] == opening["current"]["opening_amount"]
    # Each path the refusal does not offer is not an on_reference of the operation.
    for path in err.details["unavailable"]:
        assert refused(example, ("clear_product_claim", {**args, "on_reference": path})).reason == "invalid_argument"

    ctx = run(example, ("clear_product_claim", {**args, "on_reference": "remove_dependents"}))
    card = product(ctx, ALPHA_CARD)
    assert card["claims"] == [{"claim_ref": "fees", "custodian_role": "correspondent_product"}]
    assert "settlement_claim_ref" not in card and "fee_claim_ref" in card
    assert not any(r["holder_id"] == ALPHA_CARD and r["claim_ref"] == "settlement"
                   for r in product(ctx, BANK_DEPOSITS)["deposit_opening_balances"])
    assert [(r["kind"], r["path"]) for r in ctx.removed] == [
        (r["kind"], r["path"]) for r in err.details["references"]]
    assert all(r["operation"] == "clear_product_claim" for r in ctx.removed)
    # The profile still pays its settlement demands from that claim: the loader says so.
    assert error_codes(ctx) == ["E_CLAIM_SOURCE_INVALID"]


def test_clear_product_claim_without_references(example):
    added = run(example, ("set_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "reserve",
                                                "custodian_role": "correspondent_product"}))
    ctx = run(added.doc, ("clear_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "reserve",
                                                  "custodian_role": "correspondent_product"}))
    assert_valid(ctx)
    assert product(ctx, ALPHA_CARD)["claims"] == product(example, ALPHA_CARD)["claims"]
    assert ctx.removed == []
    assert refused(example, ("clear_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "reserve",
                                                     "custodian_role": "correspondent_product"})).reason == "not_found"
    assert refused(example, ("clear_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "fees",
                                                     "custodian_role": "correspondent_product",
                                                     "on_reference": "cascade"})).reason == "invalid_argument"
    # The last claim of a product takes the key with it.
    one = run(example, ("set_role_binding", {"product_id": ACQUIRING, "role": "house_bank",
                                             "selector": {"product_id": BANK_DEPOSITS}}),
              ("set_product_claim", {"product_id": ACQUIRING, "claim_ref": "float", "custodian_role": "house_bank"}))
    gone = run(one.doc, ("clear_product_claim", {"product_id": ACQUIRING, "claim_ref": "float",
                                                 "custodian_role": "house_bank"}))
    assert "claims" not in product(gone, ACQUIRING)


@pytest.mark.parametrize("op,key,other", [
    ("set_settlement_claim_ref", "settlement_claim_ref", "fees"),
    ("set_fee_claim_ref", "fee_claim_ref", "settlement"),
])
def test_claim_refs_match_a_claim_of_the_product(example, op, key, other):
    ctx = run(example, (op, {"product_id": ALPHA_CARD, "custodian_role": "correspondent_product", "claim_ref": other}))
    assert_valid(ctx)
    assert product(ctx, ALPHA_CARD)[key] == {"custodian_role": "correspondent_product", "claim_ref": other}

    missing = (op, {"product_id": ALPHA_CARD, "custodian_role": "correspondent_product", "claim_ref": "reserve"})
    err = refused(example, missing)
    assert (err.reason, err.operation, err.index) == ("missing_companion", op, 0)
    assert err.details["companion"] == "set_product_claim"
    assert err.details["codes"] == ["E_CLAIM_REF_INVALID"]
    # The same batch may add the claim, before or after.
    ctx = run(example, missing, ("set_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "reserve",
                                                       "custodian_role": "correspondent_product"}))
    assert_valid(ctx)
    assert product(ctx, ALPHA_CARD)[key]["claim_ref"] == "reserve"

    cleared = run(example, (op, {"product_id": ALPHA_CARD, "clear": True}))
    assert key not in product(cleared, ALPHA_CARD)
    assert note_kinds(cleared) == ["claim_ref_required"]
    assert refused(cleared.doc, (op, {"product_id": ALPHA_CARD, "clear": True})).reason == "nothing_to_change"
    err = refused(example, (op, {"product_id": ALPHA_CARD, "claim_ref": "fees"}))
    assert (err.reason, err.details["missing"]) == ("missing_argument", ["custodian_role"])
    assert refused(example, (op, {"product_id": ALPHA_CARD, "clear": True, "claim_ref": "fees"})
                   ).reason == "invalid_argument"
    assert refused(example, (op, {"product_id": "ghost", "custodian_role": "a", "claim_ref": "b"})
                   ).reason == "not_found"


# ------------------------------------------------------------ deposit openings


def test_set_deposit_opening_names_the_claim(example):
    ctx = run(
        example,
        ("set_deposit_opening", {"product_id": BANK_DEPOSITS, "vendor_id": BANK, "holder_id": ALPHA_CARD,
                                 "claim_ref": "fees", "opening_amount": 20000.0}),
        ("set_container_opening", {"product_id": BANK_DEPOSITS, "container_ref": "custodian_cash_container",
                                   "opening_amount": 21635000.0}),
    )
    assert_valid(ctx)
    rows = product(ctx, BANK_DEPOSITS)["deposit_opening_balances"]
    assert {"holder_id": ALPHA_CARD, "claim_ref": "fees", "opening_amount": 20000.0, "currency": "USD"} in rows
    assert len(rows) == 5
    [fee] = facts(ctx, "Issuer fee claim")
    assert fee["operation"] == "set_deposit_opening"
    assert fee["holder"] == f"product '{ALPHA_CARD}' of vendor '{ALPHA}', claim_ref 'fees'"
    assert fee["opening_amount"] == {"amount": 20000.0, "currency": "USD"}
    assert f"deposit_opening_balances[holder_id={ALPHA_CARD}, claim_ref=fees].opening_amount" in fee["profile_and_field"]
    assert "fee_claim_ref" in fee["profile_and_field"]
    [cash] = facts(ctx, "Custodian cash")
    assert cash["opening_amount"]["at_least"] == 21635000.0

    # Without more cash behind it the loader reports the shortfall; the row is still written.
    short = run(example, ("set_deposit_opening", {"product_id": BANK_DEPOSITS, "holder_id": ALPHA_CARD,
                                                  "claim_ref": "settlement", "opening_amount": 10000001.0}))
    assert error_codes(short) == ["E_CUSTODIAN_CASH_SHORT"]
    assert [f["amount"] for f in short.money_facts] == ["Issuer settlement claim"]


def test_set_deposit_opening_for_a_pop(example):
    ctx = run(example, ("set_deposit_opening", {"product_id": BANK_DEPOSITS, "holder_id": POP,
                                                "claim_ref": "own_funds", "opening_amount": 1600000.0}))
    assert_valid(ctx)
    [fact] = ctx.money_facts
    assert fact["amount"] == "Pop bank claim"
    assert fact["holder"] == f"Pop '{POP}', claim_ref 'own_funds' (own_funds.claim_ref)"
    # (1 - cash_share) x opening_amount x pop_count = 0.8 x 200 x 10000.
    assert fact["opening_amount"] == {"amount": 1600000.0, "currency": "USD", "expected": pytest.approx(1600000.0)}
    assert "custodian cash behind that row" in fact["payment_source"]
    assert "claim first, then cash" in fact["runtime_resolution"]
    wrong = run(example, ("set_deposit_opening", {"product_id": BANK_DEPOSITS, "holder_id": POP,
                                                  "claim_ref": "own_funds", "opening_amount": 5.0}))
    assert error_codes(wrong) == ["E_POP_CLAIM_OPENING_INVALID"]


def test_set_deposit_opening_refusals(example, fixture_world):
    base = {"product_id": BANK_DEPOSITS, "holder_id": ALPHA_CARD, "claim_ref": "fees", "opening_amount": 1.0}
    err = refused(example, ("set_deposit_opening", {**base, "product_id": ALPHA_CARD}))
    assert (err.reason, err.details["codes"]) == ("not_allowed", ["E_DEPOSIT_OPENING_INVALID"])
    assert refused(example, ("set_deposit_opening", {**base, "product_id": "ghost"})).reason == "not_found"
    assert refused(example, ("set_deposit_opening", {k: v for k, v in base.items() if k != "opening_amount"})
                   ).reason == "missing_argument"
    # The holder must declare the claim at this custodian once the batch is done.
    err = refused(example, ("set_deposit_opening", {**base, "claim_ref": "reserve"}))
    assert (err.reason, err.details["companion"]) == ("missing_companion", "set_product_claim")
    assert err.details["codes"] == ["E_CLAIM_REF_INVALID"]
    ctx = run(example, ("set_deposit_opening", {**base, "claim_ref": "reserve", "opening_amount": 0.0}),
              ("set_product_claim", {"product_id": ALPHA_CARD, "claim_ref": "reserve",
                                     "custodian_role": "correspondent_product"}))
    assert_valid(ctx)
    assert [f["amount"] for f in ctx.money_facts] == ["Product claim"]
    err = refused(example, ("set_deposit_opening", {**base, "holder_id": "nobody"}))
    assert (err.reason, err.details["kind"]) == ("not_found", "claim holder")
    # A Pop that keeps cash only holds no claim at the bank of the fixture.
    err = refused(fixture_world, ("set_deposit_opening", {"product_id": "prod_bank_deposits", "holder_id": "pop_main",
                                                          "claim_ref": "own_funds", "opening_amount": 5.0}))
    assert (err.reason, err.details["companion"]) == ("missing_companion", "bind_pop_custodian")


def test_deposit_opening_needs_a_currency(example):
    world = copy.deepcopy(example)
    del world["money"]
    for row in product(world, BANK_DEPOSITS)["deposit_opening_balances"]:
        row.pop("currency")
    err = refused(world, ("set_deposit_opening", {"product_id": BANK_DEPOSITS, "holder_id": ALPHA_CARD,
                                                  "claim_ref": "fees", "opening_amount": 1.0}))
    assert (err.reason, err.details["missing"]) == ("missing_money_fact", ["currency"])


def test_clear_deposit_opening(example, fixture_world):
    args = {"product_id": BANK_DEPOSITS, "holder_id": ALPHA_CARD, "claim_ref": "fees"}
    ctx = run(example, ("clear_deposit_opening", args))
    assert_valid(ctx)
    assert len(product(ctx, BANK_DEPOSITS)["deposit_opening_balances"]) == 4
    assert refused(ctx.doc, ("clear_deposit_opening", args)).reason == "not_found"
    assert refused(example, ("clear_deposit_opening", {**args, "product_id": ACQUIRING})).reason == "not_found"
    assert refused(example, ("clear_deposit_opening", {**args, "product_id": "ghost"})).reason == "not_found"
    # A banked Pop's row is required by the loader; removing it is written and reported.
    ctx = run(example, ("clear_deposit_opening", {"product_id": BANK_DEPOSITS, "holder_id": POP,
                                                  "claim_ref": "own_funds"}))
    assert error_codes(ctx) == ["E_POP_CLAIM_OPENING_INVALID"]
    # A custodian keeps the key as a list when its last row goes.
    ctx = run(fixture_world,
              ("clear_deposit_opening", {"product_id": "prod_bank_deposits", "holder_id": "prod_prepaid_alpha",
                                         "claim_ref": "settlement"}),
              ("clear_deposit_opening", {"product_id": "prod_bank_deposits", "holder_id": "prod_prepaid_alpha",
                                         "claim_ref": "fees"}))
    assert_valid(ctx)
    assert product(ctx, "prod_bank_deposits")["deposit_opening_balances"] == []
    # On any other class the key itself is the error, so the last row takes it away.
    broken = copy.deepcopy(example)
    product(broken, ACQUIRING)["deposit_opening_balances"] = [
        {"holder_id": "x", "claim_ref": "y", "opening_amount": 1.0, "currency": "USD"}]
    ctx = run(broken, ("clear_deposit_opening", {"product_id": ACQUIRING, "holder_id": "x", "claim_ref": "y"}))
    assert "deposit_opening_balances" not in product(ctx, ACQUIRING)
    assert_valid(ctx)


# ---------------------------------------------------------------------- batches


def test_a_failed_operation_fails_the_whole_batch(example):
    err = refused(
        example,
        ("update_vendor", {"vendor_id": ALPHA, "vendor_label": "Changed"}),
        ("set_container_opening", {"product_id": SCHEME_ACCESS, "container_ref": "scheme_settlement_container",
                                   "opening_amount": 5.0}),
        ("clear_role_binding", {"product_id": ACQUIRING, "role": "no_such_role"}),
    )
    assert (err.reason, err.operation, err.index) == ("not_found", "clear_role_binding", 2)
    assert d.require_vendor(example, ALPHA)["vendor_label"] == "Vendor Alpha"


def test_a_check_after_the_batch_names_the_operation_that_asked_for_it(example):
    err = refused(
        example,
        ("update_vendor", {"vendor_id": ALPHA, "vendor_label": "Changed"}),
        ("set_container_opening", {"product_id": SCHEME_ACCESS, "container_ref": "no_such_container",
                                   "opening_amount": 5.0}),
        ("update_vendor", {"vendor_id": ALPHA, "operational": False}),
    )
    assert (err.reason, err.operation, err.index) == ("not_found", "set_container_opening", 1)


def test_operations_do_not_carry_ids_of_a_shipped_world():
    """No rule of the family names a party, a product or a container of a
    shipped world (CLAUDE.md, no hardcoding of world behavior)."""
    source = (ROOT / "engine/world_builder/editor/operations/world_ops.py").read_text(encoding="utf-8")
    shipped: set[str] = set()
    for relative in ("configs/prototype_v3_runtime_example.yaml", "tests/fixtures/v3_pipeline_full.yaml"):
        world = _load(relative)
        for vendor, item in d.iter_products(world):
            shipped |= {vendor["vendor_id"], item["product_id"]}
        shipped |= {pop["pop_id"] for pop in d.pops(world)}
        for profile in d.profiles(world):
            shipped.add(profile["pipeline_profile_id"])
            shipped |= {c["container_ref"] for c in profile.get("value_container_construction", [])}
            shipped |= {fee["fee_id"] for _, fee in d.iter_fees(profile)}
    # `customer_funds_cash_container` is a contract token of chapter 40 and is
    # imported from engine.config.models, never spelled in the module.
    assert "customer_funds_cash_container" in shipped and "vault" in shipped
    for name in sorted(shipped):
        assert not re.search(rf"""["']{re.escape(name)}["']""", source), name


# ------------------------------------------------------------- review findings


_GROCERY = {"geography": "domestic", "category": "grocery", "presence": "in_person"}
_CLAIM_END = {"custodian_role": "correspondent_product", "claim_ref": "settlement"}

# Finding nested-unknown-keys-written: (operation, arguments, the stray key).
NESTED_UNKNOWN_KEYS: list[tuple[str, dict[str, Any], str]] = [
    ("update_product", {"product_id": ALPHA_CARD,
                        "onboarding_friction": {"min": 0.1, "max": 0.2, "mean": 0.15}}, "mean"),
    ("update_product", {"product_id": ALPHA_CARD,
                        "transaction_friction": {"min": 0.1, "max": 0.2, "mode": 0.15}}, "mode"),
    ("update_product", {"product_id": CARD_CHANNEL, "served_needs": [{**_GROCERY, "share": 0.5}]}, "share"),
    ("update_product", {"product_id": CARD_CHANNEL,
                        "coding_table": {"default": {"mcc": "5999", "threeds_rate": 0.1,
                                                     "interchange": 0.02}}}, "interchange"),
    ("create_product", {**CHANNEL_PRODUCT,
                        "coding_table": {"default": {"mcc": "5999", "threeds_rate": 0.1},
                                         "grocery": {"mcc": "5411", "threeds_rate": 0.1, "fee": 1}}}, "fee"),
    ("create_vendor", {"vendor_id": "vendor_acquirer_two", "vendor_label": "Second Acquirer",
                       "product": {**SINK_PRODUCT, "onboarding_friction": {"min": 0, "max": 1, "avg": 0.5}}},
     "avg"),
    ("create_product", {**ISSUER_PRODUCT, "vendor_id": ALPHA, "value_container_balances": [
        {"container_ref": "customer_funds_cash_container", "opening_amount": 250.0, "amount": 1}]}, "amount"),
    ("create_product", {**ISSUER_PRODUCT, "vendor_id": ALPHA, "claims": [
        {"claim_ref": "settlement", "custodian_role": "correspondent_product", "opening_amount": 5}]},
     "opening_amount"),
    ("create_product", {**ISSUER_PRODUCT, "vendor_id": ALPHA,
                        "settlement_claim_ref": {**_CLAIM_END, "container_ref": "x"}}, "container_ref"),
    ("create_product", {**ISSUER_PRODUCT, "vendor_id": ALPHA,
                        "fee_claim_ref": {**_CLAIM_END, "container_ref": "x"}}, "container_ref"),
    ("create_product", {**ISSUER_PRODUCT, "vendor_id": ALPHA, "deposit_opening_balances": [
        {"holder_id": POP, "claim_ref": "deposit", "opening_amount": 1, "amount": 1}]}, "amount"),
    ("create_product", {**CHANNEL_PRODUCT, "entity_roles": {"partner": {"agent_id": SCHEME, "vendor_id": SCHEME}}},
     "vendor_id"),
    ("create_calendar", {"calendar_id": "cal_main", "holiday_sources": {"google": {}}}, "google"),
    ("create_calendar", {"calendar_id": "cal_main",
                         "holiday_sources": {"local_file": {"path": "x", "fmt": "y"}}}, "fmt"),
    ("create_calendar", {"calendar_id": "cal_main",
                         "holiday_sources": {"nager_date": {"country_code": "AE", "api_key": "k"}}}, "api_key"),
]


@pytest.mark.parametrize("name,args,stray", NESTED_UNKNOWN_KEYS,
                         ids=[f"{n}:{k}" for n, _, k in NESTED_UNKNOWN_KEYS])
def test_nested_unknown_keys_written_are_refused(example, name, args, stray):
    """A key a nested object does not have is refused like a misnamed
    top-level argument, not written into the draft for the loader to ignore."""
    err = refused(example, (name, args))
    assert err.reason == "unknown_argument", err.message
    assert err.details["unknown"] == [stray]
    assert stray in err.message


def test_nested_unknown_keys_written_declared_keys_still_apply(example):
    ctx = run(example,
              ("update_product", {"product_id": ALPHA_CARD, "onboarding_friction": {"min": 0.1, "max": 0.2}}),
              ("update_product", {"product_id": CARD_CHANNEL, "served_needs": [_GROCERY],
                                  "coding_table": {"default": {"mcc": "5999", "threeds_rate": 0.1},
                                                   "grocery": {"mcc": "5411", "threeds_rate": 0.2}}}),
              ("create_calendar", {"calendar_id": "cal_main", "holiday_sources": {
                  "local_file": {"enabled": True, "path": "configs/reference/calendar_local_example.yaml"},
                  "nager_date": {"enabled": False, "country_code": "AE", "types": ["Public"]}}}))
    assert product(ctx, CARD_CHANNEL)["coding_table"]["grocery"] == {"mcc": "5411", "threeds_rate": 0.2}
    assert_valid(ctx)


def test_nested_unknown_keys_written_every_fixed_shape_is_closed():
    """Every nested object of this family that declares its keys refuses the
    rest. The only other objects are the maps whose keys the author names, and
    each of those declares the shape of its values."""
    authored_maps = {
        ("create_product", "coding_table"), ("create_product", "entity_roles"),
        ("update_product", "coding_table"), ("clone_vendor", "product_id_map"),
        ("create_vendor", "product.coding_table"), ("create_vendor", "product.entity_roles"),
    }
    found: set[tuple[str, str]] = set()

    def walk(name: str, path: str, schema: Any) -> None:
        if not isinstance(schema, dict):
            return
        for option in schema.get("anyOf", ()):
            walk(name, path, option)
        if schema.get("type") == "object":
            each = schema.get("additionalProperties")
            if each is False:
                assert "properties" in schema, (name, path)
            else:
                assert isinstance(each, dict) and each, (name, path)
                found.add((name, path))
                walk(name, f"{path}.*", each)
            for key, sub in (schema.get("properties") or {}).items():
                walk(name, f"{path}.{key}", sub)
        walk(name, path, schema.get("items"))

    for name in ALL_OPS:
        for key, schema in registry.get_spec(name).params.items():
            walk(name, key, schema)
    assert found == authored_maps


def test_a_map_value_of_another_shape_is_refused(example):
    """A map whose keys the author names checks every value against its one
    shape: a misnamed key or a value of another type is refused, not written."""
    err = refused(example, ("create_product", {
        **CHANNEL_PRODUCT, "coding_table": {"default": {"mcc": "5411", "threeds_rate": 0, "rate": 1}}}))
    assert (err.reason, err.details["unknown"]) == ("unknown_argument", ["rate"])
    err = refused(example, ("create_product", {
        **CHANNEL_PRODUCT, "coding_table": {"default": {"mcc": "5411", "threeds_rate": 0},
                                            "grocery": {"mcc": "5411"}}}))
    assert (err.reason, err.details["missing"]) == ("invalid_argument", ["threeds_rate"])
    err = refused(example, ("clone_vendor", {
        "vendor_id": ALPHA, "new_vendor_id": "vendor_gamma", "product_id_map": {ALPHA_CARD: 7}}))
    assert (err.reason, err.details["argument"]) == ("invalid_argument", "product_id_map")
    err = refused(example, ("create_product", {
        **CHANNEL_PRODUCT, "entity_roles": {"self_agent": {"agent_id": MERCHANTS, "vendor_id": MERCHANTS}}}))
    assert (err.reason, err.details["unknown"]) == ("unknown_argument", ["vendor_id"])


# Finding empty-string-ids-accepted: (operation, arguments) that name a new id.
def _empty_id_cases(empty: str) -> list[tuple[str, dict[str, Any]]]:
    sink = {**SINK_PRODUCT, "product_id": "prod_new", "entity_roles": {"self_agent": {"agent_id": "vendor_new"}}}
    sink.pop("default_product_role")
    return [
        ("create_calendar", {"calendar_id": empty}),
        ("create_region", {"region_id": empty, "calendar_id": "cal_main"}),
        ("create_vendor", {"vendor_id": empty, "vendor_label": "V", "product": sink}),
        ("create_vendor", {"vendor_id": "vendor_new", "vendor_label": "V",
                           "product": {**sink, "product_id": empty}}),
        ("create_product", {**sink, "vendor_id": ACQUIRER, "product_id": empty}),
        ("create_product", {**sink, "vendor_id": ACQUIRER, "entity_roles": {empty: {"agent_id": ACQUIRER}}}),
        ("create_product", {**sink, "vendor_id": ACQUIRER,
                            "claims": [{"claim_ref": empty, "custodian_role": "correspondent_product"}]}),
        ("clone_vendor", {"vendor_id": ALPHA, "new_vendor_id": empty,
                          "product_id_map": {ALPHA_CARD: "prod_prepaid_gamma"}}),
        ("clone_vendor", {"vendor_id": ALPHA, "new_vendor_id": "vendor_gamma",
                          "product_id_map": {ALPHA_CARD: empty}}),
        ("clone_product", {"product_id": ACQUIRING, "new_product_id": empty}),
        ("set_role_binding", {"product_id": ACQUIRING, "role": empty, "selector": {"agent_id": SCHEME}}),
        ("set_product_claim", {"product_id": ALPHA_CARD, "claim_ref": empty,
                               "custodian_role": "correspondent_product"}),
    ]


@pytest.mark.parametrize("empty", ["", "   "], ids=["empty", "whitespace"])
@pytest.mark.parametrize("case", range(len(_empty_id_cases(""))))
def test_empty_string_ids_accepted_are_refused(example, empty, case):
    """An operation that creates an entity requires a stable id (spec 97
    §Operation catalog): an empty or whitespace-only string is not one."""
    name, args = _empty_id_cases(empty)[case]
    setup = [("create_calendar", {"calendar_id": "cal_main"})] if name == "create_region" else []
    err = refused(example, *setup, (name, args))
    assert err.reason == "invalid_argument", (name, err.reason, err.message)
    assert err.operation == name


def test_empty_string_ids_accepted_on_the_blank_template(blank):
    """The reproduction of the finding: a vendor, its first product and a
    calendar with an empty id on the blank template."""
    for name, args in (
            ("create_vendor", {"vendor_id": "", "vendor_label": "V", "product": {
                "product_id": "", "product_label": "P", "product_class": "RetailPayment-Card-Prepaid"}}),
            ("create_vendor", {"vendor_id": "v", "vendor_label": "V", "product": {
                "product_id": "", "product_label": "P", "product_class": "RetailPayment-Card-Prepaid"}}),
            ("create_calendar", {"calendar_id": ""})):
        err = refused(blank, (name, args))
        assert err.reason == "invalid_argument", name
        assert "must not be empty" in err.message


# ------------------------------------------------- renames later in the batch
#
# A deferred check and the money fact it names know the container and the
# claim holder by the id of the moment of the operation. A rename later in the
# batch rewrites the row; the check follows it through `OpContext.ids`.

ISSUER_PROFILE = "prepaid_card_pipeline"
CASH_REF, BALANCE_REF = "customer_funds_cash_container", "customer_funds_container"
ALPHA_ADDR = {"vendor_id": ALPHA, "product_id": ALPHA_CARD}
BANK_ADDR = {"vendor_id": BANK, "product_id": BANK_DEPOSITS}
RENAME_POP = ("rename_pop", {"pop_id": POP, "new_pop_id": "pop_x"})


def test_rename_in_batch_the_container_check_follows_a_renamed_container(example):
    scoped = ("set_container_opening", {**ALPHA_ADDR, "container_ref": BALANCE_REF, "opening_amount": 5})
    alone = refused(example, scoped)
    assert alone.reason == "not_allowed" and alone.details["codes"] == ["E_CONTEXT_CONTAINER_MISUSE"]
    renamed = refused(example, scoped, ("rename_container", {
        "pipeline_profile_id": ISSUER_PROFILE, "container_ref": BALANCE_REF, "new_container_ref": "balances"}))
    assert (renamed.reason, renamed.operation, renamed.index) == ("not_allowed", "set_container_opening", 0)
    assert renamed.details["container_ref"] == "balances"
    # The profile renamed as well, and the container twice.
    chained = refused(
        example, scoped,
        ("rename_container", {"pipeline_profile_id": ISSUER_PROFILE, "container_ref": BALANCE_REF,
                              "new_container_ref": "balances"}),
        ("rename_profile", {"pipeline_profile_id": ISSUER_PROFILE, "new_pipeline_profile_id": "issuer_x"}),
        ("rename_container", {"pipeline_profile_id": "issuer_x", "container_ref": "balances",
                              "new_container_ref": "balances_2"}))
    assert chained.details["container_ref"] == "balances_2"
    assert chained.details["pipeline_profile_id"] == "issuer_x"
    # A container of that reference in another profile is another container.
    other = refused(example, scoped, ("add_container", {
        "pipeline_profile_id": "acquiring_pipeline", "container_ref": BALANCE_REF, "path_pattern": "[X]"}),
        ("rename_container", {"pipeline_profile_id": "acquiring_pipeline", "container_ref": BALANCE_REF,
                              "new_container_ref": "elsewhere"}))
    assert other.details["container_ref"] == BALANCE_REF


def test_rename_in_batch_the_container_fact_names_the_final_ids(example):
    opening = ("set_container_opening", {**ALPHA_ADDR, "container_ref": CASH_REF, "opening_amount": 9000000})
    assert [f["container_ref"] for f in run(example, opening).money_facts] == [CASH_REF]
    ctx = run(
        example, opening,
        ("rename_container", {"pipeline_profile_id": ISSUER_PROFILE, "container_ref": CASH_REF,
                              "new_container_ref": "cash_x"}),
        ("rename_product", {"product_id": ALPHA_CARD, "new_product_id": "prod_x"}),
        ("rename_vendor", {"vendor_id": ALPHA, "new_vendor_id": "v_x"}))
    (fact,) = ctx.money_facts
    assert (fact["vendor_id"], fact["product_id"], fact["container_ref"]) == ("v_x", "prod_x", "cash_x")
    assert fact["holder"] == "product 'prod_x' of vendor 'v_x'"
    assert fact["opening_amount"]["amount"] == 9000000
    # The product deleted later: nothing is left to check or to name.
    ctx = run(example, opening, ("delete_vendor", {"vendor_id": ALPHA, "on_reference": "cascade"}))
    assert ctx.money_facts == [] or all(f.get("product_id") != ALPHA_CARD for f in ctx.money_facts)


def test_rename_in_batch_the_deposit_check_follows_a_renamed_holder(example):
    undeclared = ("set_deposit_opening", {**BANK_ADDR, "holder_id": POP, "claim_ref": "savings",
                                          "opening_amount": 5})
    alone = refused(example, undeclared)
    assert alone.reason == "missing_companion" and alone.details["holder_id"] == POP
    renamed = refused(example, undeclared, RENAME_POP,
                      ("rename_pop", {"pop_id": "pop_x", "new_pop_id": "pop_y"}))
    assert (renamed.reason, renamed.operation, renamed.index) == ("missing_companion", "set_deposit_opening", 0)
    assert renamed.details["holder_id"] == "pop_y" and "Pop 'pop_y'" in renamed.message

    undeclared = ("set_deposit_opening", {**BANK_ADDR, "holder_id": ALPHA_CARD, "claim_ref": "reserve",
                                          "opening_amount": 5})
    assert refused(example, undeclared).details["companion"] == "set_product_claim"
    renamed = refused(example, undeclared, ("rename_product", {"product_id": ALPHA_CARD,
                                                               "new_product_id": "prod_x"}))
    assert renamed.details["holder_id"] == "prod_x" and renamed.details["companion"] == "set_product_claim"


def test_rename_in_batch_the_deposit_fact_names_the_final_holder_and_custodian(example):
    row = d.require_product(example, BANK_DEPOSITS)[1]["deposit_opening_balances"]
    pop_amount = next(r for r in row if r["holder_id"] == POP)["opening_amount"]
    pop_row = ("set_deposit_opening", {**BANK_ADDR, "holder_id": POP, "claim_ref": "own_funds",
                                       "opening_amount": pop_amount})
    issuer_row = ("set_deposit_opening", {**BANK_ADDR, "holder_id": ALPHA_CARD, "claim_ref": "settlement",
                                          "opening_amount": 7})
    assert len(run(example, pop_row, issuer_row).money_facts) == 2
    ctx = run(example, pop_row, issuer_row, RENAME_POP,
              ("rename_product", {"product_id": ALPHA_CARD, "new_product_id": "prod_x"}),
              ("rename_product", {"product_id": BANK_DEPOSITS, "new_product_id": "bank_x"}))
    (claim,) = facts(ctx, "Pop bank claim")
    assert (claim["holder_id"], claim["product_id"]) == ("pop_x", "bank_x")
    assert claim["holder"].startswith("Pop 'pop_x'")
    (settlement,) = facts(ctx, "Issuer settlement claim")
    assert (settlement["holder_id"], settlement["product_id"]) == ("prod_x", "bank_x")
    assert settlement["holder"].startswith("product 'prod_x' of vendor")
    for old_id in (POP, ALPHA_CARD, BANK_DEPOSITS):
        assert old_id not in repr(ctx.money_facts)
    # The holder deleted later in the batch: the row went with it, nothing is named.
    ctx = run(example, pop_row, ("delete_pop", {"pop_id": POP, "on_reference": "cascade"}))
    assert facts(ctx, "Pop bank claim") == []


def test_rename_in_batch_a_copy_is_named_by_its_final_id(example):
    clone = ("clone_product", {**ALPHA_ADDR, "new_product_id": "prod_copy"})
    assert {f["product_id"] for f in run(example, clone).money_facts} == {"prod_copy"}
    ctx = run(example, clone, ("rename_product", {"product_id": "prod_copy", "new_product_id": "prod_copy_2"}),
              ("rename_vendor", {"vendor_id": ALPHA, "new_vendor_id": "v_x"}))
    assert ctx.money_facts and "prod_copy'" not in repr(ctx.money_facts)
    for fact in ctx.money_facts:
        assert (fact["vendor_id"], fact["product_id"]) == ("v_x", "prod_copy_2")
        assert fact["holder"] == "product 'prod_copy_2' of vendor 'v_x'"
    # A copy is not a rename: nothing about the source moved to the copy.
    assert d.find_product(ctx.doc, ALPHA_CARD, "v_x") is not None


# ------------------------------------- a draft section of another type
#
# The draft is whatever its text parses to. A reader passes over a section of
# another type; an operation that adds into one refuses and does not replace it.


def test_wrong_typed_section_read_the_issuer_cash_fact_passes_over_bad_product_links(example):
    """The reproduction: `world.pops[0].product_links` is a number, and the
    preview of an issuer cash opening names the amount all the same."""
    opening = ("set_container_opening", {**ALPHA_ADDR, "container_ref": CASH_REF, "opening_amount": 9000000})
    for wrong in (5, True, "x", {"a": 1}, [5, "x", None], None):
        doc = copy.deepcopy(example)
        d.require_pop(doc, POP)["product_links"] = wrong
        (fact,) = run(doc, opening).money_facts
        assert fact["amount"] == "Issuer customer-funds cash" and fact["opening_amount"]["at_least"] == 0.0


@pytest.mark.parametrize("wrong", [5, True, "x", {"a": 1}], ids=repr)
def test_wrong_typed_section_write_is_refused_not_replaced(example, wrong):
    bank = d.require_product(example, BANK_DEPOSITS)[1]
    bank["deposit_opening_balances"] = wrong
    err = refused(example, ("set_deposit_opening", {**BANK_ADDR, "holder_id": ALPHA_CARD,
                                                    "claim_ref": "settlement", "opening_amount": 7}))
    assert err.reason == "not_allowed" and err.details == {
        "path": f"world.vendor_agents[{BANK}].products[{BANK_DEPOSITS}].deposit_opening_balances",
        "expected": "list", "found": type(wrong).__name__}
    assert err.details["path"] in err.message

    d.require_product(example, ALPHA_CARD)[1]["claims"] = wrong
    err = refused(example, ("set_product_claim", {**ALPHA_ADDR, "claim_ref": "reserve",
                                                  "custodian_role": "correspondent_product"}))
    assert err.reason == "not_allowed"
    assert err.details["path"] == f"world.vendor_agents[{ALPHA}].products[{ALPHA_CARD}].claims"


def test_wrong_typed_section_an_absent_or_null_list_is_still_created(example):
    alpha = d.require_product(example, ALPHA_CARD)[1]
    for value in (None, "absent"):
        doc = copy.deepcopy(example)
        card = d.require_product(doc, ALPHA_CARD)[1]
        bank = d.require_product(doc, BANK_DEPOSITS)[1]
        for holder, key in ((card, "claims"), (bank, "deposit_opening_balances")):
            if value is None:
                holder[key] = None
            else:
                del holder[key]
        for key in ("settlement_claim_ref", "fee_claim_ref"):
            del card[key]
        ctx = run(doc,
                  ("set_product_claim", {**ALPHA_ADDR, "claim_ref": "reserve",
                                         "custodian_role": "correspondent_product"}),
                  ("set_deposit_opening", {**BANK_ADDR, "holder_id": ALPHA_CARD, "claim_ref": "reserve",
                                           "opening_amount": 7}))
        assert product(ctx, ALPHA_CARD)["claims"] == [
            {"claim_ref": "reserve", "custodian_role": "correspondent_product"}]
        assert [r["holder_id"] for r in product(ctx, BANK_DEPOSITS)["deposit_opening_balances"]] == [ALPHA_CARD]
    assert alpha["claims"]  # the fixture document itself was not touched


# ---------------------------------------- clone_vendor on ids that are not text


def _custodian_of(doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    for vendor in doc["world"]["vendor_agents"]:
        for prod in vendor["products"]:
            if "deposit_opening_balances" in prod:
                return vendor, prod
    raise AssertionError("the example world has a custodian with opening rows")


@pytest.mark.parametrize("holder", [{"x": 1}, ["a"]])
def test_clone_vendor_drops_an_opening_row_whose_holder_is_not_text(example, holder):
    """A draft may hold anything. An opening row whose holder is a mapping or
    a list is no holder copied with the vendor: the copy drops it, by name."""
    vendor, custodian = _custodian_of(example)
    custodian["deposit_opening_balances"][0]["holder_id"] = holder
    id_map = {p["product_id"]: f"copy_{i}" for i, p in enumerate(vendor["products"])}
    ctx = run(example, ("clone_vendor", {
        "vendor_id": vendor["vendor_id"], "new_vendor_id": "vendor_copy_x", "product_id_map": id_map}))
    assert "opening_rows_not_copied" in note_kinds(ctx)
    copy_of_custodian = product(ctx, id_map[custodian["product_id"]])
    assert all(isinstance(row.get("holder_id"), str)
               for row in copy_of_custodian.get("deposit_opening_balances", []))


@pytest.mark.parametrize("product_id", [{"x": 1}, ["a"]])
def test_clone_vendor_refuses_a_source_product_whose_id_is_not_text(example, product_id):
    vendor, custodian = _custodian_of(example)
    custodian["product_id"] = product_id
    id_map = {p["product_id"]: f"copy_{i}" for i, p in enumerate(vendor["products"])
              if isinstance(p["product_id"], str)}
    error = refused(example, ("clone_vendor", {
        "vendor_id": vendor["vendor_id"], "new_vendor_id": "vendor_copy_x", "product_id_map": id_map}))
    assert error.reason == "not_allowed" and "product_id is not text" in str(error)


# ------------------------------------------- clone_vendor of a vendor left empty


def _delete_last_product_then_copy_the_vendor(example) -> tuple[list[tuple[str, dict[str, Any]]], str]:
    (only,) = d.require_vendor(example, ACQUIRER)["products"]
    assert only["product_id"] == ACQUIRING
    return [
        ("delete_product", {"vendor_id": ACQUIRER, "product_id": ACQUIRING, "on_reference": "remove_dependents"}),
        ("clone_vendor", {"vendor_id": ACQUIRER, "new_vendor_id": "vendor_copy_x", "product_id_map": {}}),
    ], only["pipeline_profile_id"]


def test_clone_vendor_refuses_a_vendor_an_earlier_delete_of_the_batch_left_with_no_product(example):
    """A vendor keeps at least one product. The delete of a last product
    answers for its own vendor at the end of the batch; a copy made while
    that vendor is empty would be a second vendor with no product that
    nothing answers for. The copy is refused where it runs, whatever the
    batch does to the source afterwards."""
    emptied, profile_id = _delete_last_product_then_copy_the_vendor(example)
    endings = (
        ("delete_vendor", {"vendor_id": ACQUIRER, "on_reference": "cascade"}),
        ("create_product", {"vendor_id": ACQUIRER, "product_id": "prod_again", "product_label": "Again",
                            "product_class": "SinkProduct", "pipeline_profile_id": profile_id}),
    )
    for ending in endings:
        error = refused(example, *emptied, ending)
        assert (error.reason, error.index) == ("not_allowed", 1), ending[0]
        assert error.details["vendor_id"] == ACQUIRER
        assert error.details["codes"] == ["E_WORLD_MISSING_VENDOR"]
        assert "has no product" in str(error)
    # Each ending stands without the copy, so the copy is what is refused.
    for ending in endings:
        ctx = run(copy.deepcopy(example), emptied[0], ending)
        assert all(d.products_of(vendor) for vendor in d.vendors(ctx.doc)), ending[0]


def test_clone_vendor_copies_a_vendor_once_it_has_a_product_again(example):
    """The refusal is about the moment the copy runs: after the batch gives
    the vendor a product again, the same copy stands and no vendor is left
    without one."""
    (delete, clone), profile_id = _delete_last_product_then_copy_the_vendor(example)
    again = ("create_product", {"vendor_id": ACQUIRER, "product_id": "prod_again", "product_label": "Again",
                                "product_class": "SinkProduct", "pipeline_profile_id": profile_id})
    clone[1]["product_id_map"] = {"prod_again": "prod_again_copy"}
    ctx = run(example, delete, again, clone)
    assert [p["product_id"] for p in d.require_vendor(ctx.doc, "vendor_copy_x")["products"]] == ["prod_again_copy"]
    assert all(d.products_of(vendor) for vendor in d.vendors(ctx.doc))


def test_clone_vendor_refuses_a_draft_vendor_that_has_no_product(example):
    """A draft may hold a vendor with no product. It is not copied: the
    refusal names the vendor, and the document is left as it was."""
    d.require_vendor(example, ACQUIRER)["products"] = []
    error = refused(example, ("clone_vendor", {
        "vendor_id": ACQUIRER, "new_vendor_id": "vendor_copy_x", "product_id_map": {}}))
    assert error.reason == "not_allowed" and error.details["vendor_id"] == ACQUIRER


# ------------------------------------------------- mcc as the document holds it


def test_a_coding_table_read_from_the_document_is_sent_back_unchanged():
    """A document may hold `mcc` unquoted, and the loader reads it as text. The
    table read from such a draft is an argument as it stands: the entity pane
    edits `coding_table` as the whole table."""
    text = (ROOT / "configs/prototype_v3_runtime_example.yaml").read_text(encoding="utf-8")
    unquoted = re.sub(r'mcc: "(\d{4})"', r"mcc: \1", text)
    assert unquoted != text and validate_yaml_string(unquoted).valid
    doc = d.parse_yaml(unquoted)
    table = copy.deepcopy(product(doc, CARD_CHANNEL)["coding_table"])
    assert {type(entry["mcc"]) for entry in table.values()} == {int}

    same = run(doc, ("update_product", {"product_id": CARD_CHANNEL, "coding_table": copy.deepcopy(table)}))
    assert product(same, CARD_CHANNEL)["coding_table"] == table
    assert_valid(same)

    table["default"]["threeds_rate"] = 0.35
    ctx = run(doc, ("update_product", {"product_id": CARD_CHANNEL, "coding_table": copy.deepcopy(table)}))
    assert product(ctx, CARD_CHANNEL)["coding_table"] == table
    assert_valid(ctx)


def test_mcc_is_taken_as_text_or_as_an_integer_wherever_a_coding_table_is_an_argument(example):
    numbered = {"default": {"mcc": 5999, "threeds_rate": 0.1}, "grocery": {"mcc": "5411", "threeds_rate": 0.0}}
    channel = {**CHANNEL_PRODUCT, "coding_table": numbered}
    ctx = run(example, ("create_product", channel))
    assert product(ctx, CHANNEL_PRODUCT["product_id"])["coding_table"] == numbered
    assert_valid(ctx)
    first = {k: v for k, v in channel.items() if k != "vendor_id"}
    ctx = run(example, ("create_vendor", {"vendor_id": "vendor_shops", "vendor_label": "Shops", "product": first}))
    assert product(ctx, CHANNEL_PRODUCT["product_id"])["coding_table"] == numbered
    assert_valid(ctx)
    # The value is still the loader's to judge: one it rejects is written and reported.
    ctx = run(example, ("update_product", {
        "product_id": CARD_CHANNEL, "coding_table": {"default": {"mcc": 54, "threeds_rate": 0.1}}}))
    assert error_codes(ctx) == ["E_CHANNEL_NEEDS_INVALID"]
    # A value that is neither text nor a whole number is not an mcc.
    for wrong in (54.11, True, ["5411"], {"code": "5411"}):
        err = refused(example, ("update_product", {
            "product_id": CARD_CHANNEL, "coding_table": {"default": {"mcc": wrong, "threeds_rate": 0.1}}}))
        assert (err.reason, err.details["argument"]) == ("invalid_argument", "coding_table"), wrong


# ---------------------------------- an opening a kit applies, named by the kit


@pytest.fixture()
def probe_kit():
    """Register a kit for one test: its handler is the function the test gives."""
    name = "kit_probe_of_a_test"
    steps: list[Any] = []

    def handler(ctx: registry.OpContext, args: dict[str, Any]) -> None:
        for step in steps:
            step(ctx)

    registry.all_specs()
    registry._REGISTRY[name] = registry.OperationSpec(
        name=name, group="kits", summary="", params={}, required=(), companions=(), codes=(),
        handler=handler, kit=True)
    try:
        yield name, steps
    finally:
        del registry._REGISTRY[name]


def test_a_kit_says_which_row_of_the_money_table_an_opening_is(example, probe_kit):
    """A kit that knows what a container is for names the opening it applies;
    the primitive still names the amount once, with the kit's words."""
    name, steps = probe_kit
    opening = {"product_id": SCHEME_ACCESS, "vendor_id": SCHEME,
               "container_ref": "scheme_settlement_container", "opening_amount": 250.0}
    steps.append(lambda ctx: ctx.apply("set_container_opening", opening, money_fact={
        "amount": "Scheme settlement container", "given_as": "scheme.settlement_opening_amount",
        "runtime_resolution": "receives purchase settlement and pays net refunds"}))
    ctx = run(example, (name, {}))
    [fact] = ctx.money_facts
    assert fact["amount"] == "Scheme settlement container"
    assert fact["given_as"] == "scheme.settlement_opening_amount"
    assert fact["runtime_resolution"] == "receives purchase settlement and pays net refunds"
    # What the kit did not say is the primitive's.
    assert fact["operation"] == "set_container_opening" and fact["from_kit"] == name
    assert fact["opening_amount"] == {"amount": 250.0, "currency": "USD"}
    assert fact["holder"] == f"product '{SCHEME_ACCESS}' of vendor '{SCHEME}'"
    assert "fee and settlement_demand payments" in fact["payment_source"]
    # Without the kit's word the same opening is the row the primitive finds.
    assert [f["amount"] for f in run(example, ("set_container_opening", opening)).money_facts] == [
        "Path-sink or rail vault"]


def test_a_kit_names_an_opening_by_the_ids_of_the_end_of_the_batch(example, probe_kit):
    name, steps = probe_kit
    opening = {"product_id": SCHEME_ACCESS, "container_ref": "scheme_settlement_container",
               "opening_amount": 0}
    steps.append(lambda ctx: ctx.apply(
        "set_container_opening", opening,
        money_fact=lambda ids: {"amount": "Scheme settlement container",
                                "payment_source": f"the container of {ids.of('product', SCHEME_ACCESS)}"}))
    ctx = run(example, (name, {}),
              ("rename_product", {"product_id": SCHEME_ACCESS, "new_product_id": "prod_scheme_renamed"}))
    [fact] = ctx.money_facts
    assert fact["amount"] == "Scheme settlement container"
    assert fact["payment_source"] == "the container of prod_scheme_renamed"
    assert fact["product_id"] == "prod_scheme_renamed" and "prod_scheme_renamed" in fact["holder"]
    assert fact["opening_amount"] == {"amount": 0, "currency": "USD"}


def test_what_a_kit_says_holds_for_the_operation_it_applies_only(example, probe_kit):
    """The word of a caller is for the operation it applies: an operation
    applied further down, or after it, names its own row."""
    name, steps = probe_kit
    scheme = {"product_id": SCHEME_ACCESS, "container_ref": "scheme_settlement_container", "opening_amount": 1}
    claim = {**BANK_ADDR, "holder_id": ALPHA_CARD, "claim_ref": "settlement", "opening_amount": 7}
    seen: list[Any] = []

    def inner(ctx: registry.OpContext) -> None:
        seen.append(ctx.fact_named_by_caller)
        ctx.apply("set_container_opening", scheme)
        ctx.apply("set_deposit_opening", claim, money_fact={"amount": "Issuer settlement claim", "note": "kit"})

    steps.append(inner)
    registry._REGISTRY["kit_outer_probe_of_a_test"] = registry.OperationSpec(
        name="kit_outer_probe_of_a_test", group="kits", summary="", params={}, required=(),
        companions=(), codes=(), kit=True,
        handler=lambda ctx, args: ctx.apply(name, {}, money_fact={"amount": "Custodian cash"}))
    try:
        ctx = run(example, ("kit_outer_probe_of_a_test", {}))
    finally:
        del registry._REGISTRY["kit_outer_probe_of_a_test"]
    assert seen == [{"amount": "Custodian cash"}]
    assert sorted((f["amount"], f.get("note")) for f in ctx.money_facts) == [
        ("Issuer settlement claim", "kit"), ("Path-sink or rail vault", None)]
    assert ctx.fact_named_by_caller is None


# ------------------------------ an opening row is named once per batch
#
# Every operation that writes an opening row names it after the batch, with
# the amount the batch leaves. The preview names the row once: the first
# operation gives the fact and the others are listed in `also_written_by`.


def _written_by(fact: dict[str, Any]) -> list[tuple[Any, Any]]:
    return [(w["operation"], w["from_kit"]) for w in fact.get("also_written_by", [])]


def test_an_opening_container_row_written_twice_is_named_once_with_the_last_amount(example):
    first = ("set_container_opening", {**ALPHA_ADDR, "container_ref": CASH_REF, "opening_amount": 100})
    second = ("set_container_opening", {**ALPHA_ADDR, "container_ref": CASH_REF, "opening_amount": 9000000})
    # One write: the fact as it always was, with no list of other writers.
    (alone,) = run(example, second).money_facts
    assert "also_written_by" not in alone
    (fact,) = run(example, first, second).money_facts
    assert fact["amount"] == "Issuer customer-funds cash"
    assert fact["opening_amount"]["amount"] == 9000000
    assert (fact["operation"], fact["from_kit"]) == ("set_container_opening", None)
    assert fact["also_written_by"] == [{"operation": "set_container_opening", "from_kit": None}]
    assert {k: v for k, v in fact.items() if k != "also_written_by"} == alone
    # Three writes: two others, in the order they ran.
    (fact,) = run(example, first, second, first).money_facts
    assert fact["opening_amount"]["amount"] == 100 and len(fact["also_written_by"]) == 2
    # Another row of the same product, and the same container of another product, are other rows.
    beta = ("set_container_opening", {"product_id": "prod_prepaid_beta", "container_ref": CASH_REF,
                                      "opening_amount": 5})
    assert [(f["product_id"], _written_by(f)) for f in run(example, first, beta, second).money_facts] == [
        (ALPHA_CARD, [("set_container_opening", None)]), ("prod_prepaid_beta", [])]


def test_an_opening_claim_row_written_twice_is_named_once_per_amount_it_is(example):
    def row(amount: float) -> tuple[str, dict[str, Any]]:
        return ("set_deposit_opening", {**BANK_ADDR, "holder_id": ALPHA_CARD, "claim_ref": "settlement",
                                        "opening_amount": amount})

    (fact,) = run(example, row(1), row(7)).money_facts
    assert fact["amount"] == "Issuer settlement claim" and fact["opening_amount"]["amount"] == 7
    assert (fact["holder_id"], fact["claim_ref"]) == (ALPHA_CARD, "settlement")
    assert _written_by(fact) == [("set_deposit_opening", None)]
    # The other claim of the same holder is another row.
    fees = ("set_deposit_opening", {**BANK_ADDR, "holder_id": ALPHA_CARD, "claim_ref": "fees",
                                    "opening_amount": 3})
    ctx = run(example, row(1), fees, row(7))
    assert [(f["amount"], _written_by(f)) for f in ctx.money_facts] == [
        ("Issuer settlement claim", [("set_deposit_opening", None)]), ("Issuer fee claim", [])]
    # One row that is both the settlement claim and the fee claim of its holder
    # is two amounts of spec 97, each named once.
    doc = copy.deepcopy(example)
    d.require_product(doc, ALPHA_CARD)[1]["fee_claim_ref"] = dict(_CLAIM_END)
    ctx = run(doc, row(1), row(7))
    assert [(f["amount"], f["opening_amount"]["amount"], _written_by(f)) for f in ctx.money_facts] == [
        ("Issuer settlement claim", 7, [("set_deposit_opening", None)]),
        ("Issuer fee claim", 7, [("set_deposit_opening", None)])]


def test_a_row_a_kit_named_stands_whichever_operation_wrote_first(example, probe_kit):
    name, steps = probe_kit
    opening = {"product_id": SCHEME_ACCESS, "vendor_id": SCHEME,
               "container_ref": "scheme_settlement_container", "opening_amount": 250.0}
    plain = ("set_container_opening", {**opening, "opening_amount": 10.0})
    steps.append(lambda ctx: ctx.apply("set_container_opening", opening, money_fact={
        "amount": "Scheme settlement container", "given_as": "scheme.settlement_opening_amount"}))
    # The kit first: its row, and the later write beside it.
    (fact,) = run(example, (name, {}), plain).money_facts
    assert fact["amount"] == "Scheme settlement container" and fact["from_kit"] == name
    assert fact["opening_amount"] == {"amount": 10.0, "currency": "USD"}
    assert _written_by(fact) == [("set_container_opening", None)]
    # The kit last: its row stands in place of the one no caller named.
    (fact,) = run(example, plain, (name, {})).money_facts
    assert fact["amount"] == "Scheme settlement container" and fact["from_kit"] == name
    assert fact["given_as"] == "scheme.settlement_opening_amount"
    assert fact["opening_amount"] == {"amount": 250.0, "currency": "USD"}
    assert _written_by(fact) == [("set_container_opening", None)]
    # Between two writes no caller named: one row, the others in the order they ran.
    (fact,) = run(example, plain, (name, {}), plain).money_facts
    assert fact["amount"] == "Scheme settlement container"
    assert _written_by(fact) == [("set_container_opening", None), ("set_container_opening", None)]
    # Two kits that name it: the first one's row.
    steps.append(lambda ctx: ctx.apply("set_container_opening", opening, money_fact={"amount": "Second word"}))
    (fact,) = run(example, (name, {})).money_facts
    assert fact["amount"] == "Scheme settlement container"
    assert _written_by(fact) == [("set_container_opening", name)]


def test_the_row_of_a_copy_written_again_is_named_once(example):
    clone = ("clone_product", {**ALPHA_ADDR, "new_product_id": "prod_copy"})
    (copied,) = run(example, clone).money_facts
    assert copied["operation"] == "clone_product" and "also_written_by" not in copied
    again = ("set_container_opening", {"product_id": "prod_copy", "container_ref": CASH_REF,
                                       "opening_amount": 12})
    (fact,) = run(example, clone, again).money_facts
    assert (fact["product_id"], fact["operation"]) == ("prod_copy", "clone_product")
    assert fact["opening_amount"]["amount"] == 12
    assert _written_by(fact) == [("set_container_opening", None)]
    # The row of the source is another row.
    source = ("set_container_opening", {**ALPHA_ADDR, "container_ref": CASH_REF, "opening_amount": 4})
    assert sorted((f["product_id"], _written_by(f)) for f in run(example, clone, source).money_facts) == [
        ("prod_copy", []), (ALPHA_CARD, [])]


def test_a_row_written_and_then_renamed_or_cleared_is_named_by_what_the_batch_leaves(example):
    first = ("set_container_opening", {**ALPHA_ADDR, "container_ref": CASH_REF, "opening_amount": 100})
    second = ("set_container_opening", {**ALPHA_ADDR, "container_ref": CASH_REF, "opening_amount": 200})
    rename = ("rename_product", {"product_id": ALPHA_CARD, "new_product_id": "prod_x"})
    after = ("set_container_opening", {"product_id": "prod_x", "container_ref": CASH_REF, "opening_amount": 300})
    (fact,) = run(example, first, second, rename, after).money_facts
    assert fact["product_id"] == "prod_x" and fact["opening_amount"]["amount"] == 300
    assert len(fact["also_written_by"]) == 2 and ALPHA_CARD not in repr(fact)
    # Cleared after the writes: no row is left and none is named.
    clear = ("clear_container_opening", {**ALPHA_ADDR, "container_ref": CASH_REF})
    assert run(example, first, second, clear).money_facts == []
    # Cleared between two writes: the row the batch leaves is named once.
    (fact,) = run(example, first, clear, second).money_facts
    assert fact["opening_amount"]["amount"] == 200 and _written_by(fact) == [("set_container_opening", None)]


def test_opening_fact_keeps_one_fact_per_row_and_part():
    """The rule itself, on a context with no document."""
    ctx = registry.OpContext({}, [])
    told = dict(profile_and_field="f", holder="h", opening_amount=1, payment_source="s",
                runtime_resolution="r")
    row, other = {"container_ref": "a"}, {"container_ref": "a"}       # equal, and two rows
    first = ctx.opening_fact(row, "container", None, amount="A", operation="op_1", from_kit=None, **told)
    assert ctx.opening_fact(other, "container", None, amount="A", operation="op_2", from_kit=None, **told) is not first
    assert ctx.opening_fact(row, "other part", None, amount="B", operation="op_3", from_kit=None, **told) is not first
    assert len(ctx.money_facts) == 3 and all("also_written_by" not in f for f in ctx.money_facts)
    again = ctx.opening_fact(row, "container", None, amount="A2", operation="op_4", from_kit="kit_k", **told)
    assert again is first and first["amount"] == "A" and first["operation"] == "op_1"
    assert first["also_written_by"] == [{"operation": "op_4", "from_kit": "kit_k"}]
    # A caller's word: its keys replace the operation's, and its fact stands.
    named = ctx.opening_fact(row, "container", lambda ids: {"amount": "Named", "operation": "kit_k"},
                             amount="A3", operation="op_5", from_kit="kit_k", **told)
    assert named is first and ctx.money_facts[0] is first and len(ctx.money_facts) == 3
    assert (first["amount"], first["operation"], first["from_kit"]) == ("Named", "kit_k", "kit_k")
    assert first["also_written_by"] == [{"operation": "op_1", "from_kit": None},
                                        {"operation": "op_4", "from_kit": "kit_k"}]
    ctx.opening_fact(row, "container", {"amount": "Named again"}, amount="A4", operation="op_6",
                     from_kit=None, **told)
    assert first["amount"] == "Named" and first["also_written_by"][-1] == {"operation": "op_6", "from_kit": None}
    # A fact that is no opening row is never merged.
    ctx.money_fact(amount="A", **told)
    ctx.money_fact(amount="A", **told)
    assert len(ctx.money_facts) == 5


def test_a_whole_kit_world_built_in_one_batch_names_each_opening_row_once():
    """Three kits raise the custodian's cash and two the issuer's
    customer-funds cash. The preview names each of those rows once."""
    from tests.test_wb_kits import BANK, CARD, DIRECT_WORLD, PATH_WORLD, POP as READERS, RAIL

    def rows_of(ctx: registry.OpContext) -> list[tuple]:
        """The opening rows of the document the batch leaves, as their facts key them."""
        found = []
        for vendor in d.vendors(ctx.doc):
            for item in d.products_of(vendor):
                for row in d.container_openings(item):
                    found.append(("container", item["product_id"], row["container_ref"]))
                for row in item.get("deposit_opening_balances") or []:
                    found.append(("claim", item["product_id"], row["holder_id"], row["claim_ref"]))
        return sorted(found)

    def named(ctx: registry.OpContext) -> list[tuple]:
        keys = []
        for fact in ctx.money_facts:
            opening = fact["opening_amount"]
            if "container_ref" in fact and isinstance(opening, dict) and "amount" in opening:
                keys.append(("container", fact["product_id"], fact["container_ref"]))
            elif "holder_id" in fact and "claim_ref" in fact:
                keys.append(("claim", fact["product_id"], fact["holder_id"], fact["claim_ref"]))
        return sorted(keys)

    ctx = registry.run_batch(d.parse_yaml(BLANK_V3), list(DIRECT_WORLD))
    assert validate_yaml_string(d.dump_yaml(ctx.doc)).valid
    # Every opening row of the world, once.
    assert named(ctx) == rows_of(ctx) and len(set(rows_of(ctx))) == len(rows_of(ctx)) == 6
    (cash,) = facts(ctx, "Custodian cash")
    assert (cash["product_id"], cash["from_kit"]) == (BANK, "kit_custodian_bank")
    assert cash["opening_amount"] == {"amount": 126000.0, "currency": "USD", "at_least": 126000.0}
    assert _written_by(cash) == [("set_container_opening", "kit_prepaid_issuer"),
                                 ("set_container_opening", "kit_bank_pop")]
    (issuer_cash,) = facts(ctx, "Issuer customer-funds cash")
    assert (issuer_cash["product_id"], issuer_cash["from_kit"]) == (CARD, "kit_prepaid_issuer")
    assert issuer_cash["opening_amount"] == {"amount": 2000.0, "currency": "USD", "at_least": 2000.0}
    assert _written_by(issuer_cash) == [("set_container_opening", "kit_attach_instrument")]
    for amount, product_id in (("Path-sink or rail vault", RAIL), ("Issuer settlement claim", BANK),
                               ("Issuer fee claim", BANK), ("Pop bank claim", BANK)):
        (fact,) = facts(ctx, amount)
        assert fact["product_id"] == product_id and "also_written_by" not in fact
    assert facts(ctx, "Pop bank claim")[0]["holder_id"] == READERS
    # What each kit raised is still told apart: those facts are no opening rows.
    assert [(f["from_kit"], f["opening_amount"]["raised_by"]) for f in facts(ctx, "Backing cash top-up")] == [
        ("kit_prepaid_issuer", 51000.0), ("kit_bank_pop", 75000.0), ("kit_attach_instrument", 2000.0)]
    assert len(facts(ctx, "Pop cash")) == 2 and len(facts(ctx, "Load")) == 3
    # The preview of a session carries the same list.
    from engine.world_builder.editor.session import SessionStore
    body = SessionStore().open(yaml_text=BLANK_V3).preview(list(DIRECT_WORLD))
    assert body["money_facts"] == ctx.money_facts
    assert [f["amount"] for f in body["money_facts"]].count("Custodian cash") == 1

    # The four-party world writes each row once: nothing is merged, and the
    # scheme's container keeps the name its kit gave it.
    path = registry.run_batch(d.parse_yaml(BLANK_V3), list(PATH_WORLD))
    assert named(path) == rows_of(path) and len(rows_of(path)) == 7
    assert all("also_written_by" not in fact for fact in path.money_facts)
    assert len(facts(path, "Scheme settlement container")) == 1


def test_an_opening_a_kit_named_shows_the_amount_a_later_operation_of_the_batch_leaves():
    """A kit names its scheme container opening as it was given. When a later
    operation of the same batch writes that row again, the one fact names the
    amount the batch leaves, lists the later writer, and no longer says which
    kit argument gave the amount."""
    from tests.test_wb_kits import PATH_WORLD

    alone = registry.run_batch(d.parse_yaml(BLANK_V3), list(PATH_WORLD))
    (kit_fact,) = facts(alone, "Scheme settlement container")
    given = kit_fact["opening_amount"]
    assert given["given_as"] == "scheme.settlement_opening_amount"
    later = {"op": "set_container_opening", "args": {
        "product_id": kit_fact["product_id"], "vendor_id": kit_fact["vendor_id"],
        "container_ref": kit_fact["container_ref"], "opening_amount": given["amount"] + 77,
        "currency": given["currency"]}}

    ctx = registry.run_batch(d.parse_yaml(BLANK_V3), [*PATH_WORLD, later])
    (fact,) = facts(ctx, "Scheme settlement container")
    assert fact["opening_amount"] == {"amount": given["amount"] + 77, "currency": given["currency"]}
    assert _written_by(fact) == [("set_container_opening", None)]
    assert fact["from_kit"] == "kit_four_party_card_path"
    # The row of the document holds the amount the fact names.
    (row,) = [row for vendor in d.vendors(ctx.doc) for item in d.products_of(vendor)
              if item["product_id"] == fact["product_id"] for row in d.container_openings(item)
              if row["container_ref"] == fact["container_ref"]]
    assert row["opening_amount"] == fact["opening_amount"]["amount"]
    # The same amount written again changes nothing in what the kit said.
    same = {"op": "set_container_opening", "args": {**later["args"], "opening_amount": given["amount"]}}
    (unchanged,) = facts(registry.run_batch(d.parse_yaml(BLANK_V3), [*PATH_WORLD, same]),
                         "Scheme settlement container")
    assert unchanged["opening_amount"] == given


def test_an_opening_a_kit_named_shows_the_currency_a_later_operation_of_the_batch_leaves():
    """The same amount written again in another currency is another opening:
    the fact names the currency the row holds, with or without a new amount."""
    from tests.test_wb_kits import PATH_WORLD

    alone = registry.run_batch(d.parse_yaml(BLANK_V3), list(PATH_WORLD))
    (kit_fact,) = facts(alone, "Scheme settlement container")
    given = kit_fact["opening_amount"]
    other = "EUR" if given["currency"] != "EUR" else "USD"
    for amount in (given["amount"], given["amount"] + 77):
        later = {"op": "set_container_opening", "args": {
            "product_id": kit_fact["product_id"], "vendor_id": kit_fact["vendor_id"],
            "container_ref": kit_fact["container_ref"], "opening_amount": amount, "currency": other}}
        ctx = registry.run_batch(d.parse_yaml(BLANK_V3), [*PATH_WORLD, later])
        (fact,) = facts(ctx, "Scheme settlement container")
        (row,) = [row for vendor in d.vendors(ctx.doc) for item in d.products_of(vendor)
                  if item["product_id"] == fact["product_id"] for row in d.container_openings(item)
                  if row["container_ref"] == fact["container_ref"]]
        assert (row["opening_amount"], row["currency"]) == (amount, other)
        assert fact["opening_amount"] == {"amount": amount, "currency": other}
        assert _written_by(fact) == [("set_container_opening", None)]


def test_left_by_the_batch_is_the_named_opening_with_the_amount_the_row_holds():
    said = {"amount": 10, "currency": "USD", "given_as": "x.opening"}
    assert registry._left_by_the_batch({"amount": 10, "currency": "USD"}, said) is said
    assert registry._left_by_the_batch({"amount": 10.0, "currency": None}, said) is said
    assert registry._left_by_the_batch({"amount": 10, "currency": "EUR"}, said) == {"amount": 10, "currency": "EUR"}
    assert registry._left_by_the_batch({"amount": 25, "currency": "EUR"}, said) == {"amount": 25, "currency": "EUR"}
    assert registry._left_by_the_batch({"amount": 25, "currency": None}, said) == {"amount": 25, "currency": "USD"}
    # An amount that cannot be read as a number, or an opening that is no mapping, leaves the caller's word.
    for read in ({"amount": None}, {"amount": "12"}, {"amount": True}, None, 5):
        assert registry._left_by_the_batch(read, said) is said
    assert registry._left_by_the_batch({"amount": 3}, "as told") == "as told"
