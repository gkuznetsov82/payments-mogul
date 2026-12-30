"""World Builder editor: pricing operations and the read tools over a session
(handoff 98; spec 97 §Pricing, §Design assistant; spec 101 §Tools).

Covers:
- every pricing operation on configs/prototype_v3_runtime_example.yaml:
  applied and still accepted by the loader, or refused with a named reason
  (spec 97 acceptance criterion 2, for the pricing group);
- `set_fee_price` / `set_demand_price` never leave a contract without a driver;
- the world summary names every id of both shipped worlds and carries the
  opening amounts;
- `get_entity` for each kind, with ambiguous and missing lookups;
- `explain_diagnostic` on a session that has the error;
- the condition table has every code the loader can raise.

The ids used below are the ids of the documents the tests load.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from engine import yamlio
from engine.config.loader import load_config_from_string
from engine.world_builder.editor import diagnostic_help, registry, summary
from engine.world_builder.editor import document as d
from engine.world_builder.editor.errors import EditorError, OperationError
from engine.world_builder.editor.session import store
from engine.world_builder.validation import validate_yaml_string

REPO_ROOT = Path(__file__).parent.parent
DEFAULT_WORLD = REPO_ROOT / "configs" / "prototype_v3_runtime_example.yaml"
FIXTURE_WORLD = REPO_ROOT / "tests" / "fixtures" / "v3_pipeline_full.yaml"
V2_WORLD = REPO_ROOT / "configs" / "prototype_v2_foundations_example.yaml"

PRICING_OPERATIONS = (
    "set_fee_price", "set_demand_price", "set_fee_parties", "set_demand_parties",
    "set_demand_netting", "set_payment_terms", "set_non_payment_sequence",
)

# Profiles of the default world the pricing tests edit.
SCHEME = "scheme_access_pipeline"
PROCESSOR = "processor_services_pipeline"
RAIL = "funding_rail_pipeline"
ISSUER = "prepaid_card_pipeline"


# -------------------------------------------------------------------- helpers


@pytest.fixture(scope="module")
def default_doc() -> dict[str, Any]:
    return yamlio.load(DEFAULT_WORLD.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def fixture_doc() -> dict[str, Any]:
    return yamlio.load(FIXTURE_WORLD.read_text(encoding="utf-8"))


def apply(doc: dict[str, Any], op: str, **args: Any) -> registry.OpContext:
    return registry.run_batch(doc, [{"op": op, "args": args}])


def refused(doc: dict[str, Any], op: str, **args: Any) -> OperationError:
    with pytest.raises(OperationError) as info:
        apply(doc, op, **args)
    return info.value


def validate(ctx: registry.OpContext):
    return validate_yaml_string(d.dump_yaml(ctx.doc))


def assert_valid(ctx: registry.OpContext) -> None:
    report = validate(ctx)
    assert report.valid, [(e.code, e.message) for e in report.errors]


def fee_of(doc: dict[str, Any], profile_id: str, fee_id: str) -> dict[str, Any]:
    return d.require_fee(d.require_profile(doc, profile_id), fee_id)


def demand_of(doc: dict[str, Any], profile_id: str, demand_id: str) -> dict[str, Any]:
    return d.require_demand(d.require_profile(doc, profile_id), demand_id)


def pricing_note(ctx: registry.OpContext) -> dict[str, Any]:
    notes = [n for n in ctx.notes if n["kind"] == "pricing"]
    assert len(notes) == 1
    return notes[0]


# -------------------------------------------------------------------- catalog


def test_pricing_group_registers_exactly_the_spec_operations():
    names = sorted(s.name for s in registry.all_specs() if s.group == "pricing")
    assert names == sorted(PRICING_OPERATIONS)


@pytest.mark.parametrize("name", PRICING_OPERATIONS)
def test_pricing_operation_is_fully_declared(name: str):
    spec = registry.get_spec(name)
    assert spec is not None and not spec.kit
    assert spec.summary.strip()
    assert spec.codes, "an operation names the validation codes it is written to satisfy"
    assert "pipeline_profile_id" in spec.required
    for param, schema in spec.params.items():
        assert schema.get("description"), f"{name}.{param} has no description"
    for code in spec.codes:
        assert diagnostic_help.condition(code), f"{name} names unknown code {code}"


def test_set_fee_price_argument_names_are_the_agreed_ones():
    spec = registry.get_spec("set_fee_price")
    assert sorted(spec.params) == sorted(
        ["pipeline_profile_id", "fee_id", "count_cost", "amount_percentage", "formula_ref", "clear"])
    assert spec.required == ("pipeline_profile_id", "fee_id")
    assert spec.params["clear"]["items"]["enum"] == ["count_cost", "amount_percentage", "formula_ref"]


# -------------------------------------------------------------- set_fee_price


def test_set_fee_price_changes_drivers_and_world_stays_valid(default_doc):
    before = copy.deepcopy(default_doc)
    ctx = apply(default_doc, "set_fee_price", pipeline_profile_id=SCHEME,
                fee_id="fee_scheme_access", amount_percentage=0.002,
                count_cost={"amount": 0.02, "currency": "USD"})
    fee = fee_of(ctx.doc, SCHEME, "fee_scheme_access")
    assert fee["amount_percentage"] == 0.002
    assert fee["count_cost"] == {"amount": 0.02, "currency": "USD"}
    assert_valid(ctx)
    # The batch ran on a copy: the document given is unchanged.
    assert default_doc == before
    note = pricing_note(ctx)
    assert note["operation"] == "set_fee_price"
    assert note["fee_id"] == "fee_scheme_access" and note["pipeline_profile_id"] == SCHEME
    assert note["before"] == {"count_cost": {"amount": 0.01, "currency": "USD"},
                              "amount_percentage": 0.0015}
    assert note["after"] == {"count_cost": {"amount": 0.02, "currency": "USD"},
                             "amount_percentage": 0.002}
    assert sorted(note["changed"]) == ["amount_percentage", "count_cost"]
    # A price is not an opening amount: no money fact is named.
    assert ctx.money_facts == []


def test_set_fee_price_count_cost_keeps_the_currency_it_had(default_doc):
    ctx = apply(default_doc, "set_fee_price", pipeline_profile_id=PROCESSOR,
                fee_id="fee_processor_card_issue", count_cost={"amount": 0.75})
    assert fee_of(ctx.doc, PROCESSOR, "fee_processor_card_issue")["count_cost"] == {
        "amount": 0.75, "currency": "USD"}
    assert_valid(ctx)


def test_set_fee_price_new_count_cost_takes_the_default_currency(default_doc):
    # The cardholder fee has amount_percentage only.
    assert "count_cost" not in fee_of(default_doc, ISSUER, "fee_issuer_cardholder_2pct")
    ctx = apply(default_doc, "set_fee_price", pipeline_profile_id=ISSUER,
                fee_id="fee_issuer_cardholder_2pct", count_cost={"amount": 0.05})
    assert fee_of(ctx.doc, ISSUER, "fee_issuer_cardholder_2pct")["count_cost"] == {
        "amount": 0.05, "currency": default_doc["money"]["default_currency"]}
    assert_valid(ctx)


def test_set_fee_price_count_cost_without_any_currency_names_the_missing_fact(default_doc):
    doc = copy.deepcopy(default_doc)
    del doc["money"]
    err = refused(doc, "set_fee_price", pipeline_profile_id=ISSUER,
                  fee_id="fee_issuer_cardholder_2pct", count_cost={"amount": 0.05})
    assert err.reason == "missing_money_fact"
    assert err.details["missing"] == ["currency"]


def test_set_fee_price_leaving_no_driver_is_refused(default_doc):
    # fee_processor_card_issue is priced by count_cost alone.
    assert [k for k in ("count_cost", "amount_percentage", "formula_ref")
            if k in fee_of(default_doc, PROCESSOR, "fee_processor_card_issue")] == ["count_cost"]
    err = refused(default_doc, "set_fee_price", pipeline_profile_id=PROCESSOR,
                  fee_id="fee_processor_card_issue", clear=["count_cost"])
    assert err.reason == "missing_required_field"
    assert err.details["codes"] == ["E_FEE_DRIVER_MISSING"]
    assert err.details["missing"] == ["count_cost", "amount_percentage", "formula_ref"]
    assert err.operation == "set_fee_price" and err.index == 0


def test_set_fee_price_may_replace_one_driver_by_another(default_doc):
    ctx = apply(default_doc, "set_fee_price", pipeline_profile_id=PROCESSOR,
                fee_id="fee_processor_card_issue", clear=["count_cost"], amount_percentage=0.01)
    fee = fee_of(ctx.doc, PROCESSOR, "fee_processor_card_issue")
    assert "count_cost" not in fee and fee["amount_percentage"] == 0.01
    assert_valid(ctx)


def test_set_fee_price_formula_ref_is_written_as_a_plain_string(default_doc):
    ctx = apply(default_doc, "set_fee_price", pipeline_profile_id=SCHEME,
                fee_id="fee_scheme_access", formula_ref="some_formula_name")
    assert fee_of(ctx.doc, SCHEME, "fee_scheme_access")["formula_ref"] == "some_formula_name"
    assert_valid(ctx)


def test_set_fee_price_refusals(default_doc):
    assert refused(default_doc, "set_fee_price", pipeline_profile_id="no_such_profile",
                   fee_id="fee_scheme_access", amount_percentage=0.1).reason == "not_found"
    err = refused(default_doc, "set_fee_price", pipeline_profile_id=SCHEME,
                  fee_id="no_such_fee", amount_percentage=0.1)
    assert err.reason == "not_found" and err.details["id"] == "no_such_fee"
    assert refused(default_doc, "set_fee_price", pipeline_profile_id=SCHEME,
                   fee_id="fee_scheme_access").reason == "nothing_to_change"
    assert refused(default_doc, "set_fee_price", pipeline_profile_id=SCHEME,
                   fee_id="fee_scheme_access", amount_percentage=0.1,
                   clear=["amount_percentage"]).reason == "invalid_argument"
    assert refused(default_doc, "set_fee_price", pipeline_profile_id=SCHEME,
                   fee_id="fee_scheme_access", price=1).reason == "unknown_argument"
    assert refused(default_doc, "set_fee_price", fee_id="fee_scheme_access",
                   amount_percentage=0.1).reason == "missing_argument"
    assert refused(default_doc, "set_fee_price", pipeline_profile_id=SCHEME,
                   fee_id="fee_scheme_access", clear=["trigger_ids"]).reason == "invalid_argument"


# ----------------------------------------------------------- set_demand_price


def test_set_demand_price_changes_driver_and_world_stays_valid(default_doc):
    ctx = apply(default_doc, "set_demand_price", pipeline_profile_id=SCHEME,
                settlement_demand_id="sd_scheme_purchase_clearing", amount_percentage=0.99)
    assert demand_of(ctx.doc, SCHEME, "sd_scheme_purchase_clearing")["amount_percentage"] == 0.99
    assert_valid(ctx)
    note = pricing_note(ctx)
    assert note["settlement_demand_id"] == "sd_scheme_purchase_clearing"
    assert note["before"] == {"amount_percentage": 1.0}
    assert note["after"] == {"amount_percentage": 0.99}


def test_set_demand_price_leaving_no_driver_is_refused(default_doc):
    err = refused(default_doc, "set_demand_price", pipeline_profile_id=SCHEME,
                  settlement_demand_id="sd_scheme_purchase_clearing", clear=["amount_percentage"])
    assert err.reason == "missing_required_field"
    assert err.details["codes"] == ["E_SETTLEMENT_DEMAND_DRIVER_MISSING"]


def test_set_demand_price_unknown_demand_is_refused(default_doc):
    assert refused(default_doc, "set_demand_price", pipeline_profile_id=SCHEME,
                   settlement_demand_id="sd_nope", amount_percentage=1.0).reason == "not_found"


# -------------------------------------------------------------------- parties


def test_set_fee_parties_changes_and_clears(default_doc):
    ctx = apply(default_doc, "set_fee_parties", pipeline_profile_id=SCHEME,
                fee_id="fee_scheme_access", payer_role="ctx.upstream",
                clear=["beneficiary_product_role"])
    fee = fee_of(ctx.doc, SCHEME, "fee_scheme_access")
    assert fee["payer_role"] == "ctx.upstream"
    assert "beneficiary_product_role" not in fee
    assert fee["beneficiary_role"] == "self_agent"
    assert_valid(ctx)
    note = pricing_note(ctx)
    assert note["before"]["payer_role"] == "ctx.instrument"
    assert note["after"] == {"beneficiary_role": "self_agent", "payer_role": "ctx.upstream"}


def test_set_fee_parties_refusals(default_doc):
    assert refused(default_doc, "set_fee_parties", pipeline_profile_id=SCHEME,
                   fee_id="fee_scheme_access").reason == "nothing_to_change"
    # beneficiary_role is required on a fee: it is not among the clearable fields.
    assert refused(default_doc, "set_fee_parties", pipeline_profile_id=SCHEME,
                   fee_id="fee_scheme_access", clear=["beneficiary_role"]).reason == "invalid_argument"
    assert refused(default_doc, "set_fee_parties", pipeline_profile_id=SCHEME,
                   fee_id="fee_scheme_access", payer_role=" ").reason == "invalid_argument"
    assert refused(default_doc, "set_fee_parties", pipeline_profile_id=SCHEME,
                   fee_id="fee_missing", payer_role="ctx.instrument").reason == "not_found"


def test_set_fee_parties_writes_what_the_loader_then_rejects(default_doc):
    """A role nobody binds is written (a draft may be invalid); the loader,
    not the operation, reports it."""
    ctx = apply(default_doc, "set_fee_parties", pipeline_profile_id=SCHEME,
                fee_id="fee_scheme_access", beneficiary_role="role_nobody_binds")
    report = validate(ctx)
    assert not report.valid
    assert report.errors[0].code.startswith("E_")


def test_set_demand_parties_changes_and_world_stays_valid(default_doc):
    ctx = apply(default_doc, "set_demand_parties", pipeline_profile_id=ISSUER,
                settlement_demand_id="sd_load_rail_to_issuer",
                debtor_role="ctx.instrument.funding_rail_product")
    demand = demand_of(ctx.doc, ISSUER, "sd_load_rail_to_issuer")
    assert demand["debtor_role"] == "ctx.instrument.funding_rail_product"
    assert demand["creditor_role"] == "self_agent"
    assert_valid(ctx)
    assert pricing_note(ctx)["changed"] == ["debtor_role"]


def test_set_demand_parties_leaves_cross_entity_rules_to_the_loader(default_doc):
    """The default world banks its Pop, so the load demand's debtor must stay
    the load payer. The operation writes the change; the loader names the code."""
    ctx = apply(default_doc, "set_demand_parties", pipeline_profile_id=RAIL,
                settlement_demand_id="sd_load_pop_to_rail", debtor_role="ctx.pop")
    report = validate(ctx)
    assert [e.code for e in report.errors] == ["E_POP_SETTLEMENT_INVALID"]
    assert "E_POP_SETTLEMENT_INVALID" in registry.get_spec("set_demand_parties").codes


def test_set_demand_parties_refusals(default_doc):
    assert refused(default_doc, "set_demand_parties", pipeline_profile_id=RAIL,
                   settlement_demand_id="sd_load_pop_to_rail").reason == "nothing_to_change"
    assert refused(default_doc, "set_demand_parties", pipeline_profile_id=RAIL,
                   settlement_demand_id="sd_unknown", debtor_role="ctx.pop").reason == "not_found"
    assert refused(default_doc, "set_demand_parties", pipeline_profile_id=RAIL,
                   settlement_demand_id="sd_load_pop_to_rail", creditor_role="").reason == "invalid_argument"


def test_set_demand_netting(default_doc):
    assert "netting" not in demand_of(default_doc, SCHEME, "sd_scheme_purchase_clearing")
    ctx = apply(default_doc, "set_demand_netting", pipeline_profile_id=SCHEME,
                settlement_demand_id="sd_scheme_purchase_clearing", netting=False)
    assert demand_of(ctx.doc, SCHEME, "sd_scheme_purchase_clearing")["netting"] is False
    assert_valid(ctx)
    note = pricing_note(ctx)
    assert note["before"] == {} and note["after"] == {"netting": False}

    back = apply(ctx.doc, "set_demand_netting", pipeline_profile_id=SCHEME,
                 settlement_demand_id="sd_scheme_purchase_clearing", netting=True)
    assert demand_of(back.doc, SCHEME, "sd_scheme_purchase_clearing")["netting"] is True
    assert_valid(back)


def test_set_demand_netting_refusals(default_doc):
    assert refused(default_doc, "set_demand_netting", pipeline_profile_id=SCHEME,
                   settlement_demand_id="sd_scheme_purchase_clearing").reason == "missing_argument"
    assert refused(default_doc, "set_demand_netting", pipeline_profile_id=SCHEME,
                   settlement_demand_id="sd_scheme_purchase_clearing",
                   netting="no").reason == "invalid_argument"
    assert refused(default_doc, "set_demand_netting", pipeline_profile_id=SCHEME,
                   settlement_demand_id="sd_none", netting=True).reason == "not_found"


# -------------------------------------------------------------- payment terms


def test_set_payment_terms_on_a_fee(default_doc):
    ctx = apply(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                fee_id="fee_scheme_access",
                invoice_issue_date_policy="next_month_day_plus_x", invoice_issue_date_offset_days=1,
                payment_due_date_policy="next_month_day_plus_x", payment_due_date_offset_days=10,
                settlement_value_date_policy="next_month_day_plus_x",
                settlement_value_date_offset_days=10,
                settlement_trigger_event="invoice_transaction_event")
    fee = fee_of(ctx.doc, SCHEME, "fee_scheme_access")
    assert fee["invoice_issue_date_offset_days"] == 1
    assert fee["payment_due_date_offset_days"] == 10
    assert fee["settlement_value_date_offset_days"] == 10
    assert_valid(ctx)
    assert sorted(pricing_note(ctx)["changed"]) == [
        "invoice_issue_date_offset_days", "payment_due_date_offset_days",
        "settlement_value_date_offset_days"]


def test_set_payment_terms_same_day_may_drop_its_offset(default_doc):
    ctx = apply(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                fee_id="fee_scheme_access", payment_due_date_policy="same_day",
                clear=["payment_due_date_offset_days"])
    fee = fee_of(ctx.doc, SCHEME, "fee_scheme_access")
    assert fee["payment_due_date_policy"] == "same_day"
    assert "payment_due_date_offset_days" not in fee
    assert_valid(ctx)


def test_set_payment_terms_plus_x_needs_its_offset(default_doc):
    err = refused(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                  fee_id="fee_scheme_access", clear=["payment_due_date_offset_days"])
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == ["payment_due_date_offset_days"]
    assert err.details["codes"] == ["E_VALUE_DATE_OFFSET_REQUIRED"]

    # A demand of the default world is due by a same_day policy with no need
    # of an offset; switching to plus_x without one is refused the same way.
    doc = copy.deepcopy(default_doc)
    del demand_of(doc, RAIL, "sd_load_pop_to_rail")["payment_due_date_offset_days"]
    err = refused(doc, "set_payment_terms", pipeline_profile_id=RAIL,
                  settlement_demand_id="sd_load_pop_to_rail",
                  payment_due_date_policy="next_day_plus_x")
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == ["payment_due_date_offset_days"]


def test_set_payment_terms_on_a_demand(default_doc):
    ctx = apply(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                settlement_demand_id="sd_scheme_purchase_clearing",
                payment_due_date_policy="next_day_plus_x", payment_due_date_offset_days=1)
    demand = demand_of(ctx.doc, SCHEME, "sd_scheme_purchase_clearing")
    assert demand["payment_due_date_policy"] == "next_day_plus_x"
    assert demand["payment_due_date_offset_days"] == 1
    assert_valid(ctx)


@pytest.mark.parametrize("field,value", [
    ("settlement_value_date_policy", "same_day"),
    ("settlement_value_date_offset_days", 2),
    ("settlement_trigger_event", "invoice_transaction_event"),
])
def test_set_payment_terms_demand_has_no_settlement_date_fields(default_doc, field, value):
    err = refused(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                  settlement_demand_id="sd_scheme_purchase_clearing", **{field: value})
    assert err.reason == "not_allowed"
    assert err.details["fields"] == [field]


def test_set_payment_terms_refusals(default_doc):
    # Neither a fee nor a demand, then both.
    assert refused(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                   payment_due_date_policy="same_day").reason == "missing_argument"
    assert refused(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                   fee_id="fee_scheme_access", settlement_demand_id="sd_scheme_purchase_clearing",
                   payment_due_date_policy="same_day").reason == "invalid_argument"
    assert refused(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                   fee_id="fee_scheme_access").reason == "nothing_to_change"
    assert refused(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                   fee_id="fee_scheme_access",
                   payment_due_date_policy="whenever").reason == "invalid_argument"
    assert refused(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                   fee_id="fee_unknown", payment_due_date_policy="same_day").reason == "not_found"
    # Both date policies are required on a demand.
    err = refused(default_doc, "set_payment_terms", pipeline_profile_id=SCHEME,
                  settlement_demand_id="sd_scheme_purchase_clearing",
                  clear=["invoice_issue_date_policy"])
    assert err.reason == "not_allowed"


# ------------------------------------------------------- non-payment sequence


SEQUENCE = [
    {"event_type": "warning", "date_policy": "same_day", "text": "Payment is late."},
    {"event_type": "penalty", "date_policy": "next_day_plus_x", "date_offset_days": 3,
     "text": "A late charge applies.", "penalty_fee_id": "fee_test_late_charge",
     "fixed_amount": {"amount": 25.0, "currency": "USD"}},
    {"event_type": "disable_tx", "date_policy": "next_working_day_plus_x",
     "date_offset_days": 10, "text": "Processing stops.", "overdue_amount": 100.0},
]


def test_set_non_payment_sequence_adds_a_sequence_to_a_fee(default_doc):
    assert "non_payment_sequence" not in fee_of(default_doc, RAIL, "fee_funding_rail_load")
    ctx = apply(default_doc, "set_non_payment_sequence", pipeline_profile_id=RAIL,
                fee_id="fee_funding_rail_load", steps=SEQUENCE)
    assert fee_of(ctx.doc, RAIL, "fee_funding_rail_load")["non_payment_sequence"] == SEQUENCE
    assert_valid(ctx)
    note = pricing_note(ctx)
    assert note["before"] == {"non_payment_sequence": None}
    assert note["after"] == {"non_payment_sequence": SEQUENCE}
    assert "not set -> 3 step(s)" in note["message"]


def test_set_non_payment_sequence_replaces_the_whole_sequence_on_a_demand(default_doc):
    old = demand_of(default_doc, SCHEME, "sd_scheme_purchase_clearing")["non_payment_sequence"]
    assert len(old) > 1
    ctx = apply(default_doc, "set_non_payment_sequence", pipeline_profile_id=SCHEME,
                settlement_demand_id="sd_scheme_purchase_clearing", steps=SEQUENCE[:1])
    assert demand_of(ctx.doc, SCHEME, "sd_scheme_purchase_clearing")[
        "non_payment_sequence"] == SEQUENCE[:1]
    assert_valid(ctx)


@pytest.mark.parametrize("args", [{"remove": True}, {"steps": []}])
def test_set_non_payment_sequence_removes_the_default_worlds_terms(default_doc, args):
    """The shipped late-payment terms are ordinary authored sequences: the
    editor removes them like any other."""
    assert fee_of(default_doc, SCHEME, "fee_scheme_access")["non_payment_sequence"]
    ctx = apply(default_doc, "set_non_payment_sequence", pipeline_profile_id=SCHEME,
                fee_id="fee_scheme_access", **args)
    assert "non_payment_sequence" not in fee_of(ctx.doc, SCHEME, "fee_scheme_access")
    assert_valid(ctx)


def test_set_non_payment_sequence_round_trips_the_shipped_sequence(default_doc):
    """What the default world authors can be written back through the
    operation unchanged: nothing about those terms is special-cased."""
    shipped = fee_of(default_doc, PROCESSOR, "fee_processor_services")["non_payment_sequence"]
    removed = apply(default_doc, "set_non_payment_sequence", pipeline_profile_id=PROCESSOR,
                    fee_id="fee_processor_services", remove=True)
    restored = apply(removed.doc, "set_non_payment_sequence", pipeline_profile_id=PROCESSOR,
                     fee_id="fee_processor_services", steps=copy.deepcopy(shipped))
    assert restored.doc == default_doc
    assert_valid(restored)


def test_set_non_payment_sequence_refusals(default_doc):
    base = {"pipeline_profile_id": RAIL, "fee_id": "fee_funding_rail_load"}
    assert refused(default_doc, "set_non_payment_sequence", **base).reason == "nothing_to_change"
    assert refused(default_doc, "set_non_payment_sequence", **base, steps=SEQUENCE,
                   remove=True).reason == "invalid_argument"
    # A penalty id that is already a fee id of the profile.
    clash = [dict(SEQUENCE[1], penalty_fee_id="fee_funding_rail_withdraw")]
    err = refused(default_doc, "set_non_payment_sequence", **base, steps=clash)
    assert err.reason == "id_in_use"
    assert err.details["codes"] == ["E_NON_PAYMENT_PENALTY_ID_INVALID"]
    # ... or a settlement demand id of the profile.
    clash = [dict(SEQUENCE[1], penalty_fee_id="sd_load_pop_to_rail")]
    assert refused(default_doc, "set_non_payment_sequence", **base, steps=clash).reason == "id_in_use"
    # A misnamed step field is told, not dropped.
    err = refused(default_doc, "set_non_payment_sequence", **base,
                  steps=[dict(SEQUENCE[0], colour="red")])
    assert err.reason == "unknown_argument" and err.details["unknown"] == ["colour"]
    # A step without its required fields, or with an unknown event type.
    assert refused(default_doc, "set_non_payment_sequence", **base,
                   steps=[{"event_type": "warning", "date_policy": "same_day"}]
                   ).reason == "invalid_argument"
    assert refused(default_doc, "set_non_payment_sequence", **base,
                   steps=[dict(SEQUENCE[0], event_type="shout")]).reason == "invalid_argument"
    assert refused(default_doc, "set_non_payment_sequence", pipeline_profile_id=RAIL,
                   steps=SEQUENCE).reason == "missing_argument"
    assert refused(default_doc, "set_non_payment_sequence", pipeline_profile_id=RAIL,
                   fee_id="fee_nope", steps=SEQUENCE).reason == "not_found"


# Finding nested-unknown-keys-written: (operation, arguments, the stray key).
_COST = {"amount": 1, "currency": "USD", "per": "txn"}
NESTED_UNKNOWN_KEYS: list[tuple[str, dict[str, Any], str]] = [
    ("set_fee_price", {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access", "count_cost": _COST}, "per"),
    ("set_demand_price", {"pipeline_profile_id": SCHEME, "settlement_demand_id": "sd_scheme_purchase_clearing",
                          "count_cost": _COST}, "per"),
    ("set_non_payment_sequence", {"pipeline_profile_id": RAIL, "fee_id": "fee_funding_rail_load", "steps": [
        dict(SEQUENCE[1], fixed_amount={"amount": 25.0, "currency": "USD", "per": "day"})]}, "per"),
    ("set_non_payment_sequence", {"pipeline_profile_id": RAIL, "fee_id": "fee_funding_rail_load", "steps": [
        dict(SEQUENCE[2], overdue_amount={"amount": 100.0, "currency": "USD", "floor": 0})]}, "floor"),
    ("set_non_payment_sequence", {"pipeline_profile_id": RAIL, "fee_id": "fee_funding_rail_load", "steps": [
        dict(SEQUENCE[0], severity="high")]}, "severity"),
]


@pytest.mark.parametrize("name,args,stray", NESTED_UNKNOWN_KEYS,
                         ids=[f"{n}:{k}" for n, _, k in NESTED_UNKNOWN_KEYS])
def test_nested_unknown_keys_written_are_refused(default_doc, name, args, stray):
    """A key a count_cost, a fixed amount, a threshold or a step does not have
    is refused: it is neither dropped without a word nor written for the loader
    to ignore."""
    before = copy.deepcopy(default_doc)
    err = refused(default_doc, name, **args)
    assert err.reason == "unknown_argument", err.message
    assert err.details["unknown"] == [stray]
    assert default_doc == before


def test_nested_unknown_keys_written_every_fixed_shape_is_closed():
    def walk(name: str, path: str, schema: Any) -> None:
        if not isinstance(schema, dict):
            return
        for option in schema.get("anyOf", ()):
            walk(name, path, option)
        if schema.get("type") == "object":
            assert schema.get("additionalProperties") is False, (name, path)
            for key, sub in schema["properties"].items():
                walk(name, f"{path}.{key}", sub)
        walk(name, path, schema.get("items"))

    for name in PRICING_OPERATIONS:
        for key, schema in registry.get_spec(name).params.items():
            walk(name, key, schema)



def test_set_non_payment_sequence_leaves_step_rules_to_the_loader(default_doc):
    """A penalty step with no amount is written; the loader reports its code."""
    steps = [{"event_type": "penalty", "date_policy": "same_day", "text": "Charge.",
              "penalty_fee_id": "fee_test_late_charge"}]
    ctx = apply(default_doc, "set_non_payment_sequence", pipeline_profile_id=RAIL,
                fee_id="fee_funding_rail_load", steps=steps)
    report = validate(ctx)
    assert [e.code for e in report.errors] == ["E_NON_PAYMENT_PENALTY_INVALID"]


# ------------------------------------------------- pricing on the test fixture


def test_pricing_operations_on_the_pipeline_fixture(fixture_doc):
    ctx = registry.run_batch(fixture_doc, [
        {"op": "set_fee_price", "args": {
            "pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access", "amount_percentage": 0.003}},
        {"op": "set_demand_netting", "args": {
            "pipeline_profile_id": SCHEME, "settlement_demand_id": "sd_scheme_purchase_clearing",
            "netting": False}},
        {"op": "set_payment_terms", "args": {
            "pipeline_profile_id": SCHEME, "settlement_demand_id": "sd_scheme_refund_clearing",
            "payment_due_date_offset_days": 3}},
        {"op": "set_non_payment_sequence", "args": {
            "pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access", "steps": SEQUENCE}},
    ])
    assert_valid(ctx)
    assert [n["operation"] for n in ctx.notes] == [
        "set_fee_price", "set_demand_netting", "set_payment_terms", "set_non_payment_sequence"]
    assert [e["op"] for e in ctx.expanded] == [n["operation"] for n in ctx.notes]


def test_a_refused_pricing_operation_fails_the_whole_batch(fixture_doc):
    before = copy.deepcopy(fixture_doc)
    with pytest.raises(OperationError) as info:
        registry.run_batch(fixture_doc, [
            {"op": "set_fee_price", "args": {
                "pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access",
                "amount_percentage": 0.003}},
            {"op": "set_fee_price", "args": {
                "pipeline_profile_id": PROCESSOR, "fee_id": "fee_processor_card_issue",
                "clear": ["count_cost"]}},
        ])
    assert info.value.index == 1 and info.value.reason == "missing_required_field"
    assert fixture_doc == before


# ---------------------------------------------- pricing through a session


def test_session_preview_of_a_price_shows_before_and_after_and_apply_exports():
    session = store.open(template="prototype_v3_runtime_example")
    try:
        body = session.preview([{"op": "set_fee_price", "args": {
            "pipeline_profile_id": PROCESSOR, "fee_id": "fee_processor_services",
            "count_cost": {"amount": 0.04, "currency": "USD"}}}])
        assert body["valid"] is True
        assert body["money_facts"] == []
        (note,) = body["notes"]
        assert note["kind"] == "pricing"
        assert note["before"]["count_cost"]["amount"] == 0.03
        assert note["after"]["count_cost"]["amount"] == 0.04
        changed = [entry["path"] for entry in body["diff"]]
        assert changed == [
            f"pipeline.pipeline_profiles[{PROCESSOR}].fee_sequences[processor_fee_sequence]"
            ".fees[fee_processor_services].count_cost.amount"]
        # The session document is unchanged until the preview is applied.
        assert fee_of(session.doc, PROCESSOR, "fee_processor_services")["count_cost"]["amount"] == 0.03
        session.apply(body["preview_id"])
        assert fee_of(session.doc, PROCESSOR, "fee_processor_services")["count_cost"]["amount"] == 0.04
        exported = session.export()
        cfg, _ = load_config_from_string(exported["normalized_yaml"])
        profile = next(p for p in cfg.pipeline.pipeline_profiles
                       if p.pipeline_profile_id == PROCESSOR)
        fee = next(f for s in profile.fee_sequences for f in s.fees
                   if f.fee_id == "fee_processor_services")
        assert fee.count_cost.amount == 0.04
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_session_preview_of_a_refused_price_leaves_the_session_unchanged():
    session = store.open(template="prototype_v3_runtime_example")
    try:
        text = session.yaml_text
        with pytest.raises(EditorError) as info:
            session.preview([{"op": "set_fee_price", "args": {
                "pipeline_profile_id": PROCESSOR, "fee_id": "fee_processor_card_issue",
                "clear": ["count_cost"]}}])
        assert info.value.status == 422
        refusal = info.value.extra["refusal"]
        assert refusal["reason"] == "missing_required_field"
        assert refusal["details"]["codes"] == ["E_FEE_DRIVER_MISSING"]
        assert session.yaml_text == text and session.revision == 0 and not session.previews
    finally:
        store.close(session.session_id, on_dirty="discard")


# ==================================================================== summary


def _document_ids(doc: dict[str, Any]) -> dict[str, set[str]]:
    world = doc["world"]
    profiles = doc["pipeline"]["pipeline_profiles"]
    return {
        "vendors": {v["vendor_id"] for v in world["vendor_agents"]},
        "products": {p["product_id"] for v in world["vendor_agents"] for p in v["products"]},
        "pops": {p["pop_id"] for p in world["pops"]},
        "profiles": {p["pipeline_profile_id"] for p in profiles},
        "fees": {f["fee_id"] for p in profiles for s in p.get("fee_sequences") or []
                 for f in s["fees"]},
        "demands": {x["settlement_demand_id"] for p in profiles
                    for s in p.get("settlement_demand_sequences") or []
                    for x in s["settlement_demands"]},
    }


@pytest.fixture(scope="module", params=["prototype_v3_runtime_example", "v3_pipeline_full"])
def shipped_session(request):
    session = store.open(template=request.param)
    yield session
    store.close(session.session_id, on_dirty="discard")


def test_summary_names_every_id_of_the_document(shipped_session):
    doc = shipped_session.doc
    out = summary.world_summary(shipped_session)
    wanted = _document_ids(doc)
    assert all(wanted.values())
    assert {v["vendor_id"] for v in out["vendors"]} == wanted["vendors"]
    assert {p["product_id"] for v in out["vendors"] for p in v["products"]} == wanted["products"]
    assert {p["pop_id"] for p in out["pops"]} == wanted["pops"]
    assert {p["pipeline_profile_id"] for p in out["profiles"]} == wanted["profiles"]
    assert {f["fee_id"] for p in out["profiles"] for f in p["fees"]} == wanted["fees"]
    assert {x["settlement_demand_id"] for p in out["profiles"] for x in p["demands"]} == wanted["demands"]
    assert out["counts"]["vendors"] == len(wanted["vendors"])
    assert out["counts"]["products"] == len(wanted["products"])
    assert out["counts"]["pops"] == len(wanted["pops"])
    assert out["counts"]["profiles"] == len(wanted["profiles"])
    assert out["counts"]["fees"] == len(wanted["fees"])
    assert out["counts"]["demands"] == len(wanted["demands"])


def test_summary_carries_the_session_state_and_diagnostics(shipped_session):
    out = summary.world_summary(shipped_session)
    assert out["ok"] is True and out["parses"] is True
    assert out["session_id"] == shipped_session.session_id
    assert out["label"] == shipped_session.label
    assert out["revision"] == shipped_session.revision == 0
    assert out["dirty"] is False
    assert out["valid"] is True
    assert out["scenario"] == shipped_session.doc["scenario"]
    assert out["money"] == {"default_currency": shipped_session.doc["money"]["default_currency"]}
    assert out["mal"]["mal_id"] == d.mal_id(shipped_session.doc)
    assert out["pipeline_schema_version"] == "v3_runtime"
    assert out["diagnostics"]["errors"] == []
    loader_warnings = shipped_session.validation["warnings"]
    assert out["diagnostics"]["warnings"] == [
        {"code": w["code"], "message": w["message"], "path": w["path"]} for w in loader_warnings]
    assert out["counts"]["warnings"] == len(loader_warnings)


def test_summary_carries_every_opening_amount(shipped_session):
    doc = shipped_session.doc
    out = summary.world_summary(shipped_session)
    openings = out["opening_amounts"]
    by_product = {p["product_id"]: p for v in out["vendors"] for p in v["products"]}
    seen = {"container": 0, "deposit": 0, "link": 0}
    for vendor in doc["world"]["vendor_agents"]:
        for product in vendor["products"]:
            entry = by_product[product["product_id"]]
            rows = (product.get("pipeline_role_bindings") or {}).get("value_container_balances") or []
            assert entry.get("container_openings", []) == rows
            for row in rows:
                seen["container"] += 1
                assert {"kind": "container_opening", "vendor_id": vendor["vendor_id"],
                        "product_id": product["product_id"],
                        "field": "pipeline_role_bindings.value_container_balances[]",
                        **row} in openings
            deposits = product.get("deposit_opening_balances") or []
            assert entry.get("deposit_openings", []) == deposits
            for row in deposits:
                seen["deposit"] += 1
                assert {"kind": "deposit_opening", "vendor_id": vendor["vendor_id"],
                        "product_id": product["product_id"],
                        "field": "deposit_opening_balances[]", **row} in openings
    by_pop = {p["pop_id"]: p for p in out["pops"]}
    for pop in doc["world"]["pops"]:
        entry = by_pop[pop["pop_id"]]
        assert entry["own_funds"] == pop["own_funds"]
        own = next(o for o in openings
                   if o["kind"] == "pop_own_funds" and o["pop_id"] == pop["pop_id"])
        assert own["opening_amount"] == pop["own_funds"]["opening_amount"]
        assert own["pop_count"] == pop["pop_count"]
        assert own.get("cash_share") == pop["own_funds"].get("cash_share")
        for link, summarized in zip(pop["product_links"], entry["product_links"], strict=True):
            assert summarized == link
            seen["link"] += 1
            assert {"kind": "link_opening_balance", "pop_id": pop["pop_id"],
                    "field": "product_links[].opening_balance",
                    "vendor_id": link["vendor_id"], "product_id": link["product_id"],
                    "opening_balance": link["opening_balance"]} in openings
    # Both shipped worlds author each kind of opening.
    assert all(seen.values()), seen
    assert len(openings) == sum(seen.values()) + len(doc["world"]["pops"])


def test_summary_describes_products_pops_and_profiles(shipped_session):
    doc = shipped_session.doc
    out = summary.world_summary(shipped_session)
    by_product = {p["product_id"]: p for v in out["vendors"] for p in v["products"]}
    for vendor in doc["world"]["vendor_agents"]:
        for product in vendor["products"]:
            entry = by_product[product["product_id"]]
            assert entry["product_class"] == product["product_class"]
            assert entry.get("pipeline_profile_id") == product.get("pipeline_profile_id")
            bound = product.get("pipeline_role_bindings") or {}
            assert entry.get("roles", {}) == (bound.get("entity_roles") or {})
            assert entry.get("claims", []) == (product.get("claims") or [])
            assert entry.get("balance_container_ref") == product.get("balance_container_ref")
            if product["product_class"] == "SinkChannelProduct":
                channel = entry["channel"]
                assert channel["accepted_instrument_classes"] == product["accepted_instrument_classes"]
                assert channel["message_pattern"] == product["message_pattern"]
                assert channel["served_needs_count"] == len(product["served_needs"])
            else:
                assert "channel" not in entry
    for pop, entry in zip(doc["world"]["pops"], out["pops"], strict=True):
        assert entry["pop_count"] == pop["pop_count"]
        assert entry["spending_needs"] == pop["spending_needs"]
        assert entry["channel_links"] == pop.get("channel_links", [])
    for profile, entry in zip(doc["pipeline"]["pipeline_profiles"], out["profiles"], strict=True):
        assert [i["intent_id"] for i in entry["intents"]] == [
            i["intent_id"] for i in profile.get("transaction_intents") or []]
        for intent, summarized in zip(profile.get("transaction_intents") or [], entry["intents"]):
            assert [x["outgoing_intent_id"] for x in summarized["destinations"]] == [
                x["outgoing_intent_id"] for x in intent.get("destinations") or []]
        assert entry["posting_rule_count"] == len(profile.get("posting_rules") or [])
        assert entry["asset_transfer_count"] == len(profile.get("asset_transfer_rules") or [])
        for container, summarized in zip(profile.get("value_container_construction") or [],
                                         entry["containers"], strict=True):
            assert summarized["container_ref"] == container["container_ref"]
            assert summarized["context_scoped"] == ("{ctx.holder}" in container["path_pattern"])
        assert len(entry["payment_policies"]) == len(profile.get("settlement_payment_policies") or [])
        bound_by = {(b["vendor_id"], b["product_id"]) for b in entry["bound_by"]}
        assert bound_by == {
            (v["vendor_id"], p["product_id"]) for v in doc["world"]["vendor_agents"]
            for p in v["products"] if p.get("pipeline_profile_id") == profile["pipeline_profile_id"]}
    # A context-scoped container exists in both worlds (the instrument balance).
    assert any(c["context_scoped"] for p in out["profiles"] for c in p["containers"])


def test_summary_fee_and_demand_rows(shipped_session):
    doc = shipped_session.doc
    out = summary.world_summary(shipped_session)
    for profile, entry in zip(doc["pipeline"]["pipeline_profiles"], out["profiles"], strict=True):
        fees = [(s, f) for s in profile.get("fee_sequences") or [] for f in s["fees"]]
        for (seq, fee), row in zip(fees, entry["fees"], strict=True):
            assert row["sequence_id"] == seq["sequence_id"]
            assert row["trigger_ids"] == fee["trigger_ids"]
            assert row["beneficiary_role"] == fee["beneficiary_role"]
            assert row.get("payer_role") == fee.get("payer_role")
            for driver in ("count_cost", "amount_percentage", "formula_ref"):
                assert row.get(driver) == fee.get(driver)
            assert row["has_non_payment_sequence"] == bool(fee.get("non_payment_sequence"))
            assert "non_payment_sequence" not in row
        demands = [(s, x) for s in profile.get("settlement_demand_sequences") or []
                   for x in s["settlement_demands"]]
        for (seq, demand), row in zip(demands, entry["demands"], strict=True):
            assert row["sequence_id"] == seq["sequence_id"]
            assert row["creditor_role"] == demand["creditor_role"]
            assert row["debtor_role"] == demand["debtor_role"]
            assert row["netting"] is demand.get("netting", True)
            assert row.get("amount_percentage") == demand.get("amount_percentage")


def test_summary_is_compact_json_without_the_graph_or_the_yaml(shipped_session):
    out = summary.world_summary(shipped_session)
    text = json.dumps(out)
    assert json.loads(text) == out
    assert len(text) < len(shipped_session.yaml_text)
    for key in ("analysis", "graph", "yaml_text", "document", "pipeline_views"):
        assert key not in out


def test_summary_follows_an_applied_price_change():
    session = store.open(template="prototype_v3_runtime_example")
    try:
        body = session.preview([{"op": "set_fee_price", "args": {
            "pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access",
            "amount_percentage": 0.0025}}])
        session.apply(body["preview_id"])
        out = summary.world_summary(session)
        assert out["revision"] == 1 and out["dirty"] is True
        profile = next(p for p in out["profiles"] if p["pipeline_profile_id"] == SCHEME)
        fee = next(f for f in profile["fees"] if f["fee_id"] == "fee_scheme_access")
        assert fee["amount_percentage"] == 0.0025
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_summary_of_an_invalid_draft_lists_the_loader_errors():
    session = store.open(template="blank_v3")
    try:
        out = summary.world_summary(session)
        assert out["parses"] is True and out["valid"] is False
        assert out["vendors"] == [] and out["pops"] == [] and out["profiles"] == []
        assert [e["code"] for e in out["diagnostics"]["errors"]] == [
            e["code"] for e in session.validation["errors"]]
        assert out["diagnostics"]["errors"][0]["code"] == "E_WORLD_MISSING_VENDOR"
        assert out["counts"]["errors"] == 1
        assert out["mal"] == {"mal_id": "MAL", "mal_label": "Market At Large", "authored": False}
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_summary_of_a_text_that_does_not_parse():
    session = store.open(yaml_text="world: [unclosed\n")
    try:
        assert session.doc is None
        out = summary.world_summary(session)
        assert out["ok"] is True and out["parses"] is False and out["valid"] is False
        assert [e["code"] for e in out["diagnostics"]["errors"]] == ["E_YAML_PARSE"]
        assert out["vendors"] == [] and out["opening_amounts"] == []
        with pytest.raises(EditorError) as info:
            summary.get_entity(session, "scenario", "scenario")
        assert info.value.status == 409 and info.value.reason == "document_unparsed"
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_summary_tolerates_a_malformed_draft():
    """A draft may be invalid in shape too; the summary still answers."""
    text = (
        "scenario: nope\n"
        "world:\n"
        "  vendor_agents:\n"
        "  - vendor_id: v1\n"
        "    products: [not-a-mapping, {product_id: p1}]\n"
        "  - just-a-string\n"
        "  pops:\n"
        "  - pop_id: pop1\n"
        "    own_funds: 5\n"
        "    product_links: nope\n"
        "pipeline:\n"
        "  pipeline_profiles:\n"
        "  - pipeline_profile_id: prof\n"
        "    fee_sequences: [{sequence_id: s, fees: [{fee_id: f1}]}]\n"
        "    value_container_construction: [{container_ref: c}]\n"
    )
    session = store.open(yaml_text=text)
    try:
        out = summary.world_summary(session)
        assert out["scenario"] is None and out["valid"] is False
        assert [v["vendor_id"] for v in out["vendors"]] == ["v1"]
        assert [p["product_id"] for p in out["vendors"][0]["products"]] == ["p1"]
        assert out["pops"][0]["pop_id"] == "pop1" and out["pops"][0]["product_links"] == []
        assert out["profiles"][0]["fees"][0]["fee_id"] == "f1"
        assert out["profiles"][0]["containers"] == [{"container_ref": "c", "context_scoped": False}]
        json.dumps(out)
    finally:
        store.close(session.session_id, on_dirty="discard")


# ================================================================= get_entity


def test_entity_kinds_are_the_contract():
    assert summary.ENTITY_KINDS == (
        "scenario", "simulation", "money", "control_defaults", "fx", "currency_catalog",
        "mal", "vendor", "product", "pop", "profile", "fee", "demand", "intent", "ledger",
        "container", "calendar", "region")


@pytest.fixture(scope="module")
def v2_session():
    """A draft that authors every entity kind: the default world, plus the fx,
    currency catalog, calendar and region sections of the v2 foundations
    example (a lookup does not need the draft to be valid)."""
    doc = yamlio.load(DEFAULT_WORLD.read_text(encoding="utf-8"))
    foundations = yamlio.load(V2_WORLD.read_text(encoding="utf-8"))
    for section in ("fx", "currency_catalog", "calendars", "regions"):
        doc[section] = foundations[section]
    session = store.open(yaml_text=d.dump_yaml(doc), label="every kind")
    yield session
    store.close(session.session_id, on_dirty="discard")


def _first(rows: list[dict[str, Any]], key: str) -> str:
    return rows[0][key]


def test_get_entity_for_each_kind(v2_session):
    doc = v2_session.doc
    profile = next(
        p for p in doc["pipeline"]["pipeline_profiles"]
        if p.get("fee_sequences") and p.get("settlement_demand_sequences")
        and p.get("ledger_construction") and p.get("value_container_construction"))
    profile_id = profile["pipeline_profile_id"]
    vendor = doc["world"]["vendor_agents"][0]
    wanted: dict[str, tuple[str, Any]] = {
        "scenario": ("scenario", doc["scenario"]),
        "simulation": ("simulation", doc["simulation"]),
        "money": ("money", doc["money"]),
        "control_defaults": ("control_defaults", doc["control_defaults"]),
        "fx": ("fx", doc["fx"]),
        "currency_catalog": ("currency_catalog", doc["currency_catalog"]),
        "vendor": (vendor["vendor_id"], vendor),
        "product": (vendor["products"][0]["product_id"], vendor["products"][0]),
        "pop": (doc["world"]["pops"][0]["pop_id"], doc["world"]["pops"][0]),
        "profile": (profile_id, profile),
        "fee": (profile["fee_sequences"][0]["fees"][0]["fee_id"],
                profile["fee_sequences"][0]["fees"][0]),
        "demand": (
            profile["settlement_demand_sequences"][0]["settlement_demands"][0]["settlement_demand_id"],
            profile["settlement_demand_sequences"][0]["settlement_demands"][0]),
        "intent": (_first(profile["transaction_intents"], "intent_id"),
                   profile["transaction_intents"][0]),
        "ledger": (_first(profile["ledger_construction"], "ledger_ref"),
                   profile["ledger_construction"][0]),
        "container": (_first(profile["value_container_construction"], "container_ref"),
                      profile["value_container_construction"][0]),
        "calendar": (_first(doc["calendars"], "calendar_id"), doc["calendars"][0]),
        "region": (_first(doc["regions"], "region_id"), doc["regions"][0]),
    }
    assert set(wanted) | {"mal"} == set(summary.ENTITY_KINDS)
    for kind, (entity_id, authored) in wanted.items():
        scoped = kind in ("fee", "demand", "intent", "ledger", "container")
        result = summary.get_entity(v2_session, kind, entity_id, profile_id if scoped else None)
        assert result["ok"] is True and result["kind"] == kind and result["id"] == entity_id
        assert result["entity"] == authored, kind
        assert result["entity"] is not authored, "the entity is a copy, not the session document"
        assert isinstance(result["path"], str) and result["path"]
        if scoped or kind == "profile":
            assert result["pipeline_profile_id"] == profile_id
            assert result["path"].startswith(f"pipeline.pipeline_profiles[{profile_id}]")
        if kind == "product":
            assert result["vendor_id"] == vendor["vendor_id"]
            assert result["path"] == (
                f"world.vendor_agents[{vendor['vendor_id']}].products[{entity_id}]")
        if kind in ("fee", "demand"):
            assert result["sequence_id"]
    assert summary.get_entity(v2_session, "pop", doc["world"]["pops"][0]["pop_id"])[
        "path"] == f"world.pops[{doc['world']['pops'][0]['pop_id']}]"
    assert summary.get_entity(v2_session, "calendar", doc["calendars"][0]["calendar_id"])[
        "path"] == f"calendars[{doc['calendars'][0]['calendar_id']}]"


def test_get_entity_mal_exists_in_every_world(shipped_session):
    result = summary.get_entity(shipped_session, "mal", "anything")
    assert result["kind"] == "mal" and result["path"] == "world.mal"
    assert result["entity"] == {"mal_id": "MAL", "mal_label": "Market At Large"}
    assert result["id"] == "MAL" and result["authored"] is False

    doc = copy.deepcopy(shipped_session.doc)
    doc["world"]["mal"] = {"mal_id": "ROW", "mal_label": "Rest of the world"}
    session = store.open(yaml_text=d.dump_yaml(doc))
    try:
        result = summary.get_entity(session, "mal", "ROW")
        assert result["entity"] == {"mal_id": "ROW", "mal_label": "Rest of the world"}
        assert result["authored"] is True
        assert summary.world_summary(session)["mal"]["mal_id"] == "ROW"
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_get_entity_profile_scoped_lookup_without_a_profile_id():
    session = store.open(template="prototype_v3_runtime_example")
    try:
        result = summary.get_entity(session, "fee", "fee_scheme_access")
        assert result["pipeline_profile_id"] == SCHEME
        assert result["sequence_id"] == "scheme_fee_sequence"
        assert result["path"] == (
            f"pipeline.pipeline_profiles[{SCHEME}].fee_sequences[scheme_fee_sequence]"
            ".fees[fee_scheme_access]")
        # In full: the non-payment sequence the summary only flags.
        assert result["entity"]["non_payment_sequence"] == fee_of(
            session.doc, SCHEME, "fee_scheme_access")["non_payment_sequence"]
        demand = summary.get_entity(session, "demand", "sd_load_pop_to_rail")
        assert demand["pipeline_profile_id"] == RAIL
        assert demand["path"].endswith(".settlement_demands[sd_load_pop_to_rail]")
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_get_entity_ambiguous_across_profiles():
    """The default world handles the intent `Load` in two profiles."""
    session = store.open(template="prototype_v3_runtime_example")
    try:
        owners = [p["pipeline_profile_id"] for p in session.doc["pipeline"]["pipeline_profiles"]
                  if any(i["intent_id"] == "Load" for i in p.get("transaction_intents") or [])]
        assert len(owners) == 2
        with pytest.raises(EditorError) as info:
            summary.get_entity(session, "intent", "Load")
        err = info.value
        assert err.status == 409 and err.reason == "ambiguous_entity"
        assert [c["pipeline_profile_id"] for c in err.extra["candidates"]] == owners
        assert err.to_dict()["candidates"] == err.extra["candidates"]
        for owner in owners:
            result = summary.get_entity(session, "intent", "Load", owner)
            assert result["pipeline_profile_id"] == owner
            assert result["entity"]["intent_id"] == "Load"
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_get_entity_product_owned_by_two_vendors():
    doc = yamlio.load(FIXTURE_WORLD.read_text(encoding="utf-8"))
    first, second = doc["world"]["vendor_agents"][:2]
    shared = first["products"][0]["product_id"]
    second["products"].append(copy.deepcopy(first["products"][0]))
    session = store.open(yaml_text=d.dump_yaml(doc))
    try:
        with pytest.raises(EditorError) as info:
            summary.get_entity(session, "product", shared)
        assert info.value.status == 409 and info.value.reason == "ambiguous_entity"
        assert info.value.extra["candidates"] == [
            {"vendor_id": first["vendor_id"], "product_id": shared},
            {"vendor_id": second["vendor_id"], "product_id": shared}]
        result = summary.get_entity(session, "product", f"{second['vendor_id']}/{shared}")
        assert result["vendor_id"] == second["vendor_id"] and result["id"] == shared
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_get_entity_missing_and_unknown(shipped_session):
    with pytest.raises(EditorError) as info:
        summary.get_entity(shipped_session, "widget", "x")
    assert info.value.status == 400 and info.value.reason == "unknown_kind"
    assert info.value.extra["kinds"] == list(summary.ENTITY_KINDS)

    for kind in ("vendor", "product", "pop", "profile", "fee", "demand", "intent", "ledger",
                 "container", "calendar", "region"):
        with pytest.raises(EditorError) as info:
            summary.get_entity(shipped_session, kind, "no_such_id")
        assert info.value.status == 404 and info.value.reason == "entity_not_found", kind
        assert info.value.extra["kind"] == kind and info.value.extra["id"] == "no_such_id"

    # Neither shipped world authors fx or a currency catalog.
    for kind in ("fx", "currency_catalog"):
        with pytest.raises(EditorError) as info:
            summary.get_entity(shipped_session, kind, kind)
        assert info.value.status == 404 and info.value.reason == "entity_not_found"

    # The fee exists, in another profile than the one named.
    with pytest.raises(EditorError) as info:
        summary.get_entity(shipped_session, "fee", "fee_scheme_access", PROCESSOR)
    assert info.value.status == 404
    assert info.value.extra["pipeline_profile_id"] == PROCESSOR
    # The profile named does not exist.
    with pytest.raises(EditorError) as info:
        summary.get_entity(shipped_session, "fee", "fee_scheme_access", "no_such_profile")
    assert info.value.status == 404 and info.value.extra["kind"] == "profile"


# ========================================================= explain_diagnostic


def test_explain_diagnostic_on_a_session_that_has_the_error():
    session = store.open(template="blank_v3")
    try:
        (error,) = session.validation["errors"]
        assert error["code"] == "E_WORLD_MISSING_VENDOR"
        out = summary.explain_diagnostic(session, "E_WORLD_MISSING_VENDOR")
        assert out["ok"] is True and out["code"] == "E_WORLD_MISSING_VENDOR"
        assert out["severity"] == "error" and out["known"] is True
        assert out["condition"] == diagnostic_help.CONDITIONS["E_WORLD_MISSING_VENDOR"]
        assert out["occurrences"] == [{
            "code": "E_WORLD_MISSING_VENDOR", "severity": "error",
            "message": error["message"], "path": error["path"], "node_id": error["node_id"]}]
        assert out["operations"] == [
            s.name for s in registry.all_specs() if "E_WORLD_MISSING_VENDOR" in s.codes]
        assert out["valid"] is False

        # A code the draft does not have is explained with no occurrence.
        other = summary.explain_diagnostic(session, "E_FEE_DRIVER_MISSING")
        assert other["known"] is True and other["occurrences"] == []
        assert "set_fee_price" in other["operations"]
        assert "set_demand_price" not in other["operations"]
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_explain_diagnostic_never_validates():
    """Explaining leaves the session as it is and reads the diagnostics it holds."""
    session = store.open(template="blank_v3")
    try:
        validation, analysis, revision = session.validation, session.analysis, session.revision
        summary.explain_diagnostic(session, "E_WORLD_MISSING_POP")
        assert session.validation is validation and session.analysis is analysis
        assert session.revision == revision
        # The loader reported the missing vendor first; the Pop error is not
        # invented from the document.
        assert summary.explain_diagnostic(session, "E_WORLD_MISSING_POP")["occurrences"] == []
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_explain_diagnostic_warning_with_occurrences(shipped_session):
    warnings = shipped_session.validation["warnings"]
    if not warnings:
        pytest.skip("this world loads without a warning")
    code = warnings[0]["code"]
    out = summary.explain_diagnostic(shipped_session, code)
    assert out["severity"] == "warning" and out["known"] is True
    assert [o["message"] for o in out["occurrences"]] == [
        w["message"] for w in warnings if w["code"] == code]
    assert all(o["severity"] == "warning" for o in out["occurrences"])


def test_default_world_has_a_warning_to_explain():
    session = store.open(template="prototype_v3_runtime_example")
    try:
        assert [w["code"] for w in session.validation["warnings"]] == ["W_NEED_UNSERVED"]
        out = summary.explain_diagnostic(session, "W_NEED_UNSERVED")
        assert len(out["occurrences"]) == 1 and out["valid"] is True
    finally:
        store.close(session.session_id, on_dirty="discard")


def test_explain_diagnostic_unknown_code(shipped_session):
    out = summary.explain_diagnostic(shipped_session, "E_NOT_A_REAL_CODE")
    assert out == {
        "ok": True, "session_id": shipped_session.session_id, "code": "E_NOT_A_REAL_CODE",
        "severity": "error", "known": False, "condition": None, "occurrences": [],
        "operations": [], "valid": True, "error_count": 0}


def test_explain_diagnostic_lists_analysis_references_too():
    """A dangling role selector is reported by the analysis, not by the
    loader's first error; the explanation still finds it."""
    doc = yamlio.load(FIXTURE_WORLD.read_text(encoding="utf-8"))
    product = doc["world"]["vendor_agents"][0]["products"][0]
    product["pipeline_role_bindings"]["entity_roles"]["dangling_test_role"] = {
        "agent_id": "vendor_that_is_not_there"}
    session = store.open(yaml_text=d.dump_yaml(doc))
    try:
        assert any(r["code"] == "E_ROLE_TARGET_AGENT_MISSING"
                   for r in session.analysis["unresolved_refs"])
        out = summary.explain_diagnostic(session, "E_ROLE_TARGET_AGENT_MISSING")
        assert out["known"] is True and len(out["occurrences"]) == 1
        assert "vendor_that_is_not_there" in out["occurrences"][0]["message"]
        refs = summary.world_summary(session)["diagnostics"]["unresolved_refs"]
        assert [r["code"] for r in refs] == ["E_ROLE_TARGET_AGENT_MISSING"]
    finally:
        store.close(session.session_id, on_dirty="discard")


# ============================================================ condition table


_CODE = re.compile(r"\b[EW]_[A-Z0-9]+(?:_[A-Z0-9]+)*\b")
# Placeholders in docstrings ("Pull E_XXX code from ..."), not codes.
_PLACEHOLDERS = {"E_XXX", "W_XXX"}
_WORLD_BUILDER_CODES = {
    "E_YAML_PARSE", "E_YAML_EMPTY", "E_YAML_TOPLEVEL_NOT_MAPPING", "E_CONFIG_INVALID"}


def _codes_in(*relative: str) -> set[str]:
    found: set[str] = set()
    for path in relative:
        found |= set(_CODE.findall((REPO_ROOT / path).read_text(encoding="utf-8")))
    return found - _PLACEHOLDERS


def test_condition_table_has_every_code_the_loader_can_raise():
    loader_codes = _codes_in("engine/config/loader.py", "engine/config/models.py")
    assert len(loader_codes) > 100
    missing = sorted(loader_codes - set(diagnostic_help.CONDITIONS))
    assert missing == []


def test_condition_table_has_the_world_builder_codes():
    assert _WORLD_BUILDER_CODES <= set(diagnostic_help.CONDITIONS)
    service_codes = _codes_in(
        "engine/world_builder/validation.py", "engine/world_builder/analyze.py")
    assert sorted(service_codes - set(diagnostic_help.CONDITIONS)) == []


def test_condition_table_has_every_code_of_spec_50():
    spec_codes = _codes_in("docs/spec/50-validation-rules.md")
    assert sorted(spec_codes - set(diagnostic_help.CONDITIONS)) == []


def test_condition_table_is_explanation_text_only():
    for code, text in diagnostic_help.CONDITIONS.items():
        assert _CODE.fullmatch(code), code
        assert isinstance(text, str) and len(text.strip()) > 15, code
        assert diagnostic_help.severity(code) == ("warning" if code.startswith("W_") else "error")
    assert diagnostic_help.condition("E_NOT_A_REAL_CODE") is None
    source = (REPO_ROOT / "engine/world_builder/editor/diagnostic_help.py").read_text(encoding="utf-8")
    assert "only validator" in source and "50-validation-rules.md" in source
    # It imports nothing from the loader: it cannot validate.
    assert "engine.config" not in source.split('"""', 2)[2]


def test_every_code_a_catalog_operation_names_is_in_the_table():
    for spec in registry.all_specs():
        for code in spec.codes:
            assert code in diagnostic_help.CONDITIONS, f"{spec.name} names {code}"


# ================================================================ REST routes


@pytest.fixture(scope="module")
def client() -> TestClient:
    from engine.world_builder.service import app
    return TestClient(app)


def test_read_routes_answer_with_the_same_functions(client: TestClient):
    opened = client.post("/session/open", json={"template": "prototype_v3_runtime_example"}).json()
    session_id = opened["session_id"]
    try:
        body = client.get(f"/session/{session_id}/summary").json()
        assert body["ok"] is True and body["counts"]["vendors"] == len(body["vendors"]) > 0

        entity = client.get(f"/session/{session_id}/entity",
                            params={"kind": "fee", "id": "fee_scheme_access"})
        assert entity.status_code == 200
        assert entity.json()["pipeline_profile_id"] == SCHEME

        ambiguous = client.get(f"/session/{session_id}/entity",
                               params={"kind": "intent", "id": "Load"})
        assert ambiguous.status_code == 409
        assert ambiguous.json()["reason"] == "ambiguous_entity"
        narrowed = client.get(f"/session/{session_id}/entity",
                              params={"kind": "intent", "id": "Load", "profile_id": RAIL})
        assert narrowed.status_code == 200

        missing = client.get(f"/session/{session_id}/entity",
                             params={"kind": "pop", "id": "pop_nobody"})
        assert missing.status_code == 404 and missing.json()["reason"] == "entity_not_found"
        unknown = client.get(f"/session/{session_id}/entity", params={"kind": "widget", "id": "x"})
        assert unknown.status_code == 400 and unknown.json()["reason"] == "unknown_kind"

        explained = client.get(f"/session/{session_id}/diagnostic/W_NEED_UNSERVED").json()
        assert explained["known"] is True and len(explained["occurrences"]) == 1
    finally:
        client.post(f"/session/{session_id}/close", json={"on_dirty": "discard"})
