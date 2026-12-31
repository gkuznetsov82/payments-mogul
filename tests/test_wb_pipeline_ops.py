"""World Builder editor: the pipeline profile family (spec 97 §Pipeline profiles).

Handoff 98, spec 97 acceptance criterion 2 for this family: every operation is
previewed on `configs/prototype_v3_runtime_example.yaml` and either applies or
is refused with a named reason (`test_default_world_case`, one case per
operation and more). The rest checks what each operation writes and refuses,
and that a whole profile of a shipped world can be re-authored through the
catalog and still loads (`test_profiles_can_be_reauthored`).
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from engine.config.models import RESERVED_INTENT_IDS, PipelineProfileConfig
from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.templates import BLANK_V3
from engine.world_builder.validation import validate_yaml_string

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "v3_pipeline_full.yaml"

# Profile ids of the default world (a test may use the ids of the file it loads).
ACCEPT = "card_acceptance_pipeline"
ACQUIRER = "acquiring_pipeline"
SCHEME = "scheme_access_pipeline"
ISSUER = "prepaid_card_pipeline"

OPERATIONS = (
    "create_pipeline", "create_profile", "clone_profile",
    "add_intent", "update_intent",
    "add_destination", "update_destination", "delete_destination",
    "add_ledger", "update_ledger",
    "add_posting_rule", "update_posting_rule", "delete_posting_rule",
    "add_container", "update_container",
    "add_asset_transfer", "update_asset_transfer", "delete_asset_transfer",
    "add_fee_sequence", "add_fee", "update_fee",
    "add_settlement_demand_sequence", "add_settlement_demand", "update_settlement_demand",
    "add_payment_policy", "update_payment_policy", "delete_payment_policy",
    "add_ledger_map", "update_ledger_map", "delete_ledger_map",
    "add_non_payment_step", "update_non_payment_step", "delete_non_payment_step",
)

# Operations of the same spec section that other families own.
NOT_THIS_FAMILY = (
    "rename_profile", "delete_profile", "delete_intent", "delete_ledger", "delete_container",
    "delete_fee", "delete_settlement_demand", "delete_fee_sequence",
    "delete_settlement_demand_sequence", "set_fee_price", "set_demand_price", "set_fee_parties",
    "set_demand_parties", "set_demand_netting", "set_payment_terms", "set_non_payment_sequence",
)

PIPELINE_OPS_MODULE = "engine.world_builder.editor.operations.pipeline_ops"


# ------------------------------------------------------------------- helpers


@pytest.fixture(scope="module")
def default_world() -> dict[str, Any]:
    return d.parse_yaml(DEFAULT_PATH.read_text(encoding="utf-8"))


@pytest.fixture()
def world(default_world: dict[str, Any]) -> dict[str, Any]:
    """A private copy of the default world."""
    return copy.deepcopy(default_world)


def claim(claim_ref: str) -> dict[str, str]:
    return {"custodian_role": "correspondent_product", "claim_ref": claim_ref}


def batch(*ops: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"op": name, "args": args} for name, args in ops]


def run(doc: dict[str, Any], *ops: tuple[str, dict[str, Any]]) -> registry.OpContext:
    return registry.run_batch(doc, batch(*ops))


def apply(doc: dict[str, Any], *ops: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return run(doc, *ops).doc


def refusal(doc: dict[str, Any], *ops: tuple[str, dict[str, Any]]) -> OperationError:
    before = copy.deepcopy(doc)
    with pytest.raises(OperationError) as caught:
        run(doc, *ops)
    assert doc == before, "a refused batch must leave the document unchanged"
    return caught.value


def report(doc: dict[str, Any]):
    return validate_yaml_string(d.dump_yaml(doc))


def assert_loads(doc: dict[str, Any]) -> None:
    result = report(doc)
    assert result.valid, [(e.code, e.message) for e in result.errors]


def error_codes(doc: dict[str, Any]) -> list[str]:
    return [e.code for e in report(doc).errors]


def profile_of(doc: dict[str, Any], profile_id: str) -> dict[str, Any]:
    return d.require_profile(doc, profile_id)


def intent_of(doc: dict[str, Any], profile_id: str, intent_id: str) -> dict[str, Any]:
    return next(i for i in profile_of(doc, profile_id)["transaction_intents"]
                if i["intent_id"] == intent_id)


def fee_of(doc: dict[str, Any], profile_id: str, fee_id: str) -> dict[str, Any]:
    return d.require_fee(profile_of(doc, profile_id), fee_id)


def demand_of(doc: dict[str, Any], profile_id: str, demand_id: str) -> dict[str, Any]:
    return d.require_demand(profile_of(doc, profile_id), demand_id)


# ------------------------------------------------------------------- catalog


def test_family_registers_exactly_its_operations():
    mine = sorted(s.name for s in registry.all_specs()
                  if s.handler.__module__ == PIPELINE_OPS_MODULE)
    assert mine == sorted(OPERATIONS)
    for name in NOT_THIS_FAMILY:
        assert name not in mine


@pytest.mark.parametrize("name", OPERATIONS)
def test_operation_is_declared_for_a_form_and_a_model(name: str):
    spec = registry.get_spec(name)
    assert spec is not None
    assert spec.group == "pipeline"
    assert spec.summary.strip()
    assert not spec.kit
    for param, schema in spec.params.items():
        assert schema.get("description", "").strip(), f"{name}.{param} has no description"
    entry = spec.to_catalog()
    assert entry["arguments"]["additionalProperties"] is False
    if name != "create_pipeline":
        assert "pipeline_profile_id" in spec.required


def test_operations_name_the_codes_they_are_written_for():
    codes = {name: set(registry.get_spec(name).codes) for name in OPERATIONS}
    assert "E_PIPELINE_SCHEMA_VERSION_INVALID" in codes["create_pipeline"]
    assert "E_PIPELINE_PROFILE_DUPLICATE" in codes["create_profile"]
    assert {"E_PIPELINE_INTENT_ID_RESERVED", "E_SYNC_LEG_VALUE_DATE_INVALID",
            "E_VALUE_DATE_OFFSET_REQUIRED"} <= codes["add_destination"]
    assert "E_LEDGER_REF_NOT_FOUND" in codes["add_posting_rule"]
    assert "E_CLAIM_SOURCE_INVALID" in codes["add_asset_transfer"]
    assert "E_FEE_DRIVER_MISSING" in codes["add_fee"]
    assert "E_SETTLEMENT_DEMAND_DRIVER_MISSING" in codes["add_settlement_demand"]
    assert "E_CLAIM_SOURCE_INVALID" in codes["add_payment_policy"]
    assert "E_CLAIM_SOURCE_INVALID" in codes["add_ledger_map"]
    assert "E_NON_PAYMENT_PENALTY_ID_INVALID" in codes["add_non_payment_step"]


# ----------------------------- criterion 2: every operation on the default world

# (operation, setup batch, arguments, outcome). The outcome is "loads" (applied
# and the loader accepts the result), ("invalid", code) (applied; the draft is
# left with that hard error, which is allowed), or ("refused", reason).
_PROBE_CONTAINER = {"container_ref": "probe_container", "path_pattern": "[Container][{self_product}][Probe]"}
_PROBE_LEG = {"destination_role": "ctx.instrument.processor_services_product", "outgoing_intent_id": "Probe-Out"}

DEFAULT_WORLD_CASES: list[tuple[str, list[tuple[str, dict]], dict, Any]] = [
    ("create_pipeline", [], {}, ("refused", "nothing_to_change")),
    ("create_profile", [], {"pipeline_profile_id": "probe_pipeline"}, "loads"),
    ("create_profile", [], {"pipeline_profile_id": SCHEME}, ("refused", "id_in_use")),
    ("clone_profile", [], {"pipeline_profile_id": ISSUER, "new_pipeline_profile_id": "issuer_copy"}, "loads"),
    ("clone_profile", [], {"pipeline_profile_id": "no_such", "new_pipeline_profile_id": "x"}, ("refused", "not_found")),
    ("add_intent", [], {"pipeline_profile_id": SCHEME, "intent_id": "Probe-Intent", "destinations": [_PROBE_LEG]}, "loads"),
    ("add_intent", [], {"pipeline_profile_id": SCHEME, "intent_id": "Purchase-Clearing-Scheme"}, ("refused", "id_in_use")),
    ("update_intent", [],
     {"pipeline_profile_id": ACCEPT, "intent_id": "Spend-Clearing",
      "destinations": [{"destination_role": "acquirer_product", "outgoing_intent_id": "Purchase-Presentment"}]},
     "loads"),
    ("update_intent", [], {"pipeline_profile_id": ACCEPT, "intent_id": "Spend-Clearing"}, ("refused", "nothing_to_change")),
    ("add_destination", [("add_intent", {"pipeline_profile_id": SCHEME, "intent_id": "Probe-Intent"})],
     {"pipeline_profile_id": SCHEME, "intent_id": "Probe-Intent", **_PROBE_LEG}, "loads"),
    ("add_destination", [],
     {"pipeline_profile_id": SCHEME, "intent_id": "Purchase-Clearing-Scheme",
      "destination_role": "ctx.instrument", "outgoing_intent_id": "Spend"},
     ("refused", "reserved_id")),
    ("update_destination", [],
     {"pipeline_profile_id": ACCEPT, "intent_id": "Spend-Clearing", "destination_role": "acquirer_product",
      "outgoing_intent_id": "Purchase-Presentment", "amount_basis": "transaction_intent_amount",
      "clear": ["value_date_offset_days"]},
     "loads"),
    ("delete_destination", [], {"pipeline_profile_id": ACCEPT, "intent_id": "Return-Clearing", "index": 0}, "loads"),
    ("add_ledger", [], {"pipeline_profile_id": SCHEME, "ledger_ref": "probe_ledger", "path_pattern": "[Probe][{self_product}]"}, "loads"),
    ("add_ledger", [], {"pipeline_profile_id": SCHEME, "ledger_ref": "scheme_fee_receivable", "path_pattern": "[X]"}, ("refused", "id_in_use")),
    ("update_ledger", [], {"pipeline_profile_id": SCHEME, "ledger_ref": "scheme_fee_receivable", "normal_side": "debit"}, "loads"),
    ("add_posting_rule", [],
     {"pipeline_profile_id": SCHEME, "trigger_id": "Purchase-Clearing-Scheme",
      "source_ledger_ref": "scheme_fee_receivable", "destination_ledger_ref": "scheme_fee_receivable"},
     "loads"),
    ("add_posting_rule", [],
     {"pipeline_profile_id": SCHEME, "trigger_id": "Purchase-Clearing-Scheme",
      "source_ledger_ref": "no_such_ledger", "destination_ledger_ref": "scheme_fee_receivable"},
     ("invalid", "E_LEDGER_REF_NOT_FOUND")),
    ("update_posting_rule", [], {"pipeline_profile_id": SCHEME, "trigger_id": "fee_scheme_access", "value_date_offset_days": 6}, "loads"),
    ("delete_posting_rule", [], {"pipeline_profile_id": SCHEME, "trigger_id": "fee_scheme_access_refund"}, "loads"),
    ("add_container", [], {"pipeline_profile_id": SCHEME, **_PROBE_CONTAINER}, "loads"),
    ("update_container", [],
     {"pipeline_profile_id": SCHEME, "container_ref": "scheme_settlement_container",
      "path_pattern": "[Container][{self_product}][Settlement-2]"},
     "loads"),
    ("update_container", [], {"pipeline_profile_id": SCHEME, "container_ref": "no_such", "path_pattern": "[X]"}, ("refused", "not_found")),
    ("add_asset_transfer", [],
     {"pipeline_profile_id": ISSUER, "trigger_id": "Refund-Clearing-Issuer",
      "source_claim": claim("settlement"), "destination_claim": claim("fees")},
     "loads"),
    ("update_asset_transfer", [],
     {"pipeline_profile_id": ISSUER, "trigger_id": "fee_issuer_cardholder_2pct", "clear": ["value_date_offset_days"]},
     "loads"),
    ("delete_asset_transfer", [], {"pipeline_profile_id": ISSUER, "trigger_id": "fee_issuer_cardholder_2pct"}, "loads"),
    ("add_fee_sequence", [], {"pipeline_profile_id": SCHEME, "sequence_id": "probe_fee_sequence"}, "loads"),
    ("add_fee", [],
     {"pipeline_profile_id": SCHEME, "sequence_id": "scheme_fee_sequence", "fee_id": "fee_probe",
      "trigger_ids": ["Purchase-Clearing-Scheme"], "beneficiary_role": "self_agent",
      "beneficiary_product_role": "self_product", "payer_role": "ctx.instrument",
      "settlement_value_date_policy": "next_month_day_plus_x", "settlement_value_date_offset_days": 5,
      "count_cost": {"amount": 0.02, "currency": "USD"}},
     "loads"),
    ("update_fee", [], {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access", "amount_percentage": 0.002}, "loads"),
    ("add_settlement_demand_sequence", [], {"pipeline_profile_id": SCHEME, "sequence_id": "probe_demand_sequence"}, "loads"),
    ("add_settlement_demand", [],
     {"pipeline_profile_id": SCHEME, "sequence_id": "scheme_settlement_demand_sequence",
      "settlement_demand_id": "sd_probe", "trigger_ids": ["Refund-Clearing-Scheme"],
      "creditor_role": "ctx.instrument", "debtor_role": "self_agent",
      "invoice_issue_date_policy": "same_day", "payment_due_date_policy": "same_day",
      "amount_percentage": 0.5},
     "loads"),
    ("update_settlement_demand", [], {"pipeline_profile_id": SCHEME, "settlement_demand_id": "sd_scheme_refund_clearing", "netting": False}, "loads"),
    ("add_payment_policy", [("add_container", {"pipeline_profile_id": ACQUIRER, **_PROBE_CONTAINER})],
     {"pipeline_profile_id": ACQUIRER, "applies_to_category": "fee", "source_container_ref": "probe_container"},
     "loads"),
    ("add_payment_policy", [],
     {"pipeline_profile_id": SCHEME, "applies_to_category": "fee", "source_container_ref": "scheme_settlement_container"},
     ("refused", "id_in_use")),
    ("update_payment_policy", [], {"pipeline_profile_id": SCHEME, "applies_to_category": "fee", "grace_ticks": 2}, "loads"),
    # The scheme receives its fees where this policy points (ADR-0008 decision
    # 81): removing it is applied, and the loader then names the missing receipt.
    ("delete_payment_policy", [], {"pipeline_profile_id": SCHEME, "applies_to_category": "fee"}, ("invalid", "E_CREDITOR_RECEIPT_MISSING")),
    ("add_ledger_map", [],
     {"pipeline_profile_id": SCHEME, "ledger_ref": "scheme_fee_receivable",
      "container_ref": "scheme_settlement_container", "mapping_mode": "aggregate"},
     "loads"),
    ("update_ledger_map", [], {"pipeline_profile_id": ISSUER, "ledger_ref": "settlement_funds", "mapping_mode": "one_to_one"}, "loads"),
    ("delete_ledger_map", [], {"pipeline_profile_id": ISSUER, "ledger_ref": "settlement_funds"}, "loads"),
    ("add_non_payment_step", [],
     {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access_refund", "event_type": "warning",
      "date_policy": "same_day", "text": "Second notice."},
     "loads"),
    ("update_non_payment_step", [], {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access", "index": 2, "date_offset_days": 25}, "loads"),
    ("delete_non_payment_step", [], {"pipeline_profile_id": SCHEME, "settlement_demand_id": "sd_scheme_purchase_clearing", "index": 0}, "loads"),
]


def test_default_world_cases_cover_every_operation():
    assert {case[0] for case in DEFAULT_WORLD_CASES} == set(OPERATIONS)


@pytest.mark.parametrize(
    "name, setup, args, outcome", DEFAULT_WORLD_CASES,
    ids=[f"{c[0]}-{i}" for i, c in enumerate(DEFAULT_WORLD_CASES)])
def test_default_world_case(default_world, name, setup, args, outcome):
    before = copy.deepcopy(default_world)
    ops = batch(*setup, (name, args))
    if isinstance(outcome, tuple) and outcome[0] == "refused":
        with pytest.raises(OperationError) as caught:
            registry.run_batch(default_world, ops)
        assert caught.value.reason == outcome[1]
        assert caught.value.operation == name
        assert caught.value.index == len(setup)
    else:
        ctx = registry.run_batch(default_world, ops)
        assert ctx.doc != before, f"{name} changed nothing"
        assert not ctx.money_facts, "this family writes no opening amount"
        if outcome == "loads":
            assert_loads(ctx.doc)
        else:
            assert outcome[0] == "invalid"
            assert outcome[1] in error_codes(ctx.doc)
    assert default_world == before, "a preview never changes the document it is given"


# ------------------------------------------------------ pipeline and profiles


def test_create_pipeline_adds_the_v3_runtime_section_once():
    doc = d.parse_yaml(BLANK_V3)
    del doc["pipeline"]
    out = apply(doc, ("create_pipeline", {}))
    assert out["pipeline"] == {"pipeline_schema_version": "v3_runtime", "pipeline_profiles": []}
    assert refusal(out, ("create_pipeline", {})).reason == "nothing_to_change"


def test_profile_operations_need_the_pipeline_section():
    doc = d.parse_yaml(BLANK_V3)
    del doc["pipeline"]
    err = refusal(doc, ("create_profile", {"pipeline_profile_id": "p"}))
    assert err.reason == "missing_companion"
    assert err.details["companion"] == "create_pipeline"
    err = refusal(doc, ("add_ledger", {"pipeline_profile_id": "p", "ledger_ref": "l", "path_pattern": "[L]"}))
    assert err.reason == "missing_companion"
    out = apply(doc, ("create_pipeline", {}), ("create_profile", {"pipeline_profile_id": "p"}))
    assert [p["pipeline_profile_id"] for p in d.profiles(out)] == ["p"]


def test_create_profile_writes_the_id_and_empty_rule_lists():
    out = apply(d.parse_yaml(BLANK_V3), ("create_profile", {"pipeline_profile_id": "rail"}))
    profile = profile_of(out, "rail")
    assert list(profile) == [
        "pipeline_profile_id", "transaction_intents", "ledger_construction", "posting_rules",
        "value_container_construction", "asset_transfer_rules", "fee_sequences",
        "settlement_demand_sequences", "settlement_payment_policies", "ledger_value_container_map",
    ]
    assert all(profile[key] == [] for key in profile if key != "pipeline_profile_id")
    PipelineProfileConfig.model_validate(profile)
    err = refusal(out, ("create_profile", {"pipeline_profile_id": "rail"}))
    assert err.reason == "id_in_use"
    assert err.details["codes"] == ["E_PIPELINE_PROFILE_DUPLICATE"]
    assert refusal(out, ("create_profile", {"pipeline_profile_id": " "})).reason == "invalid_argument"


def test_clone_profile_is_a_deep_copy_under_the_new_id(world):
    out = apply(world, ("clone_profile", {"pipeline_profile_id": SCHEME, "new_pipeline_profile_id": "scheme_two"}))
    source, clone = profile_of(out, SCHEME), profile_of(out, "scheme_two")
    assert {k: v for k, v in clone.items() if k != "pipeline_profile_id"} == \
        {k: v for k, v in source.items() if k != "pipeline_profile_id"}
    assert clone["fee_sequences"] is not source["fee_sequences"]
    assert source == profile_of(world, SCHEME)
    # A later edit of the copy leaves the source alone.
    out = apply(out, ("update_fee", {"pipeline_profile_id": "scheme_two", "fee_id": "fee_scheme_access",
                                      "amount_percentage": 0.5}))
    assert fee_of(out, SCHEME, "fee_scheme_access")["amount_percentage"] == 0.0015
    assert fee_of(out, "scheme_two", "fee_scheme_access")["amount_percentage"] == 0.5
    assert_loads(out)
    err = refusal(world, ("clone_profile", {"pipeline_profile_id": SCHEME, "new_pipeline_profile_id": ISSUER}))
    assert err.reason == "id_in_use"


def test_every_other_operation_refuses_an_unknown_profile(world):
    for name in OPERATIONS:
        if name in ("create_pipeline", "create_profile", "clone_profile"):
            continue
        spec = registry.get_spec(name)
        args: dict[str, Any] = {"pipeline_profile_id": "no_such_profile"}
        for required in spec.required:
            if required == "pipeline_profile_id":
                continue
            schema = spec.params[required]
            if "enum" in schema:
                args[required] = schema["enum"][0]
            elif schema.get("type") == "integer":
                args[required] = 0
            else:
                args[required] = "x"
        err = refusal(world, (name, args))
        assert err.reason == "not_found", name
        assert err.details["kind"] == "pipeline profile"


def test_unknown_and_missing_arguments_are_refused_before_the_handler(world):
    err = refusal(world, ("add_ledger", {"pipeline_profile_id": SCHEME, "ledger_ref": "l", "path_pattern": "[L]", "side": "debit"}))
    assert err.reason == "unknown_argument"
    err = refusal(world, ("add_ledger", {"pipeline_profile_id": SCHEME, "ledger_ref": "l"}))
    assert err.reason == "missing_argument"
    err = refusal(world, ("add_ledger", {"pipeline_profile_id": SCHEME, "ledger_ref": "l", "path_pattern": "[L]", "normal_side": "left"}))
    assert err.reason == "invalid_argument"


# ------------------------------------------------------- intents, destinations


def test_add_intent_defaults_a_destination_to_same_day(world):
    out = apply(world, ("add_intent", {
        "pipeline_profile_id": ACQUIRER, "intent_id": "Probe-In",
        "destinations": [{"destination_role": "ctx.instrument.scheme_access_product", "outgoing_intent_id": "Probe-Out"}],
    }))
    assert intent_of(out, ACQUIRER, "Probe-In") == {
        "intent_id": "Probe-In",
        "destinations": [{
            "destination_role": "ctx.instrument.scheme_access_product",
            "outgoing_intent_id": "Probe-Out",
            "value_date_policy": "same_day",
        }],
    }
    terminal = apply(world, ("add_intent", {"pipeline_profile_id": ACQUIRER, "intent_id": "Probe-End"}))
    assert intent_of(terminal, ACQUIRER, "Probe-End") == {"intent_id": "Probe-End", "destinations": []}
    assert_loads(terminal)


def test_incoming_intent_may_be_a_reserved_id_but_an_outgoing_one_may_not(world):
    # A profile matches the reserved ids as incoming intents (the default world does).
    out = apply(world, ("add_intent", {"pipeline_profile_id": ACQUIRER, "intent_id": "Spend-Authorization"}))
    assert intent_of(out, ACQUIRER, "Spend-Authorization")["destinations"] == []
    for reserved in RESERVED_INTENT_IDS:
        err = refusal(world, ("add_destination", {
            "pipeline_profile_id": ACQUIRER, "intent_id": "Purchase-Presentment",
            "destination_role": "ctx.instrument", "outgoing_intent_id": reserved}))
        assert err.reason == "reserved_id", reserved
        assert err.details["codes"] == ["E_PIPELINE_INTENT_ID_RESERVED"]
    err = refusal(world, ("add_intent", {
        "pipeline_profile_id": ACQUIRER, "intent_id": "Probe-In",
        "destinations": [{"destination_role": "ctx.instrument", "outgoing_intent_id": "Spend-Clearing"}]}))
    assert err.reason == "reserved_id"
    err = refusal(world, ("update_destination", {
        "pipeline_profile_id": ACQUIRER, "intent_id": "Purchase-Presentment", "index": 0,
        "new_outgoing_intent_id": "Withdraw"}))
    assert err.reason == "reserved_id"


def test_synchronous_destination_uses_same_day(world):
    base = {"pipeline_profile_id": ACQUIRER, "intent_id": "Purchase-Presentment",
            "destination_role": "ctx.instrument", "outgoing_intent_id": "Probe-Out"}
    err = refusal(world, ("add_destination", {**base, "value_date_policy": "next_day_plus_x", "value_date_offset_days": 1}))
    assert err.reason == "invalid_argument"
    assert err.details["codes"] == ["E_SYNC_LEG_VALUE_DATE_INVALID"]
    err = refusal(world, ("add_destination", {
        **base, "routing_completion_mode": "synchronous", "value_date_policy": "next_working_day_plus_x",
        "value_date_offset_days": 0}))
    assert err.details["codes"] == ["E_SYNC_LEG_VALUE_DATE_INVALID"]
    # An asynchronous leg may carry a later value date, with its offset.
    err = refusal(world, ("add_destination", {
        **base, "routing_completion_mode": "asynchronous", "value_date_policy": "next_day_plus_x"}))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == ["value_date_offset_days"]
    assert err.details["codes"] == ["E_VALUE_DATE_OFFSET_REQUIRED"]
    out = apply(world, ("add_destination", {
        **base, "routing_completion_mode": "asynchronous", "value_date_policy": "next_day_plus_x",
        "value_date_offset_days": 2}))
    leg = intent_of(out, ACQUIRER, "Purchase-Presentment")["destinations"][-1]
    assert list(leg) == ["destination_role", "outgoing_intent_id", "value_date_policy",
                         "value_date_offset_days", "routing_completion_mode"]
    # Turning an existing synchronous leg's policy away from same_day is refused too.
    err = refusal(world, ("update_destination", {
        "pipeline_profile_id": ACQUIRER, "intent_id": "Purchase-Presentment", "index": 0,
        "value_date_policy": "next_day_plus_x"}))
    assert err.details["codes"] == ["E_SYNC_LEG_VALUE_DATE_INVALID"]
    # ... and allowed once the leg is asynchronous in the same call.
    out = apply(world, ("update_destination", {
        "pipeline_profile_id": ACQUIRER, "intent_id": "Purchase-Presentment", "index": 0,
        "value_date_policy": "next_day_plus_x", "value_date_offset_days": 1,
        "routing_completion_mode": "asynchronous"}))
    leg = intent_of(out, ACQUIRER, "Purchase-Presentment")["destinations"][0]
    assert (leg["value_date_policy"], leg["value_date_offset_days"], leg["routing_completion_mode"]) == \
        ("next_day_plus_x", 1, "asynchronous")


def test_destination_is_addressed_by_its_natural_key_or_its_index(world):
    key = {"pipeline_profile_id": ACCEPT, "intent_id": "Spend-Authorization"}
    natural = {"destination_role": "acquirer_product", "outgoing_intent_id": "Purchase-Authorization-Acquirer"}
    by_key = apply(world, ("update_destination", {**key, **natural, "currency_mode": "fx_convert"}))
    by_index = apply(world, ("update_destination", {**key, "index": 0, "currency_mode": "fx_convert"}))
    assert by_key == by_index
    assert intent_of(by_key, ACCEPT, "Spend-Authorization")["destinations"][0]["currency_mode"] == "fx_convert"

    assert refusal(world, ("update_destination", {**key, "currency_mode": "inherit"})).reason == "invalid_argument"
    assert refusal(world, ("update_destination", {**key, **natural, "index": 0, "currency_mode": "inherit"})).reason == "invalid_argument"
    assert refusal(world, ("update_destination", {**key, "destination_role": "acquirer_product", "currency_mode": "inherit"})).reason == "invalid_argument"
    assert refusal(world, ("update_destination", {**key, "index": 4, "currency_mode": "inherit"})).reason == "not_found"
    assert refusal(world, ("update_destination", {**key, "destination_role": "acquirer_product", "outgoing_intent_id": "Nope", "currency_mode": "inherit"})).reason == "not_found"
    assert refusal(world, ("update_destination", {**key, **natural})).reason == "nothing_to_change"
    assert refusal(world, ("update_destination", {"pipeline_profile_id": ACCEPT, "intent_id": "Nope", "index": 0, "currency_mode": "inherit"})).reason == "not_found"
    err = refusal(world, ("update_destination", {**key, **natural, "currency_mode": "inherit", "clear": ["currency_mode"]}))
    assert err.reason == "invalid_argument"


def test_destination_rename_and_duplicate(world):
    key = {"pipeline_profile_id": ACCEPT, "intent_id": "Spend-Authorization"}
    out = apply(
        world,
        ("add_destination", {**key, "destination_role": "acquirer_product", "outgoing_intent_id": "Probe-Copy"}),
        ("update_destination", {**key, "index": 1, "new_destination_role": "ctx.instrument",
                                "new_outgoing_intent_id": "Probe-Moved"}),
    )
    legs = intent_of(out, ACCEPT, "Spend-Authorization")["destinations"]
    assert [(leg["destination_role"], leg["outgoing_intent_id"]) for leg in legs] == [
        ("acquirer_product", "Purchase-Authorization-Acquirer"), ("ctx.instrument", "Probe-Moved")]
    # The same role and outgoing id twice in one intent could not be addressed.
    err = refusal(world, ("add_destination", {
        **key, "destination_role": "acquirer_product", "outgoing_intent_id": "Purchase-Authorization-Acquirer"}))
    assert err.reason == "id_in_use"
    err = refusal(
        world,
        ("add_destination", {**key, "destination_role": "acquirer_product", "outgoing_intent_id": "Probe-Copy"}),
        ("update_destination", {**key, "index": 1, "new_outgoing_intent_id": "Purchase-Authorization-Acquirer"}),
    )
    assert err.reason == "id_in_use"
    assert err.index == 1


def test_update_intent_replaces_the_destinations_list(world):
    out = apply(world, ("update_intent", {
        "pipeline_profile_id": ACCEPT, "intent_id": "Return-Clearing",
        "destinations": [
            {"destination_role": "acquirer_product", "outgoing_intent_id": "Refund-Presentment"},
            {"destination_role": "acquirer_product", "outgoing_intent_id": "Refund-Advice",
             "routing_completion_mode": "asynchronous", "value_date_policy": "next_day_plus_x",
             "value_date_offset_days": 1},
        ]}))
    legs = intent_of(out, ACCEPT, "Return-Clearing")["destinations"]
    assert [leg["outgoing_intent_id"] for leg in legs] == ["Refund-Presentment", "Refund-Advice"]
    assert legs[0] == {"destination_role": "acquirer_product", "outgoing_intent_id": "Refund-Presentment",
                       "value_date_policy": "same_day"}
    cleared = apply(world, ("update_intent", {"pipeline_profile_id": ACCEPT, "intent_id": "Return-Clearing", "destinations": []}))
    assert intent_of(cleared, ACCEPT, "Return-Clearing")["destinations"] == []
    err = refusal(world, ("update_intent", {
        "pipeline_profile_id": ACCEPT, "intent_id": "Return-Clearing",
        "destinations": [{"destination_role": "acquirer_product", "outgoing_intent_id": "X", "leg_kind": "sync"}]}))
    assert err.reason == "unknown_argument"
    err = refusal(world, ("update_intent", {
        "pipeline_profile_id": ACCEPT, "intent_id": "Return-Clearing",
        "destinations": [{"destination_role": "acquirer_product"}]}))
    assert err.reason == "invalid_argument"
    err = refusal(world, ("update_intent", {
        "pipeline_profile_id": ACCEPT, "intent_id": "Return-Clearing",
        "destinations": [{"destination_role": "a", "outgoing_intent_id": "X"},
                         {"destination_role": "a", "outgoing_intent_id": "X"}]}))
    assert err.reason == "id_in_use"


def test_delete_destination_names_what_it_removes(world):
    ctx = run(world, ("delete_destination", {
        "pipeline_profile_id": ACCEPT, "intent_id": "Spend-Clearing",
        "destination_role": "acquirer_product", "outgoing_intent_id": "Purchase-Presentment",
        "on_reference": "refuse"}))
    assert intent_of(ctx.doc, ACCEPT, "Spend-Clearing")["destinations"] == []
    assert ctx.removed == [{
        "kind": "destination", "id": "acquirer_product / Purchase-Presentment",
        "path": f"pipeline.pipeline_profiles[{ACCEPT}].transaction_intents[Spend-Clearing].destinations[0]",
        "why": "deleted by delete_destination", "operation": "delete_destination"}]
    assert refusal(ctx.doc, ("delete_destination", {
        "pipeline_profile_id": ACCEPT, "intent_id": "Spend-Clearing", "index": 0})).reason == "not_found"


# ------------------------------------------------------ ledgers, posting rules


def test_ledger_add_and_update(world):
    out = apply(
        world,
        ("add_ledger", {"pipeline_profile_id": SCHEME, "ledger_ref": "scheme_income",
                        "path_pattern": "[Income][{self_product}]", "normal_side": "credit"}),
        ("update_ledger", {"pipeline_profile_id": SCHEME, "ledger_ref": "scheme_income",
                           "path_pattern": "[Income][{self_product}][Fees]", "clear": ["normal_side"]}),
    )
    assert profile_of(out, SCHEME)["ledger_construction"][-1] == {
        "ledger_ref": "scheme_income", "path_pattern": "[Income][{self_product}][Fees]"}
    assert_loads(out)
    assert refusal(world, ("update_ledger", {"pipeline_profile_id": SCHEME, "ledger_ref": "scheme_fee_receivable"})).reason == "nothing_to_change"
    assert refusal(world, ("update_ledger", {"pipeline_profile_id": SCHEME, "ledger_ref": "nope", "normal_side": "debit"})).reason == "not_found"
    assert refusal(world, ("add_ledger", {"pipeline_profile_id": SCHEME, "ledger_ref": "", "path_pattern": "[L]"})).reason == "invalid_argument"
    # The same ref in another profile is not taken.
    assert_loads(apply(world, ("add_ledger", {"pipeline_profile_id": ACQUIRER, "ledger_ref": "scheme_fee_receivable", "path_pattern": "[L]"})))


def test_posting_rule_add_defaults_and_plus_x_offset(world):
    base = {"pipeline_profile_id": ISSUER, "trigger_id": "Withdraw",
            "source_ledger_ref": "customer_funds", "destination_ledger_ref": "own_funds"}
    out = apply(world, ("add_posting_rule", base))
    assert profile_of(out, ISSUER)["posting_rules"][-1] == {
        "trigger_id": "Withdraw", "source_ledger_ref": "customer_funds",
        "destination_ledger_ref": "own_funds", "value_date_policy": "same_day"}
    err = refusal(world, ("add_posting_rule", {**base, "value_date_policy": "next_month_day_plus_x"}))
    assert err.reason == "missing_required_field"
    assert err.details == {"codes": ["E_VALUE_DATE_OFFSET_REQUIRED"], "missing": ["value_date_offset_days"]}
    out = apply(world, ("add_posting_rule", {**base, "amount_basis": "fee_amount",
                                             "value_date_policy": "next_month_day_plus_x", "value_date_offset_days": 0}))
    assert list(profile_of(out, ISSUER)["posting_rules"][-1]) == [
        "trigger_id", "source_ledger_ref", "destination_ledger_ref", "amount_basis",
        "value_date_policy", "value_date_offset_days"]


def test_posting_rule_is_addressed_by_trigger_occurrence_or_index(world):
    # Two rules of the scheme profile post on the same trigger after this.
    doc = apply(world, ("add_posting_rule", {
        "pipeline_profile_id": SCHEME, "trigger_id": "fee_scheme_access",
        "source_ledger_ref": "scheme_fee_receivable", "destination_ledger_ref": "scheme_fee_receivable"}))
    rules = profile_of(doc, SCHEME)["posting_rules"]
    assert [r["trigger_id"] for r in rules] == ["fee_scheme_access", "fee_scheme_access_refund", "fee_scheme_access"]

    err = refusal(doc, ("update_posting_rule", {"pipeline_profile_id": SCHEME, "trigger_id": "fee_scheme_access", "amount_basis": "x"}))
    assert err.reason == "invalid_argument"
    assert err.details["indexes"] == [0, 2]

    second = apply(doc, ("update_posting_rule", {
        "pipeline_profile_id": SCHEME, "trigger_id": "fee_scheme_access", "occurrence": 1,
        "new_trigger_id": "Purchase-Clearing-Scheme", "amount_basis": "transaction_intent_amount"}))
    by_index = apply(doc, ("update_posting_rule", {
        "pipeline_profile_id": SCHEME, "index": 2,
        "new_trigger_id": "Purchase-Clearing-Scheme", "amount_basis": "transaction_intent_amount"}))
    assert second == by_index
    assert profile_of(second, SCHEME)["posting_rules"][2]["trigger_id"] == "Purchase-Clearing-Scheme"
    assert profile_of(second, SCHEME)["posting_rules"][0] == rules[0]
    assert_loads(second)

    locate = {"pipeline_profile_id": SCHEME, "amount_basis": "x"}
    assert refusal(doc, ("update_posting_rule", locate)).reason == "invalid_argument"
    assert refusal(doc, ("update_posting_rule", {**locate, "trigger_id": "fee_scheme_access", "index": 0})).reason == "invalid_argument"
    assert refusal(doc, ("update_posting_rule", {**locate, "index": 0, "occurrence": 0})).reason == "invalid_argument"
    assert refusal(doc, ("update_posting_rule", {**locate, "index": 3})).reason == "not_found"
    assert refusal(doc, ("update_posting_rule", {**locate, "trigger_id": "nope"})).reason == "not_found"
    assert refusal(doc, ("update_posting_rule", {**locate, "trigger_id": "fee_scheme_access", "occurrence": 2})).reason == "not_found"
    assert refusal(doc, ("update_posting_rule", {"pipeline_profile_id": SCHEME, "index": 0})).reason == "nothing_to_change"

    # A plus_x rule cannot lose its offset; a same_day rule can.
    err = refusal(doc, ("update_posting_rule", {"pipeline_profile_id": SCHEME, "index": 0, "clear": ["value_date_offset_days"]}))
    assert err.reason == "missing_required_field"
    out = apply(doc, ("update_posting_rule", {"pipeline_profile_id": SCHEME, "index": 0,
                                              "value_date_policy": "same_day", "clear": ["value_date_offset_days"]}))
    assert "value_date_offset_days" not in profile_of(out, SCHEME)["posting_rules"][0]

    ctx = run(doc, ("delete_posting_rule", {"pipeline_profile_id": SCHEME, "trigger_id": "fee_scheme_access", "occurrence": 1}))
    assert [r["trigger_id"] for r in profile_of(ctx.doc, SCHEME)["posting_rules"]] == ["fee_scheme_access", "fee_scheme_access_refund"]
    assert ctx.removed[0]["path"] == f"pipeline.pipeline_profiles[{SCHEME}].posting_rules[2]"
    assert ctx.removed[0]["kind"] == "posting rule"


# -------------------------------------------------- containers, asset transfers


def test_container_add_and_update(world):
    out = apply(
        world,
        ("add_container", {"pipeline_profile_id": ACQUIRER, "container_ref": "acquirer_vault",
                           "path_pattern": "[Container][{self_product}][Vault]"}),
        ("update_container", {"pipeline_profile_id": ACQUIRER, "container_ref": "acquirer_vault",
                              "path_pattern": "[Container][{self_product}][Vault-2]"}),
    )
    assert profile_of(out, ACQUIRER)["value_container_construction"] == [
        {"container_ref": "acquirer_vault", "path_pattern": "[Container][{self_product}][Vault-2]"}]
    assert_loads(out)
    err = refusal(world, ("add_container", {"pipeline_profile_id": ISSUER, "container_ref": "customer_funds_container", "path_pattern": "[C]"}))
    assert err.reason == "id_in_use"
    assert refusal(world, ("update_container", {"pipeline_profile_id": ISSUER, "container_ref": "customer_funds_container"})).reason == "nothing_to_change"
    # A path the loader rejects is still written: the draft may be invalid.
    retired = apply(world, ("update_container", {"pipeline_profile_id": SCHEME, "container_ref": "scheme_settlement_container",
                                                 "path_pattern": "[Container][{ctx.pop}]"}))
    assert "E_BALANCE_CONTAINER_INVALID" in error_codes(retired)


def test_asset_transfer_each_side_is_exactly_one_end(world):
    base = {"pipeline_profile_id": ISSUER, "trigger_id": "Refund-Clearing-Issuer"}
    cases = [
        {"destination_container_ref": "customer_funds_container"},                       # no source
        {"source_claim": claim("settlement")},                                            # no destination
        {"source_claim": claim("settlement"), "source_container_ref": "customer_funds_container",
         "destination_claim": claim("fees")},                                            # both sources
        {"source_claim": claim("settlement"), "destination_claim": claim("fees"),
         "destination_container_ref": "customer_funds_container"},                       # both destinations
    ]
    for ends in cases:
        err = refusal(world, ("add_asset_transfer", {**base, **ends}))
        assert err.reason == "invalid_argument", ends
        assert err.details["codes"] == ["E_CLAIM_SOURCE_INVALID"]
    err = refusal(world, ("add_asset_transfer", {**base, "source_claim": {"custodian_role": "correspondent_product"},
                                                 "destination_container_ref": "customer_funds_container"}))
    assert err.reason == "invalid_argument"  # a claim end is both keys; the registry says so
    err = refusal(world, ("add_asset_transfer", {
        **base, "source_claim": claim("settlement"), "destination_container_ref": "customer_funds_container",
        "value_date_policy": "next_working_day_plus_x"}))
    assert err.reason == "missing_required_field"
    assert err.details["codes"] == ["E_VALUE_DATE_OFFSET_REQUIRED"]

    out = apply(world, ("add_asset_transfer", {
        **base, "source_claim": claim("settlement"), "destination_container_ref": "customer_funds_container",
        "amount_basis": "transaction_intent_amount"}))
    assert profile_of(out, ISSUER)["asset_transfer_rules"][-1] == {
        "trigger_id": "Refund-Clearing-Issuer", "source_claim": claim("settlement"),
        "destination_container_ref": "customer_funds_container",
        "amount_basis": "transaction_intent_amount", "value_date_policy": "same_day"}
    assert_loads(out)


def test_update_asset_transfer_switches_an_end(world):
    address = {"pipeline_profile_id": ISSUER, "trigger_id": "fee_issuer_cardholder_2pct"}
    before = next(r for r in profile_of(world, ISSUER)["asset_transfer_rules"]
                  if r["trigger_id"] == "fee_issuer_cardholder_2pct")
    assert "source_claim" in before and "destination_claim" in before

    out = apply(world, ("update_asset_transfer", {**address, "destination_container_ref": "customer_funds_cash_container"}))
    rule = next(r for r in profile_of(out, ISSUER)["asset_transfer_rules"] if r["trigger_id"] == "fee_issuer_cardholder_2pct")
    assert "destination_claim" not in rule
    assert rule["destination_container_ref"] == "customer_funds_cash_container"
    assert rule["source_claim"] == before["source_claim"]
    assert list(rule)[:3] == ["trigger_id", "source_claim", "destination_container_ref"]

    back = apply(out, ("update_asset_transfer", {**address, "destination_claim": claim("fees")}))
    assert back == world

    err = refusal(world, ("update_asset_transfer", {**address, "source_container_ref": "customer_funds_container",
                                                    "source_claim": claim("fees")}))
    assert err.reason == "invalid_argument"
    assert err.details["codes"] == ["E_CLAIM_SOURCE_INVALID"]
    assert refusal(world, ("update_asset_transfer", address)).reason == "nothing_to_change"
    err = refusal(world, ("update_asset_transfer", {**address, "value_date_policy": "next_day_plus_x",
                                                    "clear": ["value_date_offset_days"]}))
    assert err.reason == "missing_required_field"
    renamed = apply(world, ("update_asset_transfer", {**address, "new_trigger_id": "Refund-Clearing-Issuer"}))
    triggers = [r["trigger_id"] for r in profile_of(renamed, ISSUER)["asset_transfer_rules"]]
    assert triggers.count("Refund-Clearing-Issuer") == 2 and "fee_issuer_cardholder_2pct" not in triggers


def test_delete_asset_transfer(world):
    count = len(profile_of(world, ISSUER)["asset_transfer_rules"])
    ctx = run(world, ("delete_asset_transfer", {"pipeline_profile_id": ISSUER, "index": 0, "on_reference": "cascade"}))
    assert len(profile_of(ctx.doc, ISSUER)["asset_transfer_rules"]) == count - 1
    assert ctx.removed[0]["kind"] == "asset transfer"
    assert ctx.removed[0]["id"] == profile_of(world, ISSUER)["asset_transfer_rules"][0]["trigger_id"]
    assert refusal(world, ("delete_asset_transfer", {"pipeline_profile_id": ISSUER, "index": count})).reason == "not_found"
    assert refusal(world, ("delete_asset_transfer", {"pipeline_profile_id": ACQUIRER, "trigger_id": "x"})).reason == "not_found"


# ------------------------------------------------------------------------ fees

_FEE = {
    "pipeline_profile_id": SCHEME, "sequence_id": "scheme_fee_sequence", "fee_id": "fee_probe",
    "trigger_ids": ["Purchase-Clearing-Scheme"], "beneficiary_role": "self_agent",
    "beneficiary_product_role": "self_product", "payer_role": "ctx.instrument",
    "settlement_value_date_policy": "same_day",
}


def test_add_fee_needs_its_sequence_a_free_id_and_a_driver(world):
    err = refusal(world, ("add_fee", {**_FEE, "sequence_id": "no_such_sequence", "amount_percentage": 0.01}))
    assert err.reason == "missing_companion"
    assert err.details["companion"] == "add_fee_sequence"

    err = refusal(world, ("add_fee", _FEE))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == ["count_cost", "amount_percentage", "formula_ref"]
    assert err.details["codes"] == ["E_FEE_DRIVER_MISSING"]

    for taken, used_by in (("fee_scheme_access", "fee"), ("sd_scheme_refund_clearing", "settlement demand"),
                           ("fee_scheme_missed_settlement", "penalty_fee_id")):
        err = refusal(world, ("add_fee", {**_FEE, "fee_id": taken, "amount_percentage": 0.01}))
        assert err.reason == "id_in_use", taken
        assert err.details["used_by"] == used_by
    assert err.details["codes"] == ["E_NON_PAYMENT_PENALTY_ID_INVALID"]

    err = refusal(world, ("add_fee", {k: v for k, v in _FEE.items() if k != "settlement_value_date_policy"}))
    assert err.reason == "missing_argument"

    for policy_field, offset_field in (
            ("settlement_value_date_policy", "settlement_value_date_offset_days"),
            ("invoice_issue_date_policy", "invoice_issue_date_offset_days"),
            ("payment_due_date_policy", "payment_due_date_offset_days")):
        err = refusal(world, ("add_fee", {**_FEE, "formula_ref": "f", policy_field: "next_month_day_plus_x"}))
        assert err.reason == "missing_required_field", policy_field
        assert err.details == {"codes": ["E_VALUE_DATE_OFFSET_REQUIRED"], "missing": [offset_field]}


def test_add_fee_in_a_new_sequence_loads_and_keeps_chapter_40_order(world):
    out = apply(
        world,
        ("add_fee_sequence", {"pipeline_profile_id": SCHEME, "sequence_id": "scheme_extra_fees"}),
        ("add_fee", {
            **_FEE, "sequence_id": "scheme_extra_fees",
            "invoice_issue_date_policy": "next_month_day_plus_x", "invoice_issue_date_offset_days": 0,
            "payment_due_date_policy": "next_month_day_plus_x", "payment_due_date_offset_days": 5,
            "settlement_value_date_policy": "next_month_day_plus_x", "settlement_value_date_offset_days": 5,
            "settlement_trigger_event": "invoice_transaction_event",
            "count_cost": {"amount": 0.03, "currency": "USD"}, "amount_percentage": 0.001,
            "non_payment_sequence": [
                {"event_type": "warning", "date_policy": "same_day", "text": "Probe fee is overdue."},
                {"text": "Probe late charge.", "event_type": "penalty", "date_policy": "next_day_plus_x",
                 "date_offset_days": 3, "penalty_fee_id": "fee_probe_late",
                 "fixed_amount": {"amount": 25.0, "currency": "USD"}},
            ],
        }),
    )
    sequence = profile_of(out, SCHEME)["fee_sequences"][-1]
    assert sequence["sequence_id"] == "scheme_extra_fees"
    fee = sequence["fees"][0]
    assert list(fee) == [
        "fee_id", "trigger_ids", "beneficiary_role", "beneficiary_product_role", "payer_role",
        "invoice_issue_date_policy", "invoice_issue_date_offset_days", "payment_due_date_policy",
        "payment_due_date_offset_days", "settlement_value_date_policy",
        "settlement_value_date_offset_days", "settlement_trigger_event", "count_cost",
        "amount_percentage", "non_payment_sequence"]
    assert list(fee["non_payment_sequence"][1]) == [
        "event_type", "date_policy", "date_offset_days", "text", "penalty_fee_id", "fixed_amount"]
    assert_loads(out)
    assert refusal(out, ("add_fee_sequence", {"pipeline_profile_id": SCHEME, "sequence_id": "scheme_extra_fees"})).reason == "id_in_use"
    # A fee id is taken across the sequences of the profile.
    assert refusal(out, ("add_fee", {**_FEE, "amount_percentage": 0.1})).reason == "id_in_use"


def test_add_fee_checks_its_non_payment_sequence(world):
    step = {"event_type": "penalty", "date_policy": "same_day", "text": "Late.", "amount_percentage": 0.01}
    err = refusal(world, ("add_fee", {**_FEE, "amount_percentage": 0.01, "non_payment_sequence": [step]}))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == ["penalty_fee_id"]
    # The penalty id may not be the fee's own id, nor another contract id of the profile.
    for penalty_id in ("fee_probe", "fee_scheme_access", "sd_scheme_purchase_clearing"):
        err = refusal(world, ("add_fee", {**_FEE, "amount_percentage": 0.01,
                                          "non_payment_sequence": [{**step, "penalty_fee_id": penalty_id}]}))
        assert err.reason == "id_in_use", penalty_id
        assert err.details["codes"] == ["E_NON_PAYMENT_PENALTY_ID_INVALID"]
    err = refusal(world, ("add_fee", {**_FEE, "amount_percentage": 0.01,
                                      "non_payment_sequence": [{"event_type": "warning", "date_policy": "same_day",
                                                                "text": "x", "severity": "high"}]}))
    assert err.reason == "unknown_argument"


def test_update_fee_changes_only_the_fields_given(world):
    before = fee_of(world, SCHEME, "fee_scheme_access")
    out = apply(world, ("update_fee", {
        "pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access",
        "trigger_ids": ["Purchase-Clearing-Scheme", "Refund-Clearing-Scheme"],
        "payment_due_date_offset_days": 10, "clear": ["count_cost"]}))
    after = fee_of(out, SCHEME, "fee_scheme_access")
    assert after["trigger_ids"] == ["Purchase-Clearing-Scheme", "Refund-Clearing-Scheme"]
    assert after["payment_due_date_offset_days"] == 10
    assert "count_cost" not in after
    changed = {"trigger_ids", "payment_due_date_offset_days", "count_cost"}
    assert {k: v for k, v in after.items() if k not in changed} == \
        {k: v for k, v in before.items() if k not in changed}
    assert_loads(out)

    key = {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access"}
    assert refusal(world, ("update_fee", key)).reason == "nothing_to_change"
    assert refusal(world, ("update_fee", {**key, "fee_id": "nope", "payer_role": "x"})).reason == "not_found"
    # The refund fee of the scheme has one driver: it cannot be cleared.
    err = refusal(world, ("update_fee", {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access_refund", "clear": ["count_cost"]}))
    assert err.reason == "missing_required_field"
    assert err.details["codes"] == ["E_FEE_DRIVER_MISSING"]
    # ... unless the same call names another driver.
    swapped = apply(world, ("update_fee", {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access_refund",
                                           "formula_ref": "refund_formula", "clear": ["count_cost"]}))
    assert "count_cost" not in fee_of(swapped, SCHEME, "fee_scheme_access_refund")
    err = refusal(world, ("update_fee", {**key, "clear": ["payment_due_date_offset_days"]}))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == ["payment_due_date_offset_days"]
    err = refusal(world, ("update_fee", {**key, "clear": ["beneficiary_role"]}))
    assert err.reason == "invalid_argument"  # a required field is not clearable


def test_update_fee_replaces_or_removes_the_non_payment_sequence(world):
    key = {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access"}
    assert len(fee_of(world, SCHEME, "fee_scheme_access")["non_payment_sequence"]) == 3
    one = [{"event_type": "disable_tx", "date_policy": "next_working_day_plus_x", "date_offset_days": 4, "text": "Stopped."}]
    out = apply(world, ("update_fee", {**key, "non_payment_sequence": one}))
    assert fee_of(out, SCHEME, "fee_scheme_access")["non_payment_sequence"] == one
    assert_loads(out)
    for args in ({"non_payment_sequence": []}, {"clear": ["non_payment_sequence"]}):
        removed = apply(world, ("update_fee", {**key, **args}))
        assert "non_payment_sequence" not in fee_of(removed, SCHEME, "fee_scheme_access")
        assert_loads(removed)
    err = refusal(world, ("update_fee", {**key, "non_payment_sequence": one, "clear": ["non_payment_sequence"]}))
    assert err.reason == "invalid_argument"


# ---------------------------------------------------------- settlement demands

_DEMAND = {
    "pipeline_profile_id": SCHEME, "sequence_id": "scheme_settlement_demand_sequence",
    "settlement_demand_id": "sd_probe", "trigger_ids": ["Purchase-Clearing-Scheme"],
    "creditor_role": "self_agent", "debtor_role": "ctx.instrument",
    "invoice_issue_date_policy": "same_day", "payment_due_date_policy": "same_day",
}


def test_add_settlement_demand_refusals(world):
    err = refusal(world, ("add_settlement_demand", {**_DEMAND, "sequence_id": "nope", "amount_percentage": 1.0}))
    assert err.reason == "missing_companion"
    assert err.details["companion"] == "add_settlement_demand_sequence"
    err = refusal(world, ("add_settlement_demand", _DEMAND))
    assert err.reason == "missing_required_field"
    assert err.details["codes"] == ["E_SETTLEMENT_DEMAND_DRIVER_MISSING"]
    for taken in ("sd_scheme_purchase_clearing", "fee_scheme_access", "fee_scheme_access_late_interest"):
        err = refusal(world, ("add_settlement_demand", {**_DEMAND, "settlement_demand_id": taken, "amount_percentage": 1.0}))
        assert err.reason == "id_in_use", taken
    err = refusal(world, ("add_settlement_demand", {**_DEMAND, "amount_percentage": 1.0,
                                                    "payment_due_date_policy": "next_working_day_plus_x"}))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == ["payment_due_date_offset_days"]
    err = refusal(world, ("add_settlement_demand", {k: v for k, v in _DEMAND.items() if k != "debtor_role"}))
    assert err.reason == "missing_argument"
    assert refusal(world, ("add_settlement_demand_sequence", {
        "pipeline_profile_id": SCHEME, "sequence_id": "scheme_settlement_demand_sequence"})).reason == "id_in_use"


def test_add_and_update_settlement_demand(world):
    out = apply(
        world,
        ("add_settlement_demand_sequence", {"pipeline_profile_id": SCHEME, "sequence_id": "scheme_extra_demands"}),
        ("add_settlement_demand", {
            **_DEMAND, "sequence_id": "scheme_extra_demands", "netting": False, "amount_percentage": 0.25,
            "payment_due_date_policy": "next_working_day_plus_x", "payment_due_date_offset_days": 0,
            "non_payment_sequence": [{"event_type": "warning", "date_policy": "same_day",
                                      "overdue_amount": 100.0, "text": "Probe settlement missed."}]}),
    )
    demand = demand_of(out, SCHEME, "sd_probe")
    assert list(demand) == [
        "settlement_demand_id", "trigger_ids", "creditor_role", "debtor_role",
        "invoice_issue_date_policy", "payment_due_date_policy", "payment_due_date_offset_days",
        "netting", "amount_percentage", "non_payment_sequence"]
    assert demand["netting"] is False
    assert_loads(out)

    key = {"pipeline_profile_id": SCHEME, "settlement_demand_id": "sd_probe"}
    updated = apply(out, ("update_settlement_demand", {
        **key, "debtor_role": "ctx.instrument", "amount_percentage": 0.5,
        "clear": ["netting", "non_payment_sequence"]}))
    demand = demand_of(updated, SCHEME, "sd_probe")
    assert demand["amount_percentage"] == 0.5
    assert "netting" not in demand and "non_payment_sequence" not in demand
    assert_loads(updated)

    err = refusal(out, ("update_settlement_demand", {**key, "clear": ["amount_percentage"]}))
    assert err.reason == "missing_required_field"
    assert err.details["codes"] == ["E_SETTLEMENT_DEMAND_DRIVER_MISSING"]
    err = refusal(out, ("update_settlement_demand", {**key, "clear": ["payment_due_date_offset_days"]}))
    assert err.reason == "missing_required_field"
    assert refusal(out, ("update_settlement_demand", key)).reason == "nothing_to_change"
    assert refusal(out, ("update_settlement_demand", {**key, "settlement_demand_id": "nope", "netting": True})).reason == "not_found"
    assert refusal(out, ("update_settlement_demand", {**key, "netting": "yes"})).reason == "invalid_argument"


# ------------------------------------------------------------ payment policies


def test_payment_policy_source_is_exactly_one(world):
    setup = ("add_container", {"pipeline_profile_id": ACQUIRER, "container_ref": "acquirer_vault",
                               "path_pattern": "[Container][{self_product}][Vault]"})
    base = {"pipeline_profile_id": ACQUIRER, "applies_to_category": "settlement_demand"}
    err = refusal(world, setup, ("add_payment_policy", base))
    assert err.reason == "invalid_argument"
    assert err.details["codes"] == ["E_CLAIM_SOURCE_INVALID"]
    err = refusal(world, setup, ("add_payment_policy", {**base, "source_container_ref": "acquirer_vault",
                                                        "source_claim": claim("settlement")}))
    assert err.reason == "invalid_argument"
    assert err.details["codes"] == ["E_CLAIM_SOURCE_INVALID"]
    assert refusal(world, setup, ("add_payment_policy", {**base, "applies_to_category": "refund",
                                                         "source_container_ref": "acquirer_vault"})).reason == "invalid_argument"

    out = apply(world, setup, ("add_payment_policy", {
        **base, "source_container_ref": "acquirer_vault", "auto_pay_enabled": False, "hold_default": True,
        "grace_ticks": 3, "non_payable_statement": False}))
    assert profile_of(out, ACQUIRER)["settlement_payment_policies"] == [{
        "applies_to_category": "settlement_demand", "source_container_ref": "acquirer_vault",
        "auto_pay_enabled": False, "hold_default": True, "grace_ticks": 3, "non_payable_statement": False}]
    assert_loads(out)
    # One policy per category in a profile; the other category is free.
    assert refusal(out, ("add_payment_policy", {**base, "source_container_ref": "acquirer_vault"})).reason == "id_in_use"
    both = apply(out, ("add_payment_policy", {**base, "applies_to_category": "fee", "source_claim": claim("fees")}))
    assert profile_of(both, ACQUIRER)["settlement_payment_policies"][1] == {
        "applies_to_category": "fee", "source_claim": claim("fees")}


def test_update_and_delete_payment_policy(world):
    key = {"pipeline_profile_id": ISSUER, "applies_to_category": "settlement_demand"}
    before = next(p for p in profile_of(world, ISSUER)["settlement_payment_policies"]
                  if p["applies_to_category"] == "settlement_demand")
    assert before["source_claim"] == claim("settlement")

    out = apply(world, ("update_payment_policy", {**key, "source_container_ref": "customer_funds_cash_container",
                                                  "grace_ticks": 1, "clear": ["hold_default"]}))
    after = next(p for p in profile_of(out, ISSUER)["settlement_payment_policies"]
                 if p["applies_to_category"] == "settlement_demand")
    assert after == {"applies_to_category": "settlement_demand",
                     "source_container_ref": "customer_funds_cash_container",
                     "auto_pay_enabled": True, "grace_ticks": 1}
    assert list(after)[:2] == ["applies_to_category", "source_container_ref"]
    back = apply(out, ("update_payment_policy", {**key, "source_claim": claim("settlement"),
                                                 "hold_default": False, "clear": ["grace_ticks"]}))
    assert next(p for p in profile_of(back, ISSUER)["settlement_payment_policies"]
                if p["applies_to_category"] == "settlement_demand") == before

    err = refusal(world, ("update_payment_policy", {**key, "source_container_ref": "customer_funds_cash_container",
                                                    "source_claim": claim("fees")}))
    assert err.details["codes"] == ["E_CLAIM_SOURCE_INVALID"]
    assert refusal(world, ("update_payment_policy", key)).reason == "nothing_to_change"
    assert refusal(world, ("update_payment_policy", {"pipeline_profile_id": ACQUIRER, "applies_to_category": "fee",
                                                     "grace_ticks": 1})).reason == "not_found"

    ctx = run(world, ("delete_payment_policy", key))
    assert [p["applies_to_category"] for p in profile_of(ctx.doc, ISSUER)["settlement_payment_policies"]] == ["fee"]
    assert ctx.removed == [{
        "kind": "payment policy", "id": "settlement_demand",
        "path": f"pipeline.pipeline_profiles[{ISSUER}].settlement_payment_policies[settlement_demand]",
        "why": "deleted by delete_payment_policy", "operation": "delete_payment_policy"}]
    assert refusal(ctx.doc, ("delete_payment_policy", key)).reason == "not_found"


# ----------------------------------------------------------------- ledger maps


def test_ledger_map_target_is_exactly_one(world):
    base = {"pipeline_profile_id": ISSUER, "ledger_ref": "customer_funds"}
    bad = [
        {},                                                                     # neither
        {"container_ref": "customer_funds_container", "custodian_role": "correspondent_product",
         "claim_ref": "settlement"},                                           # both
        {"custodian_role": "correspondent_product"},                           # half a claim
        {"claim_ref": "settlement"},                                           # the other half
    ]
    for target in bad:
        err = refusal(world, ("add_ledger_map", {**base, **target}))
        assert err.reason == "invalid_argument", target
        assert err.details["codes"] == ["E_CLAIM_SOURCE_INVALID"]
    out = apply(world, ("add_ledger_map", {**base, "container_ref": "customer_funds_container"}))
    assert profile_of(out, ISSUER)["ledger_value_container_map"][-1] == {
        "ledger_ref": "customer_funds", "container_ref": "customer_funds_container"}
    assert_loads(out)
    assert refusal(out, ("add_ledger_map", {**base, "container_ref": "customer_funds_container"})).reason == "id_in_use"
    assert refusal(world, ("add_ledger_map", {**base, "container_ref": "customer_funds_container",
                                              "mapping_mode": "many"})).reason == "invalid_argument"
    # A ledger the profile does not declare is written; the loader names it.
    unknown = apply(world, ("add_ledger_map", {"pipeline_profile_id": ISSUER, "ledger_ref": "no_such_ledger",
                                               "container_ref": "customer_funds_container"}))
    assert "E_LEDGER_REF_NOT_FOUND" in error_codes(unknown)


def test_update_and_delete_ledger_map(world):
    key = {"pipeline_profile_id": ISSUER, "ledger_ref": "settlement_funds"}
    before = profile_of(world, ISSUER)["ledger_value_container_map"][0]
    assert before == {"ledger_ref": "settlement_funds", "custodian_role": "correspondent_product",
                      "claim_ref": "settlement", "mapping_mode": "aggregate"}

    to_container = apply(world, ("update_ledger_map", {**key, "container_ref": "customer_funds_cash_container"}))
    row = profile_of(to_container, ISSUER)["ledger_value_container_map"][0]
    assert row == {"ledger_ref": "settlement_funds", "container_ref": "customer_funds_cash_container",
                   "mapping_mode": "aggregate"}
    assert list(row) == ["ledger_ref", "container_ref", "mapping_mode"]
    assert_loads(to_container)

    # From a container back to a claim needs both halves of the claim.
    err = refusal(to_container, ("update_ledger_map", {**key, "custodian_role": "correspondent_product"}))
    assert err.reason == "invalid_argument"
    assert err.details["codes"] == ["E_CLAIM_SOURCE_INVALID"]
    back = apply(to_container, ("update_ledger_map", {**key, "custodian_role": "correspondent_product",
                                                      "claim_ref": "settlement"}))
    assert back == world

    # On a claim map, one half may change alone.
    fees = apply(world, ("update_ledger_map", {**key, "claim_ref": "fees", "clear": ["mapping_mode"]}))
    assert profile_of(fees, ISSUER)["ledger_value_container_map"][0] == {
        "ledger_ref": "settlement_funds", "custodian_role": "correspondent_product", "claim_ref": "fees"}

    err = refusal(world, ("update_ledger_map", {**key, "container_ref": "customer_funds_cash_container",
                                                "claim_ref": "fees"}))
    assert err.details["codes"] == ["E_CLAIM_SOURCE_INVALID"]
    assert refusal(world, ("update_ledger_map", key)).reason == "nothing_to_change"
    assert refusal(world, ("update_ledger_map", {**key, "ledger_ref": "own_funds", "mapping_mode": "aggregate"})).reason == "not_found"

    ctx = run(world, ("delete_ledger_map", key))
    assert profile_of(ctx.doc, ISSUER)["ledger_value_container_map"] == []
    assert ctx.removed[0]["path"] == f"pipeline.pipeline_profiles[{ISSUER}].ledger_value_container_map[settlement_funds]"
    assert refusal(ctx.doc, ("delete_ledger_map", key)).reason == "not_found"


# ----------------------------------------------------------- non-payment steps

_ON_FEE = {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access"}
_ON_DEMAND = {"pipeline_profile_id": SCHEME, "settlement_demand_id": "sd_scheme_refund_clearing"}
_WARNING = {"event_type": "warning", "date_policy": "same_day", "text": "Overdue."}
_PENALTY = {"event_type": "penalty", "date_policy": "same_day", "text": "Late charge.",
            "penalty_fee_id": "fee_probe_penalty", "amount_percentage": 0.01}


def test_step_target_is_one_fee_or_one_demand(world):
    for target in ({"pipeline_profile_id": SCHEME},
                   {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access",
                    "settlement_demand_id": "sd_scheme_refund_clearing"}):
        err = refusal(world, ("add_non_payment_step", {**target, **_WARNING}))
        assert err.reason == "invalid_argument"
    assert refusal(world, ("add_non_payment_step", {"pipeline_profile_id": SCHEME, "fee_id": "nope", **_WARNING})).reason == "not_found"
    assert refusal(world, ("add_non_payment_step", {"pipeline_profile_id": SCHEME, "settlement_demand_id": "nope", **_WARNING})).reason == "not_found"
    # A fee id is not a demand id.
    assert refusal(world, ("add_non_payment_step", {"pipeline_profile_id": SCHEME,
                                                    "settlement_demand_id": "fee_scheme_access", **_WARNING})).reason == "not_found"


def test_add_non_payment_step_starts_and_extends_a_sequence(world):
    assert "non_payment_sequence" not in demand_of(world, SCHEME, "sd_scheme_refund_clearing")
    out = apply(
        world,
        ("add_non_payment_step", {**_ON_DEMAND, **_WARNING}),
        ("add_non_payment_step", {**_ON_DEMAND, **_PENALTY, "overdue_amount": {"amount": 50.0, "currency": "USD"}}),
        ("add_non_payment_step", {**_ON_DEMAND, "index": 0, "event_type": "disable_tx",
                                  "date_policy": "next_working_day_plus_x", "date_offset_days": 3, "text": "Stopped."}),
    )
    steps = demand_of(out, SCHEME, "sd_scheme_refund_clearing")["non_payment_sequence"]
    assert [s["event_type"] for s in steps] == ["disable_tx", "warning", "penalty"]
    assert steps[2] == {"event_type": "penalty", "date_policy": "same_day",
                        "overdue_amount": {"amount": 50.0, "currency": "USD"}, "text": "Late charge.",
                        "penalty_fee_id": "fee_probe_penalty", "amount_percentage": 0.01}
    assert_loads(out)
    err = refusal(world, ("add_non_payment_step", {**_ON_DEMAND, **_WARNING, "index": 1}))
    assert err.reason == "invalid_argument"
    on_fee = apply(world, ("add_non_payment_step", {**_ON_FEE, **_WARNING}))
    assert len(fee_of(on_fee, SCHEME, "fee_scheme_access")["non_payment_sequence"]) == 4
    assert_loads(on_fee)


@pytest.mark.parametrize("step, reason, code, missing", [
    ({**_WARNING, "date_policy": "next_day_plus_x"}, "missing_required_field", "E_NON_PAYMENT_STEP_INVALID", ["date_offset_days"]),
    ({**_WARNING, "text": "  "}, "invalid_argument", "E_NON_PAYMENT_STEP_INVALID", None),
    ({**_WARNING, "date_policy": "next_day_plus_x", "date_offset_days": -1}, "invalid_argument", "E_NON_PAYMENT_STEP_INVALID", None),
    ({**_WARNING, "overdue_amount": 0}, "invalid_argument", "E_NON_PAYMENT_STEP_INVALID", None),
    ({**_WARNING, "overdue_amount": {"amount": -5, "currency": "USD"}}, "invalid_argument", "E_NON_PAYMENT_STEP_INVALID", None),
    ({**_WARNING, "penalty_fee_id": "fee_x"}, "invalid_argument", "E_NON_PAYMENT_PENALTY_INVALID", None),
    ({**_WARNING, "event_type": "disable_tx", "amount_percentage": 0.1}, "invalid_argument", "E_NON_PAYMENT_PENALTY_INVALID", None),
    ({k: v for k, v in _PENALTY.items() if k != "penalty_fee_id"}, "missing_required_field", "E_NON_PAYMENT_PENALTY_ID_INVALID", ["penalty_fee_id"]),
    ({k: v for k, v in _PENALTY.items() if k != "amount_percentage"}, "missing_required_field", "E_NON_PAYMENT_PENALTY_INVALID", ["amount_percentage", "fixed_amount"]),
    ({**_PENALTY, "amount_percentage": 0}, "invalid_argument", "E_NON_PAYMENT_PENALTY_INVALID", None),
    ({**_PENALTY, "fixed_amount": {"amount": -1, "currency": "USD"}}, "invalid_argument", "E_NON_PAYMENT_PENALTY_INVALID", None),
    ({**_PENALTY, "fixed_amount": {"amount": 5, "currency": "dollars"}}, "invalid_argument", "E_NON_PAYMENT_PENALTY_INVALID", None),
    ({**_PENALTY, "recurrence_anchor": "previous_fire"}, "invalid_argument", "E_NON_PAYMENT_PENALTY_INVALID", None),
    ({**_PENALTY, "continue_while_unpaid": True}, "missing_required_field", "E_NON_PAYMENT_PENALTY_INVALID", ["recurrence_date_policy", "recurrence_anchor"]),
    ({**_PENALTY, "continue_while_unpaid": True, "recurrence_date_policy": "next_month_day_plus_x",
      "recurrence_anchor": "previous_fire"}, "missing_required_field", "E_NON_PAYMENT_PENALTY_INVALID", ["recurrence_date_offset_days"]),
])
def test_add_non_payment_step_refuses_what_the_step_contract_forbids(world, step, reason, code, missing):
    err = refusal(world, ("add_non_payment_step", {**_ON_FEE, **step}))
    assert err.reason == reason
    assert err.details["codes"] == [code]
    if missing is not None:
        assert err.details["missing"] == missing


def test_step_refusals_from_the_registry_and_the_profile(world):
    assert refusal(world, ("add_non_payment_step", {**_ON_FEE, **_WARNING, "event_type": "notice"})).reason == "invalid_argument"
    assert refusal(world, ("add_non_payment_step", {**_ON_FEE, "event_type": "warning", "date_policy": "same_day"})).reason == "missing_argument"
    assert refusal(world, ("add_non_payment_step", {**_ON_FEE, **_PENALTY, "recurrence_anchor": "invoice_date",
                                                    "continue_while_unpaid": True})).reason == "invalid_argument"
    for taken in ("fee_scheme_access", "fee_scheme_access_refund", "sd_scheme_purchase_clearing"):
        err = refusal(world, ("add_non_payment_step", {**_ON_FEE, **_PENALTY, "penalty_fee_id": taken}))
        assert err.reason == "id_in_use", taken
        assert err.details["codes"] == ["E_NON_PAYMENT_PENALTY_ID_INVALID"]
    recurring = apply(world, ("add_non_payment_step", {
        **_ON_FEE, **_PENALTY, "continue_while_unpaid": True, "recurrence_date_policy": "next_month_day_plus_x",
        "recurrence_date_offset_days": 5, "recurrence_anchor": "payment_due_date"}))
    assert_loads(recurring)


def test_update_non_payment_step(world):
    steps = fee_of(world, SCHEME, "fee_scheme_access")["non_payment_sequence"]
    assert [s["event_type"] for s in steps] == ["warning", "penalty", "disable_tx"]

    out = apply(world, ("update_non_payment_step", {**_ON_FEE, "index": 1, "amount_percentage": 0.01,
                                                    "text": "Interest, 12% a year."}))
    after = fee_of(out, SCHEME, "fee_scheme_access")["non_payment_sequence"]
    assert after[1] == {**steps[1], "amount_percentage": 0.01, "text": "Interest, 12% a year."}
    assert after[0] == steps[0] and after[2] == steps[2]
    assert_loads(out)

    # A recurring penalty becomes a one-off when the flag and its fields are cleared together.
    recurrence = ["continue_while_unpaid", "recurrence_date_policy", "recurrence_date_offset_days", "recurrence_anchor"]
    once = apply(world, ("update_non_payment_step", {**_ON_FEE, "index": 1, "clear": recurrence}))
    assert not set(recurrence) & set(fee_of(once, SCHEME, "fee_scheme_access")["non_payment_sequence"][1])
    assert_loads(once)
    err = refusal(world, ("update_non_payment_step", {**_ON_FEE, "index": 1, "continue_while_unpaid": False}))
    assert err.reason == "invalid_argument"
    assert err.details["codes"] == ["E_NON_PAYMENT_PENALTY_INVALID"]
    err = refusal(world, ("update_non_payment_step", {**_ON_FEE, "index": 1, "clear": ["recurrence_anchor"]}))
    assert err.reason == "missing_required_field"
    assert err.details["missing"] == ["recurrence_anchor"]

    # A penalty becomes a warning only with its penalty fields cleared.
    err = refusal(world, ("update_non_payment_step", {**_ON_FEE, "index": 1, "event_type": "warning"}))
    assert err.reason == "invalid_argument"
    warning = apply(world, ("update_non_payment_step", {
        **_ON_FEE, "index": 1, "event_type": "warning",
        "clear": ["penalty_fee_id", "amount_percentage", *recurrence]}))
    assert fee_of(warning, SCHEME, "fee_scheme_access")["non_payment_sequence"][1] == {
        "event_type": "warning", "date_policy": steps[1]["date_policy"],
        "date_offset_days": steps[1]["date_offset_days"], "text": steps[1]["text"]}
    assert_loads(warning)

    err = refusal(world, ("update_non_payment_step", {**_ON_FEE, "index": 0, "clear": ["date_offset_days"]}))
    assert err.reason == "missing_required_field"
    assert err.details["codes"] == ["E_NON_PAYMENT_STEP_INVALID"]
    err = refusal(world, ("update_non_payment_step", {**_ON_FEE, "index": 1, "penalty_fee_id": "fee_scheme_access"}))
    assert err.reason == "id_in_use"
    assert refusal(world, ("update_non_payment_step", {**_ON_FEE, "index": 0})).reason == "nothing_to_change"
    assert refusal(world, ("update_non_payment_step", {**_ON_FEE, "index": 3, "text": "x"})).reason == "not_found"
    assert refusal(world, ("update_non_payment_step", {**_ON_DEMAND, "index": 0, "text": "x"})).reason == "not_found"
    assert refusal(world, ("update_non_payment_step", {**_ON_FEE, "index": 0, "clear": ["text"]})).reason == "invalid_argument"


def test_delete_non_payment_step_removes_the_sequence_with_its_last_step(world):
    key = {"pipeline_profile_id": SCHEME, "settlement_demand_id": "sd_scheme_purchase_clearing"}
    assert len(demand_of(world, SCHEME, "sd_scheme_purchase_clearing")["non_payment_sequence"]) == 3
    ctx = run(world, ("delete_non_payment_step", {**key, "index": 1}))
    left = demand_of(ctx.doc, SCHEME, "sd_scheme_purchase_clearing")["non_payment_sequence"]
    assert [s["event_type"] for s in left] == ["warning", "disable_tx"]
    assert ctx.removed == [{
        "kind": "non-payment step", "id": "sd_scheme_purchase_clearing step 1 (penalty)",
        "path": (f"pipeline.pipeline_profiles[{SCHEME}].settlement_demand_sequences"
                 "[scheme_settlement_demand_sequence].settlement_demands[sd_scheme_purchase_clearing]"
                 ".non_payment_sequence[1]"),
        "why": "deleted by delete_non_payment_step", "operation": "delete_non_payment_step"}]
    assert_loads(ctx.doc)
    # The penalty id is free again once its step is gone.
    assert_loads(apply(ctx.doc, ("add_fee", {**_FEE, "fee_id": "fee_scheme_missed_settlement", "amount_percentage": 0.01})))

    emptied = apply(world, *[("delete_non_payment_step", {**key, "index": 0})] * 3)
    assert "non_payment_sequence" not in demand_of(emptied, SCHEME, "sd_scheme_purchase_clearing")
    assert_loads(emptied)
    assert refusal(emptied, ("delete_non_payment_step", {**key, "index": 0})).reason == "not_found"
    assert refusal(world, ("delete_non_payment_step", {**key, "index": 3})).reason == "not_found"
    assert refusal(world, ("delete_non_payment_step", {"pipeline_profile_id": SCHEME, "index": 0})).reason == "invalid_argument"


# -------------------------------------------------- batches, and whole profiles


def test_a_failed_operation_fails_the_whole_batch(world):
    err = refusal(
        world,
        ("add_ledger", {"pipeline_profile_id": SCHEME, "ledger_ref": "probe_ledger", "path_pattern": "[L]"}),
        ("add_posting_rule", {"pipeline_profile_id": SCHEME, "trigger_id": "Purchase-Clearing-Scheme",
                              "source_ledger_ref": "probe_ledger", "destination_ledger_ref": "probe_ledger",
                              "value_date_policy": "next_day_plus_x"}),
    )
    assert (err.index, err.operation, err.reason) == (1, "add_posting_rule", "missing_required_field")
    assert d.find_profile(world, SCHEME)["ledger_construction"] == [
        {"ledger_ref": "scheme_fee_receivable", "path_pattern": "[Receivables][{self_product}][From-{ctx.instrument}]"}]


def _reauthor_ops(profile: dict[str, Any], new_id: str) -> list[tuple[str, dict[str, Any]]]:
    """The batch that authors `profile` again under `new_id`, one operation per
    rule, using only this family."""
    pid = {"pipeline_profile_id": new_id}
    ops: list[tuple[str, dict[str, Any]]] = [("create_profile", dict(pid))]
    for intent in profile.get("transaction_intents") or []:
        ops.append(("add_intent", {**pid, "intent_id": intent["intent_id"]}))
        for leg in intent.get("destinations") or []:
            ops.append(("add_destination", {**pid, "intent_id": intent["intent_id"], **leg}))
    for ledger in profile.get("ledger_construction") or []:
        ops.append(("add_ledger", {**pid, **ledger}))
    for rule in profile.get("posting_rules") or []:
        ops.append(("add_posting_rule", {**pid, **rule}))
    for container in profile.get("value_container_construction") or []:
        ops.append(("add_container", {**pid, **container}))
    for rule in profile.get("asset_transfer_rules") or []:
        ops.append(("add_asset_transfer", {**pid, **rule}))
    for sequence in profile.get("fee_sequences") or []:
        ops.append(("add_fee_sequence", {**pid, "sequence_id": sequence["sequence_id"]}))
        for fee in sequence.get("fees") or []:
            args = {k: v for k, v in fee.items() if k != "non_payment_sequence"}
            ops.append(("add_fee", {**pid, "sequence_id": sequence["sequence_id"], **args}))
            for step in fee.get("non_payment_sequence") or []:
                ops.append(("add_non_payment_step", {**pid, "fee_id": fee["fee_id"], **step}))
    for sequence in profile.get("settlement_demand_sequences") or []:
        ops.append(("add_settlement_demand_sequence", {**pid, "sequence_id": sequence["sequence_id"]}))
        for demand in sequence.get("settlement_demands") or []:
            # `invoice_category` has one legal value, which the loader supplies.
            args = {k: v for k, v in demand.items() if k not in ("non_payment_sequence", "invoice_category")}
            ops.append(("add_settlement_demand", {**pid, "sequence_id": sequence["sequence_id"], **args}))
            for step in demand.get("non_payment_sequence") or []:
                ops.append(("add_non_payment_step", {
                    **pid, "settlement_demand_id": demand["settlement_demand_id"], **step}))
    for policy in profile.get("settlement_payment_policies") or []:
        ops.append(("add_payment_policy", {**pid, **policy}))
    for row in profile.get("ledger_value_container_map") or []:
        ops.append(("add_ledger_map", {**pid, **row}))
    return ops


@pytest.mark.parametrize("path", [DEFAULT_PATH, FIXTURE_PATH], ids=["default_world", "pipeline_fixture"])
def test_profiles_can_be_reauthored(path: Path):
    """Every profile of a shipped world is authored again through the catalog,
    rule by rule; the copy means what the original means, and the world still
    loads when every product runs the copies."""
    source = d.parse_yaml(path.read_text(encoding="utf-8"))
    assert_loads(source)
    originals = list(d.profiles(source))
    assert originals
    ops: list[tuple[str, dict[str, Any]]] = []
    for profile in originals:
        ops += _reauthor_ops(profile, profile["pipeline_profile_id"] + "__again")
    used = {name for name, _ in ops}
    assert {"create_profile", "add_intent", "add_destination", "add_ledger", "add_posting_rule",
            "add_container", "add_asset_transfer", "add_fee_sequence", "add_fee",
            "add_settlement_demand_sequence", "add_settlement_demand", "add_payment_policy"} <= used
    out = apply(source, *ops)
    assert_loads(out)

    for profile in originals:
        copy_id = profile["pipeline_profile_id"] + "__again"
        again = PipelineProfileConfig.model_validate(profile_of(out, copy_id)).model_dump()
        original = PipelineProfileConfig.model_validate(profile).model_dump()
        again["pipeline_profile_id"] = original["pipeline_profile_id"]
        assert again == original, profile["pipeline_profile_id"]

    # Every product now runs the re-authored profiles, and the originals go.
    for _, product in d.iter_products(out):
        if product.get("pipeline_profile_id"):
            product["pipeline_profile_id"] += "__again"
    out["pipeline"]["pipeline_profiles"] = [
        p for p in out["pipeline"]["pipeline_profiles"] if p["pipeline_profile_id"].endswith("__again")]
    result = report(out)
    assert result.valid, [(e.code, e.message) for e in result.errors]
    assert sorted(w.code for w in result.warnings) == sorted(w.code for w in report(source).warnings)


def test_a_new_profile_is_built_bound_and_loads(world):
    """A second scheme-like profile authored from nothing, then run by the
    product that ran the shipped one (the binding is another family's
    operation, so the test writes it)."""
    new = {"pipeline_profile_id": "scheme_v2"}
    out = apply(
        world,
        ("create_profile", new),
        ("add_intent", {**new, "intent_id": "Purchase-Authorization-Scheme", "destinations": [
            {"destination_role": "ctx.instrument.processor_services_product",
             "outgoing_intent_id": "Purchase-Authorization-Processor"}]}),
        ("add_intent", {**new, "intent_id": "Refund-Authorization-Scheme", "destinations": [
            {"destination_role": "ctx.instrument.processor_services_product",
             "outgoing_intent_id": "Refund-Authorization-Processor"}]}),
        ("add_intent", {**new, "intent_id": "Purchase-Clearing-Scheme"}),
        ("add_destination", {**new, "intent_id": "Purchase-Clearing-Scheme",
                             "destination_role": "ctx.instrument.processor_services_product",
                             "outgoing_intent_id": "Purchase-Clearing-Processor"}),
        ("add_intent", {**new, "intent_id": "Refund-Clearing-Scheme", "destinations": [
            {"destination_role": "ctx.instrument.processor_services_product",
             "outgoing_intent_id": "Refund-Clearing-Processor"}]}),
        ("add_ledger", {**new, "ledger_ref": "receivable", "path_pattern": "[Receivables][{self_product}]"}),
        ("add_container", {**new, "container_ref": "scheme_settlement_container",
                           "path_pattern": "[Container][{self_product}][Settlement]"}),
        ("add_fee_sequence", {**new, "sequence_id": "fees"}),
        ("add_fee", {**new, "sequence_id": "fees", "fee_id": "fee_scheme_v2",
                     "trigger_ids": ["Purchase-Clearing-Scheme"], "beneficiary_role": "self_agent",
                     "beneficiary_product_role": "self_product", "payer_role": "ctx.instrument",
                     "settlement_value_date_policy": "next_month_day_plus_x",
                     "settlement_value_date_offset_days": 5,
                     "settlement_trigger_event": "invoice_transaction_event", "amount_percentage": 0.002}),
        ("add_posting_rule", {**new, "trigger_id": "fee_scheme_v2", "source_ledger_ref": "receivable",
                              "destination_ledger_ref": "receivable", "amount_basis": "fee_amount",
                              "value_date_policy": "next_month_day_plus_x", "value_date_offset_days": 5}),
        ("add_settlement_demand_sequence", {**new, "sequence_id": "demands"}),
        ("add_settlement_demand", {**new, "sequence_id": "demands", "settlement_demand_id": "sd_scheme_v2_purchase",
                                   "trigger_ids": ["Purchase-Clearing-Scheme"], "creditor_role": "self_agent",
                                   "debtor_role": "ctx.instrument", "invoice_issue_date_policy": "same_day",
                                   "payment_due_date_policy": "next_working_day_plus_x",
                                   "payment_due_date_offset_days": 0, "amount_percentage": 1.0}),
        ("add_payment_policy", {**new, "applies_to_category": "settlement_demand",
                                "source_container_ref": "scheme_settlement_container"}),
        ("add_payment_policy", {**new, "applies_to_category": "fee",
                                "source_container_ref": "scheme_settlement_container"}),
        ("add_ledger_map", {**new, "ledger_ref": "receivable", "container_ref": "scheme_settlement_container"}),
    )
    assert_loads(out)
    bound = [product for _, product in d.iter_products(out) if product.get("pipeline_profile_id") == SCHEME]
    assert bound
    for product in bound:
        product["pipeline_profile_id"] = "scheme_v2"
    assert_loads(out)
    # Without the fee receipt the same world does not load: the loader, not the editor, says so.
    out = apply(out, ("delete_payment_policy", {**new, "applies_to_category": "fee"}))
    assert "E_CREDITOR_RECEIPT_MISSING" in error_codes(out)


def test_a_null_inside_a_nested_destination_is_refused_not_written(world):
    err = refusal(world, ("add_intent", {
        "pipeline_profile_id": ACQUIRER, "intent_id": "Probe-In",
        "destinations": [{"destination_role": None, "outgoing_intent_id": "Probe-Out"}]}))
    assert err.reason == "invalid_argument"
    assert err.details["missing"] == ["destination_role"]


# ------------------------------------------------------------- review findings

_TRANSFER = {"pipeline_profile_id": ISSUER, "trigger_id": "Withdraw",
             "destination_container_ref": "customer_funds_cash_container"}
_STEP_ON_FEE = {**_ON_FEE, "event_type": "penalty", "date_policy": "same_day", "text": "Late charge.",
                "penalty_fee_id": "fee_probe_penalty"}

# Finding nested-unknown-keys-written: (operation, arguments, the stray key).
NESTED_UNKNOWN_KEYS: list[tuple[str, dict[str, Any], str]] = [
    ("add_asset_transfer", {**_TRANSFER, "source_claim": {**claim("fees"), "container_ref": "zz"}},
     "container_ref"),
    ("add_asset_transfer", {"pipeline_profile_id": ISSUER, "trigger_id": "Withdraw",
                            "source_container_ref": "customer_funds_cash_container",
                            "destination_claim": {**claim("fees"), "holder_id": "zz"}}, "holder_id"),
    ("update_asset_transfer", {"pipeline_profile_id": ISSUER, "index": 0,
                               "source_claim": {**claim("fees"), "container_ref": "zz"}}, "container_ref"),
    ("add_payment_policy", {"pipeline_profile_id": SCHEME, "applies_to_category": "settlement_demand",
                            "source_claim": {**claim("fees"), "x": 1}}, "x"),
    ("update_payment_policy", {"pipeline_profile_id": ISSUER, "applies_to_category": "fee",
                               "source_claim": {**claim("fees"), "x": 1}}, "x"),
    ("add_fee", {**_FEE, "count_cost": {"amount": 1, "currency": "USD", "per": "txn"}}, "per"),
    ("update_fee", {**_ON_FEE, "count_cost": {"amount": 1, "currency": "USD", "per": "txn"}}, "per"),
    ("add_settlement_demand", {**_DEMAND, "count_cost": {"amount": 1, "currency": "USD", "per": "txn"}}, "per"),
    ("add_non_payment_step", {**_STEP_ON_FEE, "fixed_amount": {"amount": 1, "currency": "USD", "per": "day"}},
     "per"),
    ("add_non_payment_step", {**_STEP_ON_FEE, "amount_percentage": 0.1,
                              "overdue_amount": {"amount": 1, "currency": "USD", "above": True}}, "above"),
    ("add_fee", {**_FEE, "amount_percentage": 0.01, "non_payment_sequence": [
        {**_WARNING, "overdue_amount": {"amount": 1, "floor": 0}}]}, "floor"),
    ("add_intent", {"pipeline_profile_id": SCHEME, "intent_id": "Probe", "destinations": [
        {"destination_role": "self_product", "outgoing_intent_id": "Probe-Out", "leg_kind": "sync"}]},
     "leg_kind"),
]


@pytest.mark.parametrize("name,args,stray", NESTED_UNKNOWN_KEYS,
                         ids=[f"{n}:{k}" for n, _, k in NESTED_UNKNOWN_KEYS])
def test_nested_unknown_keys_written_are_refused(world, name, args, stray):
    """A key a claim end, a count_cost, a fixed amount, a threshold, a step or
    a destination does not have is refused, not written for the loader to ignore."""
    err = refusal(world, (name, args))
    assert err.reason == "unknown_argument", err.message
    assert err.details["unknown"] == [stray]
    assert stray in err.message


def test_nested_unknown_keys_written_every_fixed_shape_is_closed():
    """Every nested object of the family that declares its keys refuses the
    rest. `filter` is the one open object: chapter 40 leaves its keys to the author."""
    open_objects: set[tuple[str, str]] = set()

    def walk(name: str, path: str, schema: Any) -> None:
        if not isinstance(schema, dict):
            return
        for option in schema.get("anyOf", ()):
            walk(name, path, option)
        if schema.get("type") == "object":
            if "properties" in schema:
                assert schema.get("additionalProperties") is False, (name, path)
            else:
                open_objects.add((name, path))
            for key, sub in (schema.get("properties") or {}).items():
                walk(name, f"{path}.{key}", sub)
        walk(name, path, schema.get("items"))

    for name in OPERATIONS:
        for key, schema in registry.get_spec(name).params.items():
            walk(name, key, schema)
    assert open_objects == {("add_fee", "filter"), ("update_fee", "filter")}


# Finding rename-fee-intent-id-collision, creation side.
@pytest.mark.parametrize("taken,used_by,used_in", [
    ("Refund-Clearing-Scheme", "intent_id", SCHEME),          # an intent of the same profile
    ("Purchase-Presentment", "intent_id", ACQUIRER),          # an intent of another profile
    ("Refund-Clearing-Processor", "intent_id", "processor_services_pipeline"),  # declared wins over relabelled
    ("Card-Issue", "outgoing_intent_id", ISSUER),             # an id only a destination relabels into
    ("Withdraw-Payout", "outgoing_intent_id", ISSUER),
])
def test_rename_fee_intent_id_collision_a_new_contract_id_is_not_an_intent_id(world, taken, used_by, used_in):
    """A trigger names a fee, a settlement demand or an intent by id alone, so
    a new fee or demand does not take an id that any profile knows as an
    intent: a later rename of it would rewrite the triggers that named the intent."""
    for name, args in (("add_fee", {**_FEE, "fee_id": taken, "amount_percentage": 0.1}),
                       ("add_settlement_demand", {**_DEMAND, "settlement_demand_id": taken,
                                                  "amount_percentage": 1.0})):
        err = refusal(world, (name, args))
        assert err.reason == "id_in_use", (name, err.message)
        assert (err.details["id"], err.details["used_by"], err.details["used_in_profile"]) == (
            taken, used_by, used_in)


def test_rename_fee_intent_id_collision_the_reproduction_is_refused_at_add_fee(world):
    # The first step of the finding's reproduction: a fee named after an intent it triggers on.
    err = refusal(world, ("add_fee", {
        "pipeline_profile_id": SCHEME, "sequence_id": "scheme_fee_sequence",
        "fee_id": "Refund-Clearing-Scheme", "beneficiary_role": "self_agent",
        "beneficiary_product_role": "self_product", "payer_role": "ctx.instrument",
        "settlement_value_date_policy": "same_day", "amount_percentage": 0.1,
        "trigger_ids": ["Refund-Clearing-Scheme"]}))
    assert err.reason == "id_in_use"
    # An intent added in the same batch counts: the check reads the document as it stands.
    err = refusal(world, ("add_intent", {"pipeline_profile_id": ACQUIRER, "intent_id": "Probe-Intent"}),
                  ("add_fee", {**_FEE, "fee_id": "Probe-Intent", "amount_percentage": 0.1}))
    assert (err.reason, err.index, err.details["used_in_profile"]) == ("id_in_use", 1, ACQUIRER)
    # An id no profile knows as an intent is taken as before.
    assert_loads(apply(world, ("add_fee", {**_FEE, "amount_percentage": 0.1}),
                       ("add_settlement_demand", {**_DEMAND, "amount_percentage": 1.0})))


def test_rename_fee_intent_id_collision_no_shipped_world_relies_on_one():
    """The refusal takes nothing a shipped world authors: no fee id or
    settlement demand id of either world is an intent id or an outgoing intent id."""
    for path in (DEFAULT_PATH, FIXTURE_PATH):
        doc = d.parse_yaml(path.read_text(encoding="utf-8"))
        intents: set[Any] = set()
        contracts: set[Any] = set()
        for profile in d.profiles(doc):
            for intent in d.profile_list(profile, "transaction_intents"):
                intents.add(intent.get("intent_id"))
                intents.update(leg.get("outgoing_intent_id") for leg in intent.get("destinations") or [])
            contracts.update(fee.get("fee_id") for _, fee in d.iter_fees(profile))
            contracts.update(x.get("settlement_demand_id") for _, x in d.iter_demands(profile))
        assert contracts and not (intents & contracts), path.name


# Finding empty-string-ids-accepted: every operation of the family that names a new id.
def _empty_id_cases(empty: str) -> list[tuple[str, dict[str, Any]]]:
    return [
        ("create_profile", {"pipeline_profile_id": empty}),
        ("clone_profile", {"pipeline_profile_id": SCHEME, "new_pipeline_profile_id": empty}),
        ("add_intent", {"pipeline_profile_id": SCHEME, "intent_id": empty}),
        ("add_intent", {"pipeline_profile_id": SCHEME, "intent_id": "Probe", "destinations": [
            {"destination_role": "self_product", "outgoing_intent_id": empty}]}),
        ("add_destination", {"pipeline_profile_id": SCHEME, "intent_id": "Purchase-Clearing-Scheme",
                             "destination_role": "self_product", "outgoing_intent_id": empty}),
        ("update_destination", {"pipeline_profile_id": SCHEME, "intent_id": "Purchase-Clearing-Scheme",
                                "index": 0, "new_outgoing_intent_id": empty}),
        ("add_ledger", {"pipeline_profile_id": SCHEME, "ledger_ref": empty, "path_pattern": "[L]"}),
        ("add_container", {"pipeline_profile_id": SCHEME, "container_ref": empty, "path_pattern": "[C]"}),
        ("add_fee_sequence", {"pipeline_profile_id": SCHEME, "sequence_id": empty}),
        ("add_settlement_demand_sequence", {"pipeline_profile_id": SCHEME, "sequence_id": empty}),
        ("add_fee", {**_FEE, "fee_id": empty, "amount_percentage": 0.1}),
        ("add_settlement_demand", {**_DEMAND, "settlement_demand_id": empty, "amount_percentage": 1.0}),
    ]


@pytest.mark.parametrize("empty", ["", "   "], ids=["empty", "whitespace"])
@pytest.mark.parametrize("case", range(len(_empty_id_cases(""))))
def test_empty_string_ids_accepted_are_refused(world, empty, case):
    name, args = _empty_id_cases(empty)[case]
    err = refusal(world, (name, args))
    assert err.reason == "invalid_argument", (name, err.reason, err.message)
    assert "must not be empty" in err.message



# ------------------------------------------------- one id, one reading
#
# The loader reads intent ids, outgoing intent ids, fee ids and settlement
# demand ids of every profile as one pool of trigger ids. No operation writes
# an id that is already in the pool under another reading; one function
# refuses for every door (`document.require_unused_trigger_id`).

_FEE_ARGS = {
    "pipeline_profile_id": SCHEME, "sequence_id": "scheme_fee_sequence",
    "trigger_ids": ["Purchase-Clearing-Scheme"], "beneficiary_role": "self_agent",
    "beneficiary_product_role": "self_product", "payer_role": "ctx.instrument",
    "settlement_value_date_policy": "same_day", "amount_percentage": 0.1,
}
_DEMAND_ARGS = {
    "pipeline_profile_id": SCHEME, "sequence_id": "scheme_settlement_demand_sequence",
    "trigger_ids": ["Purchase-Clearing-Scheme"], "creditor_role": "self_agent",
    "debtor_role": "ctx.instrument", "invoice_issue_date_policy": "same_day",
    "payment_due_date_policy": "same_day", "amount_percentage": 1.0,
}
# (id, what holds it, the profile that holds it): contract ids of the default world.
_CONTRACT_IDS = [
    ("fee_scheme_access", "fee", SCHEME),
    ("sd_scheme_purchase_clearing", "settlement demand", SCHEME),
    ("fee_scheme_missed_settlement", "penalty_fee_id", SCHEME),
    ("fee_processor_services", "fee", "processor_services_pipeline"),
]


@pytest.mark.parametrize("taken,used_by,holder", _CONTRACT_IDS)
def test_one_id_one_reading_an_intent_does_not_take_a_contract_id(world, taken, used_by, holder):
    """The reverse door: an intent id and an outgoing intent id are not a fee
    id, a settlement demand id or a penalty_fee_id of any profile."""
    leg = {"destination_role": "ctx.instrument", "outgoing_intent_id": taken}
    existing = "Purchase-Presentment"
    doors = {
        "intent": [
            ("add_intent", {"pipeline_profile_id": ACQUIRER, "intent_id": taken}),
        ],
        "outgoing intent": [
            ("add_intent", {"pipeline_profile_id": ACQUIRER, "intent_id": "Probe-In", "destinations": [leg]}),
            ("update_intent", {"pipeline_profile_id": ACQUIRER, "intent_id": existing, "destinations": [leg]}),
            ("add_destination", {"pipeline_profile_id": ACQUIRER, "intent_id": existing, **leg}),
            ("update_destination", {"pipeline_profile_id": ACQUIRER, "intent_id": existing, "index": 0,
                                    "new_outgoing_intent_id": taken}),
        ],
    }
    assert intent_of(world, ACQUIRER, existing)["destinations"], "the default world forwards this intent"
    messages = set()
    for kind, operations in doors.items():
        for operation in operations:
            err = refusal(world, operation)
            assert err.reason == "id_in_use", (operation[0], err.reason, err.message)
            assert err.details == {"kind": kind, "id": taken, "pipeline_profile_id": ACQUIRER,
                                   "used_by": used_by, "used_in_profile": holder}, operation[0]
            assert f"is already {'an' if used_by[0] in 'io' else 'a'} {used_by} of profile '{holder}'" in err.message
            assert err.message.startswith(f"{kind} id '{taken}' ")
            messages.add(err.message[len(kind):])
    assert len(messages) == 1, "every door refuses with the same words"


def test_one_id_one_reading_an_intent_may_share_an_id_with_another_intent(world):
    """Intents meet across profiles by id: an id another profile already
    forwards or receives is what a new intent is for."""
    out = apply(
        world,
        ("add_intent", {"pipeline_profile_id": SCHEME, "intent_id": "Purchase-Presentment",
                        "destinations": [{"destination_role": "ctx.instrument",
                                          "outgoing_intent_id": "Purchase-Clearing-Issuer"}]}),
        ("update_destination", {"pipeline_profile_id": SCHEME, "intent_id": "Purchase-Presentment",
                                "index": 0, "value_date_policy": "same_day"}))
    assert intent_of(out, SCHEME, "Purchase-Presentment")["destinations"][0][
        "outgoing_intent_id"] == "Purchase-Clearing-Issuer"
    # A destination that is changed without touching its outgoing id is not judged again.
    doc = copy.deepcopy(world)
    intent_of(doc, ACQUIRER, "Purchase-Presentment")["destinations"][0][
        "outgoing_intent_id"] = "fee_scheme_access"
    apply(doc, ("update_destination", {"pipeline_profile_id": ACQUIRER, "intent_id": "Purchase-Presentment",
                                       "index": 0, "value_date_policy": "same_day"}))


def test_one_id_one_reading_a_kit_is_refused_through_the_same_door(world):
    kit = ("kit_path_sink", {
        "vendor_id": "v_switch", "product_id": "p_switch", "pipeline_profile_id": "switch_profile",
        "forwards": [{"intent_id": "fee_scheme_access", "outgoing_intent_id": "Purchase"}],
        "destination_role": "ctx.instrument"})
    err = refusal(world, kit)
    assert (err.reason, err.operation, err.from_kit) == ("id_in_use", "add_intent", "kit_path_sink")
    assert err.details["used_by"] == "fee" and err.details["used_in_profile"] == SCHEME
    kit[1]["forwards"] = [{"intent_id": "Switch-Purchase", "outgoing_intent_id": "sd_scheme_purchase_clearing"}]
    err = refusal(world, kit)
    assert (err.reason, err.from_kit, err.details["kind"]) == ("id_in_use", "kit_path_sink", "outgoing intent")


@pytest.mark.parametrize("taken,used_by,used_in", [
    ("fee_scheme_access", "fee", None),
    ("sd_scheme_purchase_clearing", "settlement demand", None),
    ("fee_scheme_missed_settlement", "penalty_fee_id", None),
    ("Purchase-Clearing-Scheme", "intent_id", SCHEME),
    ("Purchase-Clearing-Issuer", "outgoing_intent_id", "processor_services_pipeline"),
])
def test_one_id_one_reading_a_contract_id_names_its_holder_and_the_profile(world, taken, used_by, used_in):
    """The add side says what the rename side says: what holds the id, and in
    which profile."""
    for name, args, kind in (("add_fee", {**_FEE_ARGS, "fee_id": taken}, "fee"),
                             ("add_settlement_demand", {**_DEMAND_ARGS, "settlement_demand_id": taken},
                              "settlement demand")):
        err = refusal(world, (name, args))
        assert err.reason == "id_in_use" and err.details["used_by"] == used_by
        assert err.details.get("used_in_profile") == used_in
        article = "an" if used_by[0] in "io" else "a"
        assert err.message.startswith(
            f"{kind} id '{taken}' is already {article} {used_by} of profile '{used_in or SCHEME}'"), err.message
        assert "already used in the document" not in err.message
    # A fee of that id in another profile is not a collision for a contract.
    apply(world, ("add_fee", {**_FEE_ARGS, "fee_id": "fee_processor_services"}))


# ------------------------------------- a draft section of another type
#
# An operation that adds into a list of the draft refuses when the draft holds
# a value of another type there; it does not replace what the author wrote.

_WRONG = [5, True, "x", {"a": 1}]


def _wrong_typed_writes(doc: dict[str, Any], wrong: Any) -> list[tuple[str, tuple[str, dict[str, Any]]]]:
    """Put `wrong` where each list belongs; return (path fragment, operation)."""
    scheme = profile_of(doc, SCHEME)
    scheme["fee_sequences"][0]["fees"] = wrong
    scheme["settlement_demand_sequences"][0]["settlement_demands"] = wrong
    intent_of(doc, ACQUIRER, "Purchase-Presentment")["destinations"] = wrong
    fee_of(doc, "processor_services_pipeline", "fee_processor_services")["non_payment_sequence"] = wrong
    return [
        (f"fee_sequences[{scheme['fee_sequences'][0]['sequence_id']}].fees",
         ("add_fee", {**_FEE_ARGS, "fee_id": "fee_probe"})),
        (f"settlement_demand_sequences[{scheme['settlement_demand_sequences'][0]['sequence_id']}].settlement_demands",
         ("add_settlement_demand", {**_DEMAND_ARGS, "settlement_demand_id": "sd_probe"})),
        (f"pipeline.pipeline_profiles[{ACQUIRER}].transaction_intents[Purchase-Presentment].destinations",
         ("add_destination", {"pipeline_profile_id": ACQUIRER, "intent_id": "Purchase-Presentment",
                              "destination_role": "ctx.instrument", "outgoing_intent_id": "Probe-Out"})),
        ("pipeline.pipeline_profiles[processor_services_pipeline].fee_sequences[processor_fee_sequence]"
         ".fees[fee_processor_services].non_payment_sequence",
         ("add_non_payment_step", {"pipeline_profile_id": "processor_services_pipeline",
                                   "fee_id": "fee_processor_services", "event_type": "warning",
                                   "date_policy": "same_day", "text": "Late."})),
    ]


@pytest.mark.parametrize("wrong", _WRONG, ids=repr)
def test_wrong_typed_section_write_is_refused_not_replaced(world, wrong):
    for fragment, operation in _wrong_typed_writes(world, wrong):
        err = refusal(world, operation)
        assert err.reason == "not_allowed", (operation[0], err.reason, err.message)
        assert fragment in err.details["path"] and err.details["expected"] == "list"
        assert err.details["path"].startswith("pipeline.pipeline_profiles[") and fragment in err.message
        assert err.details["found"] == type(wrong).__name__
    # The whole pipeline section of another type: create_pipeline does not replace it.
    world["pipeline"] = wrong
    err = refusal(world, ("create_pipeline", {}))
    if isinstance(wrong, dict):
        assert err.reason == "nothing_to_change"  # a mapping is a pipeline section
    else:
        assert err.reason == "not_allowed" and err.details == {
            "path": "pipeline", "expected": "mapping", "found": type(wrong).__name__}


def test_wrong_typed_section_an_absent_or_null_list_is_still_created(world):
    for value in (None, "absent"):
        doc = copy.deepcopy(world)
        operations = _wrong_typed_writes(doc, None)
        if value == "absent":
            scheme = profile_of(doc, SCHEME)
            del scheme["fee_sequences"][0]["fees"]
            del scheme["settlement_demand_sequences"][0]["settlement_demands"]
            del intent_of(doc, ACQUIRER, "Purchase-Presentment")["destinations"]
            del fee_of(doc, "processor_services_pipeline", "fee_processor_services")["non_payment_sequence"]
        out = apply(doc, *(operation for _, operation in operations))
        scheme = profile_of(out, SCHEME)
        assert [fee["fee_id"] for fee in scheme["fee_sequences"][0]["fees"]] == ["fee_probe"]
        assert [x["settlement_demand_id"] for x in
                scheme["settlement_demand_sequences"][0]["settlement_demands"]] == ["sd_probe"]
        assert len(intent_of(out, ACQUIRER, "Purchase-Presentment")["destinations"]) == 1
        assert len(fee_of(out, "processor_services_pipeline", "fee_processor_services")["non_payment_sequence"]) == 1
        doc = copy.deepcopy(world)
        if value is None:
            doc["pipeline"] = None
        else:
            del doc["pipeline"]
        assert apply(doc, ("create_pipeline", {}))["pipeline"] == {
            "pipeline_schema_version": "v3_runtime", "pipeline_profiles": []}


def test_wrong_typed_ids_do_not_break_the_penalty_id_check(world):
    """A fee id of the draft that is a mapping is compared, not hashed."""
    scheme = profile_of(world, SCHEME)
    scheme["fee_sequences"][0]["fees"][0]["fee_id"] = {"a": 1}
    scheme["settlement_demand_sequences"][0]["settlement_demands"][0]["settlement_demand_id"] = [5, "x", None]
    step = {"event_type": "penalty", "date_policy": "same_day", "text": "Late charge.",
            "fixed_amount": {"amount": 5, "currency": "USD"}}
    target = {"pipeline_profile_id": SCHEME, "fee_id": "fee_scheme_access_refund"}
    err = refusal(world, ("add_non_payment_step", {**target, **step, "penalty_fee_id": "sd_scheme_refund_clearing"}))
    assert err.reason == "id_in_use" and err.details["used_by"] == "settlement demand"
    apply(world, ("add_non_payment_step", {**target, **step, "penalty_fee_id": "fee_probe_penalty"}))
