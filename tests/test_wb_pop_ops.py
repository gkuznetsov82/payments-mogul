"""World Builder editor: the Pops operation family (spec 97 §Pops).

Handoff 98, spec 97 acceptance criteria 1, 2 and 4 for the operations of
`engine/world_builder/editor/operations/pop_ops.py`:

- every Pop operation is in the catalog with described arguments and codes;
- every Pop operation runs on `configs/prototype_v3_runtime_example.yaml` and
  either applies (and the loader still accepts the world where the edit is
  meant to keep it valid) or is refused with a named reason (criterion 2);
- a batch that omits a Pop's claim opening row is refused, names the missing
  companion, and leaves the document unchanged (criterion 4);
- `create_pop` applies to the blank `v3_runtime` skeleton (criterion 1).

The ids used here are the ids of the two shipped documents the tests load.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from engine.config import models
from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
from engine.world_builder.editor.errors import EditorError, OperationError
from engine.world_builder.editor.operations import pop_ops
from engine.world_builder.editor.session import SessionStore
from engine.world_builder.editor.templates import template_yaml
from engine.world_builder.validation import validate_yaml_string

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "v3_pipeline_full.yaml"

POP_OPERATIONS = (
    "create_pop", "update_pop", "clone_pop", "set_own_funds", "bind_pop_custodian",
    "unbind_pop_custodian", "create_spending_need", "update_spending_need",
    "delete_spending_need", "create_product_link", "update_product_link",
    "delete_product_link", "create_channel_link", "update_channel_link", "delete_channel_link",
)

# Ids of configs/prototype_v3_runtime_example.yaml.
POP = "pop_main"
BANK_VENDOR = "vendor_proto_bank"
BANK = "prod_proto_bank_deposits"
ALPHA = "prod_prepaid_alpha"
BETA = "prod_prepaid_beta"
CHANNEL = "prod_card_acceptance"
ACQUIRER = "prod_acquiring"
GROCERY = {"geography": "domestic", "category": "grocery", "presence": "in_person"}
TRAVEL = {"geography": "overseas", "category": "travel", "presence": "in_person"}


# --------------------------------------------------------------------- helpers


@pytest.fixture()
def default_doc() -> dict[str, Any]:
    return d.parse_yaml(DEFAULT_PATH.read_text(encoding="utf-8"))


@pytest.fixture()
def fixture_doc() -> dict[str, Any]:
    return d.parse_yaml(FIXTURE_PATH.read_text(encoding="utf-8"))


def op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


def run(doc: dict[str, Any], *operations: dict[str, Any]) -> registry.OpContext:
    return registry.run_batch(doc, list(operations))


def refused(doc: dict[str, Any], *operations: dict[str, Any]) -> OperationError:
    """The refusal of a batch; the submitted document is left as it was."""
    before = copy.deepcopy(doc)
    with pytest.raises(OperationError) as caught:
        registry.run_batch(doc, list(operations))
    assert doc == before
    return caught.value


def report(doc: dict[str, Any]):
    return validate_yaml_string(d.dump_yaml(doc))


def assert_valid(doc: dict[str, Any]) -> None:
    result = report(doc)
    assert result.valid, [(e.code, e.message) for e in result.errors]


def error_codes(doc: dict[str, Any]) -> list[str]:
    return [e.code for e in report(doc).errors]


def pop_of(doc: dict[str, Any], pop_id: str = POP) -> dict[str, Any]:
    return d.require_pop(doc, pop_id)


def bank(doc: dict[str, Any]) -> dict[str, Any]:
    return d.require_product(doc, BANK, BANK_VENDOR)[1]


def claim_row(doc: dict[str, Any], holder_id: str, claim_ref: str = "own_funds") -> Any:
    return next((r for r in bank(doc)["deposit_opening_balances"]
                 if r["holder_id"] == holder_id and r["claim_ref"] == claim_ref), None)


def put_claim_row(doc: dict[str, Any], holder_id: str, amount: float, claim_ref: str = "own_funds") -> None:
    """Author the Pop's opening row on the custodian directly in the parsed
    document, and keep the custodian's opening cash equal to the sum of its
    rows (the operation that does this belongs to another family)."""
    rows = bank(doc)["deposit_opening_balances"]
    row = claim_row(doc, holder_id, claim_ref)
    if row is None:
        rows.append({"holder_id": holder_id, "claim_ref": claim_ref,
                     "opening_amount": amount, "currency": "USD"})
    else:
        row["opening_amount"] = amount
    _cover_claims(doc)


def drop_claim_row(doc: dict[str, Any], holder_id: str, claim_ref: str = "own_funds") -> None:
    bank(doc)["deposit_opening_balances"].remove(claim_row(doc, holder_id, claim_ref))


def _cover_claims(doc: dict[str, Any]) -> None:
    product = bank(doc)
    total = sum(r["opening_amount"] for r in product["deposit_opening_balances"])
    cash = d.container_openings(product)
    assert len(cash) == 1
    cash[0]["opening_amount"] = total


def new_pop(**overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "pop_id": "pop_new",
        "pop_label": "New segment",
        "pop_count": 1000,
        "daily_onboard": 0.05,
        "daily_active": 0.3,
        "daily_transact_amount": 12,
        "refund_to_purchase_ratio": 0.0,
        "own_funds": {"opening_amount": 50, "daily_income": 5},
        "spending_needs": [dict(GROCERY, share=1.0, avg_ticket=10)],
    }
    args.update(overrides)
    return args


def fact(ctx: registry.OpContext, amount: str) -> dict[str, Any]:
    return next(f for f in ctx.money_facts if f["amount"] == amount)


# --------------------------------------------------------------------- catalog


def test_pop_family_registers_exactly_its_operations():
    registered = {s.name for s in registry.all_specs() if s.handler.__module__ == pop_ops.__name__}
    assert registered == set(POP_OPERATIONS)
    for name in POP_OPERATIONS:
        spec = registry.get_spec(name)
        assert spec.group == "pops"
        assert not spec.kit


def test_pop_operations_are_declared_for_a_form_and_a_model():
    def check(schema: dict[str, Any], where: str) -> None:
        assert schema.get("description"), f"{where} has no description"
        for key, sub in (schema.get("properties") or {}).items():
            check(sub, f"{where}.{key}")

    for name in POP_OPERATIONS:
        spec = registry.get_spec(name)
        assert spec.summary
        assert spec.codes, f"{name} names no validation code"
        assert "pop_id" in spec.required
        for param, schema in spec.params.items():
            check(schema, f"{name}.{param}")
            if isinstance(schema.get("items"), dict):
                for key, sub in (schema["items"].get("properties") or {}).items():
                    check(sub, f"{name}.{param}[].{key}")


def test_retired_fields_are_not_arguments_anywhere():
    for name in POP_OPERATIONS:
        text = json.dumps(registry.get_spec(name).input_schema())
        for retired in ("daily_load", "daily_withdraw", "daily_transact_count"):
            assert retired not in text, f"{name} offers the retired {retired}"


def test_retired_fields_are_refused_by_name(default_doc):
    error = refused(default_doc, op("update_product_link", pop_id=POP, product_id=ALPHA, daily_load=0.1))
    assert error.reason == "unknown_argument"
    error = refused(default_doc, op("update_pop", pop_id=POP, daily_transact_count=2))
    assert error.reason == "unknown_argument"
    error = refused(default_doc, op("create_pop", **new_pop(
        product_links=[{"product_id": ALPHA, "daily_withdraw": 0.1}])))
    assert error.reason == "unknown_argument"
    assert error.details["unknown"] == ["daily_withdraw"]
    error = refused(default_doc, op("create_pop", **new_pop(
        own_funds={"opening_amount": 1, "daily_income": 1, "balance": 3})))
    assert error.reason == "unknown_argument"


# ------------------------------------------- criterion 2: every operation runs
#
# One row per operation, on configs/prototype_v3_runtime_example.yaml: a batch
# that applies and leaves a world the loader accepts, and a batch that is
# refused with the named reason.

_BANKED_AT_ONE = {"opening_amount": 50, "daily_income": 5,
                  "custodian_product": {"product_id": BANK}, "cash_share": 1}

APPLIES = {
    "create_pop": [op("create_pop", **new_pop(
        product_links=[{"product_id": ALPHA, "load_target_amount": 20, "loads_per_month": 1}],
        channel_links=[{"product_id": CHANNEL, "spend_share": 0.5}]))],
    "update_pop": [op("update_pop", pop_id=POP, pop_label="Renamed segment", daily_active=0.5,
                      daily_transact_amount=30, refund_to_purchase_ratio=0.02)],
    # A clone of a banked Pop needs its own opening row; a clone of an
    # unbanked Pop needs nothing else.
    "clone_pop": [op("create_pop", **new_pop()),
                  op("clone_pop", pop_id="pop_new", new_pop_id="pop_copy", pop_label="Copy")],
    "set_own_funds": [op("set_own_funds", pop_id=POP, daily_income=31)],
    "bind_pop_custodian": [op("create_pop", **new_pop()),
                           op("bind_pop_custodian", pop_id="pop_new",
                              custodian_product={"vendor_id": BANK_VENDOR, "product_id": BANK},
                              cash_share=1)],
    # Another Pop stays banked, so the rail keeps its `load_payer` debtor.
    "unbind_pop_custodian": [op("create_pop", **new_pop(own_funds=_BANKED_AT_ONE)),
                             op("unbind_pop_custodian", pop_id=POP)],
    "create_spending_need": [
        op("update_spending_need", pop_id=POP, **GROCERY, share=0.3),
        op("create_spending_need", pop_id=POP, geography="domestic", category="pharmacy",
           presence="in_person", share=0.1, avg_ticket=9)],
    "update_spending_need": [
        op("update_spending_need", pop_id=POP, **GROCERY, share=0.35, avg_ticket=20),
        op("update_spending_need", pop_id=POP, **TRAVEL, share=0.2, new_category="lodging")],
    "delete_spending_need": [
        op("delete_spending_need", pop_id=POP, **TRAVEL),
        op("update_spending_need", pop_id=POP, **GROCERY, share=0.55)],
    "create_product_link": [
        op("delete_product_link", pop_id=POP, product_id=BETA),
        op("create_product_link", pop_id=POP, product_id=BETA, known=True, onboarded_count=0,
           load_target_amount={"amount": 50, "currency": "USD"}, loads_per_month=1,
           withdraws_per_month=0, opening_balance=0, daily_attrition=0.02)],
    "update_product_link": [op("update_product_link", pop_id=POP, vendor_id="vendor_alpha",
                               product_id=ALPHA, loads_per_month=4, load_target_amount=150,
                               daily_attrition=0.02, known=True, onboarded_count=10)],
    "delete_product_link": [op("delete_product_link", pop_id=POP, product_id=BETA)],
    "create_channel_link": [
        op("delete_channel_link", pop_id=POP, product_id=CHANNEL),
        op("create_channel_link", pop_id=POP, product_id=CHANNEL, spend_share=0.8)],
    "update_channel_link": [op("update_channel_link", pop_id=POP, product_id=CHANNEL,
                               spend_share=0.7, known=True)],
    "delete_channel_link": [op("delete_channel_link", pop_id=POP, product_id=CHANNEL)],
}

REFUSED = {
    "create_pop": ([op("create_pop", **new_pop(pop_id=POP))], "id_in_use"),
    "update_pop": ([op("update_pop", pop_id=POP)], "nothing_to_change"),
    "clone_pop": ([op("clone_pop", pop_id=POP, new_pop_id="pop_copy")], "missing_companion"),
    "set_own_funds": ([op("set_own_funds", pop_id=POP, opening_amount=100)], "missing_companion"),
    "bind_pop_custodian": ([op("bind_pop_custodian", pop_id=POP,
                               custodian_product={"product_id": ALPHA}, cash_share=0.2)], "not_allowed"),
    "unbind_pop_custodian": ([op("unbind_pop_custodian", pop_id="pop_absent")], "not_found"),
    "create_spending_need": ([op("create_spending_need", pop_id=POP, **GROCERY, share=0.1,
                                 avg_ticket=9)], "id_in_use"),
    "update_spending_need": ([op("update_spending_need", pop_id=POP, **GROCERY, share=0.9)],
                             "invalid_argument"),
    "delete_spending_need": ([op("delete_spending_need", pop_id=POP, **TRAVEL)], "invalid_argument"),
    "create_product_link": ([op("create_product_link", pop_id=POP, product_id="prod_absent")],
                            "not_found"),
    "update_product_link": ([op("update_product_link", pop_id=POP, product_id=CHANNEL,
                                loads_per_month=1)], "not_found"),
    "delete_product_link": ([op("delete_product_link", pop_id=POP, product_id=ALPHA,
                                vendor_id="vendor_beta")], "not_found"),
    "create_channel_link": ([op("create_channel_link", pop_id=POP, product_id=ACQUIRER,
                                spend_share=0.1)], "not_allowed"),
    "update_channel_link": ([op("update_channel_link", pop_id=POP, product_id=CHANNEL,
                                spend_share=1.5)], "invalid_argument"),
    "delete_channel_link": ([op("delete_channel_link", pop_id=POP, product_id=ALPHA)], "not_found"),
}


def test_every_pop_operation_has_a_run_on_the_default_config():
    assert set(APPLIES) == set(POP_OPERATIONS)
    assert set(REFUSED) == set(POP_OPERATIONS)
    for name in POP_OPERATIONS:
        assert any(entry["op"] == name for entry in APPLIES[name])
        assert REFUSED[name][0][-1]["op"] == name


@pytest.mark.parametrize("name", POP_OPERATIONS)
def test_operation_applies_on_default_config_and_the_loader_accepts(name, default_doc):
    before = copy.deepcopy(default_doc)
    ctx = run(default_doc, *APPLIES[name])
    assert default_doc == before, "run_batch works on a copy"
    assert ctx.doc != before
    assert name in [entry["op"] for entry in ctx.expanded]
    assert_valid(ctx.doc)


@pytest.mark.parametrize("name", POP_OPERATIONS)
def test_operation_is_refused_on_default_config_with_a_named_reason(name, default_doc):
    batch, reason = REFUSED[name]
    error = refused(default_doc, *batch)
    assert error.reason == reason
    assert error.operation == name
    assert error.message


# ----------------------------------------------------------------- create_pop


def test_create_pop_on_blank_skeleton():
    """Criterion 1: `create_pop` can be previewed on the blank skeleton."""
    doc = d.parse_yaml(template_yaml("blank_v3"))
    ctx = run(doc, op("create_pop", **new_pop()))
    pop = pop_of(ctx.doc, "pop_new")
    assert pop["product_links"] == [] and pop["channel_links"] == []
    # No Pop authors a money field yet: the skeleton's money.enforce_money_object decides.
    assert doc["money"]["enforce_money_object"] is True
    assert pop["own_funds"] == {"opening_amount": {"amount": 50, "currency": "USD"},
                                "daily_income": {"amount": 5, "currency": "USD"}}
    assert pop["daily_transact_amount"] == {"amount": 12, "currency": "USD"}
    # The skeleton has no vendor yet; the Pop is no longer what is missing.
    assert error_codes(ctx.doc) == ["E_WORLD_MISSING_VENDOR"]


def test_create_pop_writes_chapter_40_fields_in_the_documents_money_form(default_doc):
    ctx = run(default_doc, op("create_pop", **new_pop(
        region_id="region_x",
        product_links=[{"product_id": ALPHA, "opening_balance": 0, "load_target_amount": 20}],
        channel_links=[{"vendor_id": "vendor_merchants_row", "product_id": CHANNEL, "spend_share": 0.25}])))
    pop = pop_of(ctx.doc, "pop_new")
    assert pop["pop_label"] == "New segment" and pop["pop_count"] == 1000
    assert pop["region_id"] == "region_x"
    # The default world authors these Pop money fields as money objects ...
    assert pop["daily_transact_amount"] == {"amount": 12, "currency": "USD"}
    assert pop["own_funds"]["opening_amount"] == {"amount": 50, "currency": "USD"}
    assert pop["own_funds"]["daily_income"] == {"amount": 5, "currency": "USD"}
    assert pop["spending_needs"] == [dict(GROCERY, share=1.0, avg_ticket={"amount": 10, "currency": "USD"})]
    assert pop["product_links"] == [{
        "vendor_id": "vendor_alpha", "product_id": ALPHA, "known": True, "onboarded_count": 0,
        "load_target_amount": {"amount": 20, "currency": "USD"},
        # ... and every link opening_balance as a scalar.
        "opening_balance": 0}]
    assert pop["channel_links"] == [{
        "vendor_id": "vendor_merchants_row", "product_id": CHANNEL, "known": True, "spend_share": 0.25}]
    # The region does not exist: written, and the loader reports it.
    assert error_codes(ctx.doc) == ["E_REGION_NOT_FOUND"]


def test_create_pop_names_the_pop_cash(default_doc):
    ctx = run(default_doc, op("create_pop", **new_pop()))
    cash = fact(ctx, "Pop cash")
    assert cash["opening_amount"] == 50000.0  # cash_share 1 x 50 x 1000
    assert "own_funds.opening_amount" in cash["profile_and_field"]
    assert "pop_new" in cash["holder"]
    assert cash["payment_source"] and cash["runtime_resolution"]
    assert cash["operation"] == "create_pop"
    assert not [f for f in ctx.money_facts if f["amount"] == "Pop bank claim"]


def test_create_pop_requires_needs_that_sum_to_one(default_doc):
    error = refused(default_doc, op("create_pop", **new_pop(spending_needs=[])))
    assert error.reason == "invalid_argument"
    assert error.details["codes"] == ["E_SPENDING_NEEDS_INVALID"]

    error = refused(default_doc, op("create_pop", **new_pop(
        spending_needs=[dict(GROCERY, share=0.6, avg_ticket=10), dict(TRAVEL, share=0.3, avg_ticket=80)])))
    assert error.reason == "invalid_argument"
    assert error.details["codes"] == ["E_SPENDING_NEEDS_INVALID"]
    assert error.details["sum"] == 0.9
    assert "0.9" in error.message

    error = refused(default_doc, op("create_pop", **new_pop(
        spending_needs=[dict(GROCERY, share=0.5, avg_ticket=10), dict(GROCERY, share=0.5, avg_ticket=8)])))
    assert error.reason == "id_in_use"

    error = refused(default_doc, op("create_pop", **new_pop(
        spending_needs=[dict(GROCERY, share=1.0)])))
    assert error.reason == "invalid_argument"  # avg_ticket is missing

    error = refused(default_doc, op("create_pop", **{k: v for k, v in new_pop().items() if k != "own_funds"}))
    assert error.reason == "missing_argument"
    assert error.details["missing"] == ["own_funds"]


def test_create_pop_refuses_links_the_loader_would_reject(default_doc):
    error = refused(default_doc, op("create_pop", **new_pop(product_links=[{"product_id": "prod_absent"}])))
    assert error.reason == "not_found"
    assert error.details["codes"] == ["E_LINK_TARGET_MISSING"]

    error = refused(default_doc, op("create_pop", **new_pop(
        channel_links=[{"product_id": ALPHA, "spend_share": 0.5}])))
    assert error.reason == "not_allowed"
    assert error.details["codes"] == ["E_CHANNEL_LINK_CLASS_INVALID"]

    error = refused(default_doc, op("create_pop", **new_pop(
        channel_links=[{"product_id": CHANNEL, "spend_share": 0.5},
                       {"product_id": CHANNEL, "spend_share": 0.2}])))
    assert error.reason == "id_in_use"
    assert error.details["codes"] == ["E_CHANNEL_LINK_DUPLICATE"]


def test_create_banked_pop_needs_its_opening_row(default_doc):
    banked = new_pop(own_funds={"opening_amount": 50, "daily_income": 5,
                                "custodian_product": {"product_id": BANK}, "cash_share": 0.5,
                                "claim_ref": "savings"})
    error = refused(default_doc, op("create_pop", **banked))
    assert error.reason == "missing_companion"
    assert error.details["companion"] == "set_deposit_opening"
    assert error.details["codes"] == ["E_POP_CLAIM_OPENING_INVALID"]
    assert error.details["expected"] == {
        "vendor_id": BANK_VENDOR, "product_id": BANK, "holder_id": "pop_new",
        "claim_ref": "savings", "opening_amount": 25000.0, "currency": "USD"}

    put_claim_row(default_doc, "pop_new", 25000.0, claim_ref="savings")
    ctx = run(default_doc, op("create_pop", **banked))
    own = pop_of(ctx.doc, "pop_new")["own_funds"]
    assert own["custodian_product"] == {"vendor_id": BANK_VENDOR, "product_id": BANK}
    assert own["cash_share"] == 0.5 and own["claim_ref"] == "savings"
    assert fact(ctx, "Pop cash")["opening_amount"] == 25000.0
    claim = fact(ctx, "Pop bank claim")
    assert claim["opening_amount"] == 25000.0
    assert "pop_new" in claim["holder"] and "savings" in claim["holder"]
    assert BANK in claim["profile_and_field"]
    assert_valid(ctx.doc)

    # A banked Pop authors cash_share; cash_share below 1 needs a custodian.
    error = refused(default_doc, op("create_pop", **new_pop(own_funds={
        "opening_amount": 50, "daily_income": 5, "custodian_product": {"product_id": BANK}})))
    assert error.reason == "missing_companion"
    assert error.details["companion"] == "cash_share"
    assert error.details["codes"] == ["E_CASH_SHARE_INVALID"]
    error = refused(default_doc, op("create_pop", **new_pop(own_funds={
        "opening_amount": 50, "daily_income": 5, "cash_share": 0.5})))
    assert error.reason == "missing_companion"
    assert error.details["companion"] == "custodian_product"


# ------------------------------------------------------- update_pop / clone_pop


def test_update_pop_keeps_the_money_form_and_refuses_an_unknown_pop(default_doc, fixture_doc):
    ctx = run(default_doc, op("update_pop", pop_id=POP, daily_transact_amount=30, region_id="r1"))
    pop = pop_of(ctx.doc)
    assert pop["daily_transact_amount"] == {"amount": 30, "currency": "USD"}
    assert pop["region_id"] == "r1"

    # The fixture authors this Pop's own funds as scalars; they stay scalars.
    ctx = run(fixture_doc, op("set_own_funds", pop_id=POP, opening_amount={"amount": 4, "currency": "USD"}))
    assert pop_of(ctx.doc)["own_funds"]["opening_amount"] == 4

    error = refused(default_doc, op("update_pop", pop_id="pop_absent", pop_label="x"))
    assert error.reason == "not_found"
    assert error.details["kind"] == "pop"


def test_update_pop_count_of_a_banked_pop_changes_the_expected_row(default_doc):
    change = op("update_pop", pop_id=POP, pop_count=5000)
    error = refused(default_doc, change)
    assert error.reason == "missing_companion"
    assert error.details["companion"] == "set_deposit_opening"
    assert error.details["expected"]["opening_amount"] == 800000.0  # 0.8 x 200 x 5000
    assert error.details["found"]["opening_amount"] == 1600000.0

    put_claim_row(default_doc, POP, 800000.0)
    ctx = run(default_doc, change)
    assert pop_of(ctx.doc)["pop_count"] == 5000
    assert fact(ctx, "Pop cash")["opening_amount"] == 200000.0
    assert fact(ctx, "Pop bank claim")["opening_amount"] == 800000.0
    assert_valid(ctx.doc)


def test_update_pop_count_of_an_unbanked_pop_needs_no_row(fixture_doc):
    ctx = run(fixture_doc, op("update_pop", pop_id=POP, pop_count=12000))
    assert pop_of(ctx.doc)["pop_count"] == 12000
    assert_valid(ctx.doc)


def test_clone_pop_copies_links_needs_and_own_funds_but_not_the_opening_row(default_doc):
    clone = op("clone_pop", pop_id=POP, new_pop_id="pop_copy", pop_label="Copy")
    error = refused(default_doc, clone)
    assert error.reason == "missing_companion"
    assert error.details["companion"] == "set_deposit_opening"
    assert error.details["expected"] == {
        "vendor_id": BANK_VENDOR, "product_id": BANK, "holder_id": "pop_copy",
        "claim_ref": "own_funds", "opening_amount": 1600000.0, "currency": "USD"}

    put_claim_row(default_doc, "pop_copy", 1600000.0)
    ctx = run(default_doc, clone)
    source, copy_ = pop_of(ctx.doc), pop_of(ctx.doc, "pop_copy")
    assert copy_["pop_label"] == "Copy"
    assert copy_["pop_count"] == source["pop_count"]
    for key in ("spending_needs", "own_funds", "product_links", "channel_links"):
        assert copy_[key] == source[key]
        assert copy_[key] is not source[key]  # a copy, not a shared object
    assert [p["pop_id"] for p in d.pops(ctx.doc)] == [POP, "pop_copy"]
    assert_valid(ctx.doc)

    assert refused(default_doc, op("clone_pop", pop_id=POP, new_pop_id=POP)).reason == "id_in_use"
    assert refused(default_doc, op("clone_pop", pop_id="pop_absent", new_pop_id="pop_x")).reason == "not_found"


def test_clone_pop_names_the_copied_opening_balances(fixture_doc):
    ctx = run(fixture_doc, op("clone_pop", pop_id="pop_qr", new_pop_id="pop_qr_2"))
    balance = fact(ctx, "Instrument opening balance")
    assert balance["opening_amount"] == 500000.0
    assert balance["pop_id"] == "pop_qr_2"
    # The issuer's opening customer-funds cash does not cover a third opening
    # balance: written, and the loader says so.
    assert error_codes(ctx.doc) == ["E_OPENING_CASH_SHORT"]


# ------------------------------------------------- own funds and the custodian


def test_set_own_funds_checks_the_row_only_when_the_claim_changes(default_doc):
    ctx = run(default_doc, op("set_own_funds", pop_id=POP, daily_income=31))
    assert pop_of(ctx.doc)["own_funds"]["daily_income"] == {"amount": 31, "currency": "USD"}
    assert_valid(ctx.doc)

    for change in (
        op("set_own_funds", pop_id=POP, opening_amount=100),
        op("set_own_funds", pop_id=POP, cash_share=0.5),
        op("set_own_funds", pop_id=POP, claim_ref="savings"),
    ):
        error = refused(default_doc, change)
        assert error.reason == "missing_companion"
        assert error.details["companion"] == "set_deposit_opening"
        assert error.details["codes"] == ["E_POP_CLAIM_OPENING_INVALID"]

    put_claim_row(default_doc, POP, 800000.0)
    ctx = run(default_doc, op("set_own_funds", pop_id=POP, opening_amount=100))
    assert pop_of(ctx.doc)["own_funds"]["opening_amount"] == {"amount": 100, "currency": "USD"}
    assert fact(ctx, "Pop cash")["opening_amount"] == 200000.0
    assert fact(ctx, "Pop bank claim")["opening_amount"] == 800000.0
    assert_valid(ctx.doc)


def test_set_own_funds_refusals(default_doc, fixture_doc):
    assert refused(default_doc, op("set_own_funds", pop_id=POP)).reason == "nothing_to_change"
    assert refused(default_doc, op("set_own_funds", pop_id="pop_absent", daily_income=1)).reason == "not_found"
    error = refused(default_doc, op("set_own_funds", pop_id=POP, custodian_product={"product_id": "prod_absent"}))
    assert error.reason == "not_found"
    assert error.details["codes"] == ["E_CUSTODIAN_INVALID"]
    # An unbanked Pop keeps everything as cash.
    error = refused(fixture_doc, op("set_own_funds", pop_id=POP, cash_share=0.4))
    assert error.reason == "missing_companion"
    assert error.details["companion"] == "custodian_product"
    # A Pop with no own_funds yet needs both amounts.
    del pop_of(fixture_doc)["own_funds"]
    error = refused(fixture_doc, op("set_own_funds", pop_id=POP, opening_amount=5))
    assert error.reason == "missing_money_fact"
    assert error.details["missing"] == ["daily_income"]
    ctx = run(fixture_doc, op("set_own_funds", pop_id=POP, opening_amount=5, daily_income=1))
    # No value to replace: the form the same field has on the other Pop of the fixture.
    assert pop_of(ctx.doc)["own_funds"] == {"opening_amount": 5, "daily_income": 1}
    assert_valid(ctx.doc)


def test_bind_pop_custodian_requires_the_matching_opening_row(default_doc):
    """Criterion 4 at the operation level: the batch that omits the row is
    refused and names it."""
    bind = op("bind_pop_custodian", pop_id=POP, custodian_product={"product_id": BANK}, cash_share=0.5)
    error = refused(default_doc, bind)
    assert error.reason == "missing_companion"
    assert error.operation == "bind_pop_custodian" and error.index == 0
    assert error.details["companion"] == "set_deposit_opening"
    assert error.details["codes"] == ["E_POP_CLAIM_OPENING_INVALID"]
    assert error.details["expected"] == {
        "vendor_id": BANK_VENDOR, "product_id": BANK, "holder_id": POP,
        "claim_ref": "own_funds", "opening_amount": 1000000.0, "currency": "USD"}

    put_claim_row(default_doc, POP, 1000000.0)
    ctx = run(default_doc, bind)
    own = pop_of(ctx.doc)["own_funds"]
    assert own["cash_share"] == 0.5
    assert own["custodian_product"] == {"vendor_id": BANK_VENDOR, "product_id": BANK}
    assert fact(ctx, "Pop cash")["opening_amount"] == 1000000.0
    claim = fact(ctx, "Pop bank claim")
    assert claim["opening_amount"] == 1000000.0
    assert claim["payment_source"] and claim["runtime_resolution"].startswith("claim first")
    assert_valid(ctx.doc)


def test_bind_pop_custodian_with_no_row_at_all(default_doc):
    drop_claim_row(default_doc, POP)
    bind = op("bind_pop_custodian", pop_id=POP, custodian_product={"product_id": BANK},
              cash_share=0.2, claim_ref="own_funds")
    error = refused(default_doc, bind)
    assert error.reason == "missing_companion"
    assert error.details["found"] is None
    assert error.details["expected"]["opening_amount"] == 1600000.0


def test_bind_pop_custodian_at_cash_share_one_allows_no_row(default_doc):
    bind = op("bind_pop_custodian", pop_id=POP, custodian_product={"product_id": BANK}, cash_share=1)
    error = refused(default_doc, bind)
    assert error.reason == "missing_companion"
    assert error.details["companion"] == "clear_deposit_opening"
    assert error.details["codes"] == ["E_POP_CLAIM_OPENING_INVALID"]
    assert error.details["found"]["holder_id"] == POP
    assert error.details["expected"]["opening_amount"] is None

    drop_claim_row(default_doc, POP)
    ctx = run(default_doc, bind)
    assert pop_of(ctx.doc)["own_funds"]["cash_share"] == 1
    assert fact(ctx, "Pop cash")["opening_amount"] == 2000000.0
    assert fact(ctx, "Pop bank claim")["opening_amount"] == 0.0
    assert_valid(ctx.doc)


def test_bind_pop_custodian_refuses_a_missing_or_wrong_custodian(default_doc):
    error = refused(default_doc, op("bind_pop_custodian", pop_id=POP,
                                    custodian_product={"product_id": "prod_absent"}, cash_share=0.2))
    assert error.reason == "not_found"
    assert error.details["codes"] == ["E_CUSTODIAN_INVALID"]
    # The product exists, under another vendor than the one named.
    error = refused(default_doc, op("bind_pop_custodian", pop_id=POP,
                                    custodian_product={"vendor_id": "vendor_alpha", "product_id": BANK},
                                    cash_share=0.2))
    assert error.reason == "not_found"
    error = refused(default_doc, op("bind_pop_custodian", pop_id=POP,
                                    custodian_product={"product_id": ALPHA}, cash_share=0.2))
    assert error.reason == "not_allowed"
    assert error.details["codes"] == ["E_CUSTODIAN_INVALID"]
    assert error.details["product_class"] == "RetailPayment-Card-Prepaid"
    error = refused(default_doc, op("bind_pop_custodian", pop_id=POP, custodian_product={"product_id": BANK}))
    assert error.reason == "missing_argument"
    assert error.details["missing"] == ["cash_share"]


def test_bind_pop_custodian_with_set_deposit_opening_in_the_same_batch(default_doc):
    assert registry.get_spec("set_deposit_opening") is not None, "set_deposit_opening is not registered"
    ctx = run(
        default_doc,
        op("bind_pop_custodian", pop_id=POP, custodian_product={"product_id": BANK}, cash_share=0.5),
        op("set_deposit_opening", vendor_id=BANK_VENDOR, product_id=BANK, holder_id=POP,
           claim_ref="own_funds", opening_amount=1000000.0, currency="USD"),
    )
    assert claim_row(ctx.doc, POP)["opening_amount"] == 1000000.0
    assert pop_of(ctx.doc)["own_funds"]["cash_share"] == 0.5
    # The custodian's opening cash still covers a smaller sum of rows.
    assert_valid(ctx.doc)


def test_bind_at_cash_share_one_with_clear_deposit_opening_in_the_same_batch(default_doc):
    assert registry.get_spec("clear_deposit_opening") is not None, "clear_deposit_opening is not registered"
    ctx = run(
        default_doc,
        op("bind_pop_custodian", pop_id=POP, custodian_product={"product_id": BANK}, cash_share=1),
        op("clear_deposit_opening", vendor_id=BANK_VENDOR, product_id=BANK, holder_id=POP,
           claim_ref="own_funds"),
    )
    assert claim_row(ctx.doc, POP) is None
    assert pop_of(ctx.doc)["own_funds"]["cash_share"] == 1
    assert_valid(ctx.doc)


def test_clone_banked_pop_with_set_deposit_opening_in_the_same_batch(default_doc):
    assert registry.get_spec("set_deposit_opening") is not None, "set_deposit_opening is not registered"
    ctx = run(
        default_doc,
        op("clone_pop", pop_id=POP, new_pop_id="pop_copy"),
        op("set_deposit_opening", product_id=BANK, holder_id="pop_copy", claim_ref="own_funds",
           opening_amount=1600000.0),
    )
    assert claim_row(ctx.doc, "pop_copy")["opening_amount"] == 1600000.0
    # The Pop's row is right; the custodian's opening cash is the next thing
    # the author sets (it no longer covers the sum of the rows).
    assert error_codes(ctx.doc) == ["E_CUSTODIAN_CASH_SHORT"]


def test_bind_first_pop_of_the_fixture_leaves_the_rail_debtor_to_the_loader(fixture_doc):
    """Binding the first Pop of a world changes who pays a Load; the
    operation writes the binding and the loader names what is still open."""
    custodian = next(p for _, p in d.iter_products(fixture_doc)
                     if p.get("product_class") == "CustodianProduct")
    ctx = run(fixture_doc, op("bind_pop_custodian", pop_id=POP,
                              custodian_product={"product_id": custodian["product_id"]}, cash_share=1))
    assert pop_of(ctx.doc)["own_funds"]["custodian_product"]["product_id"] == custodian["product_id"]
    assert error_codes(ctx.doc) == ["E_POP_SETTLEMENT_INVALID"]
    assert "E_POP_SETTLEMENT_INVALID" in registry.get_spec("bind_pop_custodian").codes


def test_unbind_pop_custodian_clears_the_custodian_the_share_and_the_row(default_doc):
    ctx = run(default_doc, op("unbind_pop_custodian", pop_id=POP))
    own = pop_of(ctx.doc)["own_funds"]
    assert "custodian_product" not in own
    assert own["cash_share"] == 1
    assert own["opening_amount"] == {"amount": 200.0, "currency": "USD"}
    assert claim_row(ctx.doc, POP) is None
    assert len(bank(ctx.doc)["deposit_opening_balances"]) == 4  # the issuers' rows stay
    assert [(r["kind"], r["id"]) for r in ctx.removed] == [("deposit_opening", f"{POP}/own_funds")]
    assert fact(ctx, "Pop cash")["opening_amount"] == 2000000.0
    assert not [f for f in ctx.money_facts if f["amount"] == "Pop bank claim"]
    # No Pop is banked any more, so the rail's Load debtor is the loader's
    # one remaining complaint; the Pop's own fields are accepted.
    assert error_codes(ctx.doc) == ["E_POP_SETTLEMENT_INVALID"]

    error = refused(ctx.doc, op("unbind_pop_custodian", pop_id=POP))
    assert error.reason == "nothing_to_change"


def test_set_own_funds_notes_a_row_left_under_the_old_claim_ref(default_doc):
    put_claim_row(default_doc, POP, 1600000.0, claim_ref="savings")
    ctx = run(default_doc, op("set_own_funds", pop_id=POP, claim_ref="savings"))
    assert pop_of(ctx.doc)["own_funds"]["claim_ref"] == "savings"
    note = next(n for n in ctx.notes if n["kind"] == "stale_deposit_opening")
    assert note["claim_ref"] == "own_funds"
    assert note["custodian_product"] == {"vendor_id": BANK_VENDOR, "product_id": BANK}
    # The row under the old reference names a claim no holder declares.
    assert error_codes(ctx.doc) == ["E_CLAIM_REF_INVALID"]


# -------------------------------------------------------------- spending needs


def test_need_shares_must_sum_to_one_after_the_batch(default_doc):
    create = op("create_spending_need", pop_id=POP, geography="domestic", category="pharmacy",
                presence="in_person", share=0.1, avg_ticket=9)
    error = refused(default_doc, create)
    assert error.reason == "invalid_argument"
    assert error.details["codes"] == ["E_SPENDING_NEEDS_INVALID"]
    assert error.details["sum"] == 1.1
    assert "1.1" in error.message

    # The companion may come later in the same batch.
    ctx = run(default_doc, create, op("update_spending_need", pop_id=POP, **GROCERY, share=0.3))
    needs = pop_of(ctx.doc)["spending_needs"]
    assert len(needs) == 5
    assert needs[-1] == {"geography": "domestic", "category": "pharmacy", "presence": "in_person",
                         "share": 0.1, "avg_ticket": {"amount": 9, "currency": "USD"}}
    assert needs[0]["share"] == 0.3
    assert_valid(ctx.doc)


def test_update_spending_need_changes_fields_and_key(default_doc):
    ctx = run(default_doc, op("update_spending_need", pop_id=POP, **TRAVEL, avg_ticket=150,
                              new_geography="domestic", new_category="lodging", new_presence="e_com"))
    need = pop_of(ctx.doc)["spending_needs"][3]
    assert need == {"geography": "domestic", "category": "lodging", "presence": "e_com",
                    "share": 0.15, "avg_ticket": {"amount": 150, "currency": "USD"}}
    assert_valid(ctx.doc)

    assert refused(default_doc, op("update_spending_need", pop_id=POP, **TRAVEL)).reason == "nothing_to_change"
    error = refused(default_doc, op("update_spending_need", pop_id=POP, geography="overseas",
                                    category="grocery", presence="in_person", share=0.1))
    assert error.reason == "not_found"
    assert error.details["kind"] == "spending need"
    error = refused(default_doc, op("update_spending_need", pop_id=POP, **TRAVEL,
                                    new_geography="domestic", new_category="grocery"))
    assert error.reason == "id_in_use"
    error = refused(default_doc, op("update_spending_need", pop_id=POP, **TRAVEL, new_geography="moon"))
    assert error.reason == "invalid_argument"


def test_delete_spending_need(default_doc, fixture_doc):
    error = refused(default_doc, op("delete_spending_need", pop_id=POP, **TRAVEL))
    assert error.details["codes"] == ["E_SPENDING_NEEDS_INVALID"]
    assert error.details["sum"] == 0.85

    ctx = run(default_doc, op("delete_spending_need", pop_id=POP, **TRAVEL),
              op("update_spending_need", pop_id=POP, **GROCERY, share=0.55))
    assert [n["category"] for n in pop_of(ctx.doc)["spending_needs"]] == ["grocery", "fnb", "shopping"]
    assert_valid(ctx.doc)

    # A Pop keeps at least one need.
    error = refused(fixture_doc, op("delete_spending_need", pop_id="pop_qr", **GROCERY))
    assert error.reason == "invalid_argument"
    assert error.details["needs"] == 0
    assert refused(default_doc, op("delete_spending_need", pop_id=POP, geography="overseas",
                                   category="grocery", presence="e_com")).reason == "not_found"


# --------------------------------------------------------------- product links


def test_create_product_link(default_doc):
    error = refused(default_doc, op("create_product_link", pop_id=POP, product_id=ALPHA))
    assert error.reason == "id_in_use"
    error = refused(default_doc, op("create_product_link", pop_id=POP, product_id="prod_absent"))
    assert error.reason == "not_found"
    assert error.details["codes"] == ["E_LINK_TARGET_MISSING"]
    # MAL is not a vendor: a link naming it has no target.
    error = refused(default_doc, op("create_product_link", pop_id=POP, vendor_id="MAL", product_id=ALPHA))
    assert error.reason == "not_found"
    assert refused(default_doc, op("create_product_link", pop_id="pop_absent", product_id=ALPHA)).reason == "not_found"

    ctx = run(default_doc, op("create_pop", **new_pop()),
              op("create_product_link", pop_id="pop_new", product_id=BETA))
    assert pop_of(ctx.doc, "pop_new")["product_links"] == [
        {"vendor_id": "vendor_beta", "product_id": BETA, "known": True, "onboarded_count": 0}]
    note = next(n for n in ctx.notes if n["kind"] == "default_applied")
    assert note["defaults"] == {"known": True, "onboarded_count": 0}
    assert note["operation"] == "create_product_link"
    assert_valid(ctx.doc)

    # An unbanked Pop pays its Load from cash, as the debtor ctx.pop.
    ctx = run(default_doc, op("create_pop", **new_pop()),
              op("create_product_link", pop_id="pop_new", product_id=BETA, known=True,
                 onboarded_count=0, load_target_amount=40, loads_per_month=2))
    assert not [n for n in ctx.notes if n["kind"] == "default_applied"]
    load = fact(ctx, "Load")
    assert "ctx.pop" in load["holder"] and load["payment_source"] == "the Pop's cash"


def test_product_link_opening_balance_is_a_named_money_fact(default_doc, fixture_doc):
    ctx = run(default_doc, op("update_product_link", pop_id=POP, product_id=ALPHA, opening_balance=1000))
    link = pop_of(ctx.doc)["product_links"][0]
    assert link["opening_balance"] == 1000  # the link authored a scalar; it stays one
    assert link["load_target_amount"] == {"amount": 200.0, "currency": "USD"}
    balance = fact(ctx, "Instrument opening balance")
    assert balance["profile_and_field"] == "world.pops[].product_links[].opening_balance"
    assert POP in balance["holder"] and ALPHA in balance["holder"]
    assert balance["opening_amount"] == 1000.0
    assert "customer_funds_cash_container" in balance["payment_source"]
    assert "E_OPENING_CASH_SHORT" in balance["runtime_resolution"]
    assert balance["issuer_cash_opening"] == 0.0
    assert balance["link_opening_balances_total"] == 1000.0
    # The issuer's opening cash does not cover it: written, loader reports it.
    assert error_codes(ctx.doc) == ["E_OPENING_CASH_SHORT"]

    # In the fixture the issuer's cash covers the two links; lowering one keeps it valid.
    ctx = run(fixture_doc, op("update_product_link", pop_id="pop_qr", product_id=ALPHA,
                              opening_balance=400000.0, withdraws_per_month=1))
    balance = fact(ctx, "Instrument opening balance")
    assert balance["opening_amount"] == 400000.0
    assert balance["link_opening_balances_total"] == 5400000.0
    assert_valid(ctx.doc)

    ctx = run(fixture_doc, op("delete_product_link", pop_id="pop_qr", product_id=ALPHA),
              op("create_product_link", pop_id="pop_qr", product_id=ALPHA, opening_balance=100.0,
                 load_target_amount=50, loads_per_month=30))
    assert fact(ctx, "Instrument opening balance")["opening_amount"] == 100.0
    assert_valid(ctx.doc)


def test_update_and_delete_product_link(default_doc):
    ctx = run(default_doc, op("update_product_link", pop_id=POP, product_id=BETA, known=False,
                              onboarded_count=5, loads_per_month=3, withdraws_per_month=1,
                              load_target_amount=90, daily_attrition=0.05))
    link = pop_of(ctx.doc)["product_links"][1]
    assert link["known"] is False and link["onboarded_count"] == 5
    assert link["loads_per_month"] == 3 and link["withdraws_per_month"] == 1
    assert link["load_target_amount"] == {"amount": 90, "currency": "USD"}
    assert link["daily_attrition"] == 0.05
    # The load target drives the Load; nothing opens at authoring. This Pop is banked.
    assert [f["amount"] for f in ctx.money_facts] == ["Load"]
    load = fact(ctx, "Load")
    assert "sd_load_pop_to_rail" in load["profile_and_field"]
    assert "load_payer" in load["holder"] and POP in load["holder"]
    assert load["opening_amount"] is None
    assert load["payment_source"].startswith("the Pop's claim")
    assert load["load_target_amount_per_unit"] == 90.0 and load["loads_per_month"] == 3
    assert_valid(ctx.doc)

    ctx = run(default_doc, op("update_product_link", pop_id=POP, product_id=BETA, daily_attrition=0.05))
    assert ctx.money_facts == []

    assert refused(default_doc, op("update_product_link", pop_id=POP, product_id=BETA)).reason == "nothing_to_change"
    assert refused(default_doc, op("update_product_link", pop_id=POP, product_id="prod_absent",
                                   known=True)).reason == "not_found"

    ctx = run(default_doc, op("delete_product_link", pop_id=POP, vendor_id="vendor_beta", product_id=BETA))
    assert [l["product_id"] for l in pop_of(ctx.doc)["product_links"]] == [ALPHA]
    assert_valid(ctx.doc)
    assert refused(ctx.doc, op("delete_product_link", pop_id=POP, product_id=BETA)).reason == "not_found"


# --------------------------------------------------------------- channel links


def test_create_channel_link(default_doc, fixture_doc):
    error = refused(default_doc, op("create_channel_link", pop_id=POP, product_id=CHANNEL, spend_share=0.1))
    assert error.reason == "id_in_use"
    assert error.details["codes"] == ["E_CHANNEL_LINK_DUPLICATE"]
    error = refused(default_doc, op("create_channel_link", pop_id=POP, product_id="prod_absent", spend_share=0.1))
    assert error.reason == "not_found"
    assert error.details["codes"] == ["E_CHANNEL_LINK_TARGET_MISSING"]
    error = refused(default_doc, op("create_channel_link", pop_id=POP, product_id=ACQUIRER, spend_share=0.1))
    assert error.reason == "not_allowed"
    assert error.details["codes"] == ["E_CHANNEL_LINK_CLASS_INVALID"]
    assert refused(default_doc, op("create_channel_link", pop_id=POP, product_id=ALPHA)).reason == "missing_argument"

    # The fixture has a second channel; one Pop's spend_share sum stays at most 1.
    create = op("create_channel_link", pop_id=POP, product_id="prod_qr_acceptance", spend_share=0.5)
    error = refused(fixture_doc, create)
    assert error.reason == "invalid_argument"
    assert error.details["codes"] == ["E_CHANNEL_SHARE_INVALID"]
    assert error.details["sum"] == 1.5

    ctx = run(fixture_doc, create,
              op("update_channel_link", pop_id=POP, product_id="prod_card_acceptance", spend_share=0.5))
    assert pop_of(ctx.doc)["channel_links"] == [
        {"vendor_id": "vendor_merchants_row", "product_id": "prod_card_acceptance", "known": True, "spend_share": 0.5},
        {"vendor_id": "vendor_qr_row", "product_id": "prod_qr_acceptance", "known": True, "spend_share": 0.5}]
    assert_valid(ctx.doc)


def test_update_and_delete_channel_link(default_doc):
    ctx = run(default_doc, op("update_channel_link", pop_id=POP, product_id=CHANNEL, known=False, spend_share=0.4))
    assert pop_of(ctx.doc)["channel_links"] == [
        {"vendor_id": "vendor_merchants_row", "product_id": CHANNEL, "known": False, "spend_share": 0.4}]
    assert_valid(ctx.doc)

    error = refused(default_doc, op("update_channel_link", pop_id=POP, product_id=CHANNEL, spend_share=1.5))
    assert error.details["codes"] == ["E_CHANNEL_SHARE_INVALID"]
    assert refused(default_doc, op("update_channel_link", pop_id=POP, product_id=CHANNEL)).reason == "nothing_to_change"
    assert refused(default_doc, op("update_channel_link", pop_id=POP, product_id=ALPHA, known=True)).reason == "not_found"

    ctx = run(default_doc, op("delete_channel_link", pop_id=POP, product_id=CHANNEL))
    assert pop_of(ctx.doc)["channel_links"] == []
    assert_valid(ctx.doc)  # a Pop with no channel link is a warning, not an error
    assert "W_POP_NO_CHANNEL_LINKS" in [w.code for w in report(ctx.doc).warnings]


# --------------------------------------------------- criterion 4 in a session


def test_session_preview_that_omits_the_claim_row_leaves_the_session_unchanged():
    session = SessionStore().open(template="prototype_v3_runtime_example")
    text, revision = session.yaml_text, session.revision
    document = copy.deepcopy(session.doc)

    with pytest.raises(EditorError) as caught:
        session.preview([op("bind_pop_custodian", pop_id=POP,
                            custodian_product={"product_id": BANK}, cash_share=0.5)])
    error = caught.value
    assert error.status == 422 and error.reason == "operation_refused"
    refusal = error.extra["refusal"]
    assert refusal["reason"] == "missing_companion"
    assert refusal["operation"] == "bind_pop_custodian"
    assert refusal["details"]["codes"] == ["E_POP_CLAIM_OPENING_INVALID"]
    assert refusal["details"]["companion"] == "set_deposit_opening"
    assert refusal["details"]["expected"]["opening_amount"] == 1000000.0

    assert session.yaml_text == text and session.revision == revision
    assert session.doc == document
    assert session.previews == {}
    assert session.valid and not session.dirty


def test_session_preview_of_a_pop_edit_returns_money_facts_and_validation():
    session = SessionStore().open(template="prototype_v3_runtime_example")
    text = session.yaml_text
    body = session.preview([op("set_own_funds", pop_id=POP, daily_income=31)])
    assert body["valid"] is True
    assert [f["amount"] for f in body["money_facts"]] == ["Pop cash", "Pop bank claim"]
    assert [e["op"] for e in body["expanded_operations"]] == ["set_own_funds"]
    assert body["diff"]
    assert session.yaml_text == text  # a preview does not change the draft


# ------------------------------------------------- review findings (handoff 98)
#
# One group of tests per finding id of the delivery review.


def test_money_form_not_document_form_scalar_takes_the_default_currency(default_doc):
    """A scalar is by contract in money.default_currency: written over a money
    object in another currency it does not keep that currency."""
    pop = pop_of(default_doc)
    pop["daily_transact_amount"] = {"amount": 22.5, "currency": "EUR"}
    pop["spending_needs"][0]["avg_ticket"] = {"amount": 18.0, "currency": "EUR"}
    assert error_codes(default_doc) == ["E_AMOUNT_CURRENCY_MISMATCH"]

    ctx = run(default_doc,
              op("update_pop", pop_id=POP, daily_transact_amount=30),
              op("update_spending_need", pop_id=POP, **GROCERY, avg_ticket=19))
    assert pop_of(ctx.doc)["daily_transact_amount"] == {"amount": 30, "currency": "USD"}
    assert pop_of(ctx.doc)["spending_needs"][0]["avg_ticket"] == {"amount": 19, "currency": "USD"}
    assert_valid(ctx.doc)

    # A money object the caller gives keeps the currency the caller gave.
    ctx = run(default_doc, op("update_pop", pop_id=POP, daily_transact_amount={"amount": 30, "currency": "EUR"}))
    assert pop_of(ctx.doc)["daily_transact_amount"] == {"amount": 30, "currency": "EUR"}


def test_money_form_not_document_form_follows_the_same_field_of_other_entries(fixture_doc):
    """The fixture authors daily_transact_amount as a money object and every
    other Pop money field as a scalar: a new value takes the form of its field."""
    ctx = run(fixture_doc, op("create_spending_need", pop_id="pop_qr", geography="overseas",
                              category="travel", presence="e_com", share=0, avg_ticket=40))
    assert [n["avg_ticket"] for n in pop_of(ctx.doc, "pop_qr")["spending_needs"]] == [10.0, 40]

    ctx = run(fixture_doc, op("create_pop", **new_pop(
        own_funds={"opening_amount": {"amount": 50, "currency": "USD"}, "daily_income": 5},
        product_links=[{"product_id": ALPHA, "load_target_amount": 20, "opening_balance": 0}])))
    pop = pop_of(ctx.doc, "pop_new")
    assert pop["daily_transact_amount"] == {"amount": 12, "currency": "USD"}
    assert pop["own_funds"] == {"opening_amount": 50, "daily_income": 5}
    assert pop["spending_needs"][0]["avg_ticket"] == 10
    assert pop["product_links"][0]["load_target_amount"] == 20
    assert pop["product_links"][0]["opening_balance"] == 0
    assert_valid(ctx.doc)

    # A money object in another currency is never flattened to a scalar.
    ctx = run(fixture_doc, op("create_spending_need", pop_id="pop_qr", geography="overseas",
                              category="travel", presence="e_com", share=0,
                              avg_ticket={"amount": 40, "currency": "EUR"}))
    assert pop_of(ctx.doc, "pop_qr")["spending_needs"][-1]["avg_ticket"] == {"amount": 40, "currency": "EUR"}


def test_money_form_not_document_form_with_no_value_of_the_field_yet():
    """No Pop authors the field: money.enforce_money_object decides when the
    document has a money section, else the form the caller gave is kept."""
    as_objects = dict(
        daily_transact_amount={"amount": 12, "currency": "USD"},
        own_funds={"opening_amount": {"amount": 50, "currency": "USD"},
                   "daily_income": {"amount": 5, "currency": "USD"}},
        spending_needs=[dict(GROCERY, share=1.0, avg_ticket={"amount": 10, "currency": "USD"})])

    blank = d.parse_yaml(template_yaml("blank_v3"))
    assert blank["money"]["enforce_money_object"] is True and not d.pops(blank)
    for given in (new_pop(), new_pop(**as_objects)):
        pop = pop_of(run(blank, op("create_pop", **given)).doc, "pop_new")
        assert pop["daily_transact_amount"] == {"amount": 12, "currency": "USD"}
        assert pop["own_funds"] == as_objects["own_funds"]
        assert pop["spending_needs"] == as_objects["spending_needs"]

    blank["money"]["enforce_money_object"] = False
    for given in (new_pop(), new_pop(**as_objects)):
        pop = pop_of(run(blank, op("create_pop", **given)).doc, "pop_new")
        assert pop["daily_transact_amount"] == 12
        assert pop["own_funds"] == {"opening_amount": 50, "daily_income": 5}
        assert pop["spending_needs"][0]["avg_ticket"] == 10

    del blank["money"]
    pop = pop_of(run(blank, op("create_pop", **new_pop())).doc, "pop_new")
    assert pop["daily_transact_amount"] == 12 and pop["own_funds"]["opening_amount"] == 50
    pop = pop_of(run(blank, op("create_pop", **new_pop(**as_objects))).doc, "pop_new")
    assert pop["daily_transact_amount"] == {"amount": 12, "currency": "USD"}
    assert pop["own_funds"] == as_objects["own_funds"]


def _rail_of(doc: dict[str, Any], product_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """The funding rail `(vendor, product, profile)` the document binds to an instrument."""
    instrument = d.require_product(doc, product_id)[1]
    vendor, rail = d.resolve_role_product(doc, instrument, models.FUNDING_RAIL_ROLE)
    return vendor, rail, d.require_profile(doc, rail["pipeline_profile_id"])


def test_link_load_fact_not_read_from_document_names_the_rail_profile_and_its_debtor(default_doc, fixture_doc):
    rail_vendor, rail, profile = _rail_of(default_doc, BETA)
    authored_role = d.require_demand(profile, models.SD_LOAD_POP_TO_RAIL)["debtor_role"]
    assert authored_role == models.LOAD_PAYER_ROLE  # the default world has a banked Pop

    # An unbanked Pop: the authored role resolves to the Pop, which pays from cash.
    ctx = run(default_doc, op("create_pop", **new_pop()),
              op("create_product_link", pop_id="pop_new", product_id=BETA, load_target_amount=40))
    load = fact(ctx, "Load")
    assert f"profile '{profile['pipeline_profile_id']}'" in load["profile_and_field"]
    assert f"'{models.SD_LOAD_POP_TO_RAIL}'" in load["profile_and_field"]
    assert f"debtor_role '{authored_role}'" in load["profile_and_field"]
    assert f"debtor_role '{authored_role}'" in load["holder"] and "ctx.pop" in load["holder"]
    assert load["payment_source"] == "the Pop's cash"
    assert "claim" not in load["runtime_resolution"]
    assert load["pipeline_profile_id"] == profile["pipeline_profile_id"]
    assert load["funding_rail_product"] == {"vendor_id": rail_vendor["vendor_id"],
                                            "product_id": rail["product_id"]}
    assert load["debtor_role"] == authored_role
    assert load["operation"] == "create_product_link" and load["from_kit"] is None

    # A banked Pop: the custodian pays for it, claim first.
    ctx = run(default_doc, op("update_product_link", pop_id=POP, product_id=ALPHA, load_target_amount=150))
    load = fact(ctx, "Load")
    assert BANK in load["holder"] and POP in load["holder"]
    assert load["payment_source"] == "the Pop's claim at its custodian, then the Pop's cash"
    assert "claim first, then cash" in load["runtime_resolution"]

    # The fixture banks no Pop and its rail names ctx.pop.
    _, _, profile = _rail_of(fixture_doc, ALPHA)
    assert d.require_demand(profile, models.SD_LOAD_POP_TO_RAIL)["debtor_role"] == "ctx.pop"
    ctx = run(fixture_doc, op("update_product_link", pop_id="pop_qr", product_id=ALPHA, load_target_amount=60))
    load = fact(ctx, "Load")
    assert f"profile '{profile['pipeline_profile_id']}'" in load["profile_and_field"]
    assert "debtor_role 'ctx.pop'" in load["holder"] and load["payment_source"] == "the Pop's cash"


def test_link_load_fact_not_read_from_document_says_what_is_missing(default_doc):
    change = op("update_product_link", pop_id=POP, product_id=BETA, load_target_amount=90, opening_balance=0)
    _, _, profile = _rail_of(default_doc, BETA)

    # No balance container: no Load is accepted, no demand accrues, nothing pays.
    doc = copy.deepcopy(default_doc)
    del d.require_product(doc, BETA)[1]["balance_container_ref"]
    ctx = run(doc, change)
    load = fact(ctx, "Load")
    assert load["codes"] == ["NO_BALANCE_CONTAINER"]
    assert "balance_container_ref" in load["profile_and_field"]
    assert load["profile_and_field"].startswith("none:") and load["payment_source"].startswith("none:")
    assert "NO_BALANCE_CONTAINER" in load["runtime_resolution"]
    assert load["pipeline_profile_id"] is None and load["debtor_role"] is None
    balance = fact(ctx, "Instrument opening balance")
    assert balance["payment_source"].startswith("none:")
    assert "E_OPENING_BALANCE_WITHOUT_CONTAINER" in balance["runtime_resolution"]

    # No funding rail bound.
    doc = copy.deepcopy(default_doc)
    del d.entity_roles(d.require_product(doc, BETA)[1])[models.FUNDING_RAIL_ROLE]
    load = fact(run(doc, change), "Load")
    assert load["codes"] == ["E_FUNDING_RAIL_UNBOUND"]
    assert models.FUNDING_RAIL_ROLE in load["profile_and_field"]
    assert load["payment_source"].startswith("none:")

    # The rail's profile has no load demand.
    doc = copy.deepcopy(default_doc)
    sequence, demand = d.find_demand(_rail_of(doc, BETA)[2], models.SD_LOAD_POP_TO_RAIL)
    sequence["settlement_demands"].remove(demand)
    load = fact(run(doc, change), "Load")
    assert load["codes"] == ["E_POP_SETTLEMENT_INVALID"]
    assert f"profile '{profile['pipeline_profile_id']}'" in load["profile_and_field"]
    assert load["pipeline_profile_id"] == profile["pipeline_profile_id"] and load["debtor_role"] is None

    # The demand names the role of a world with no banked Pop, and a Pop is banked.
    doc = copy.deepcopy(default_doc)
    d.require_demand(_rail_of(doc, BETA)[2], models.SD_LOAD_POP_TO_RAIL)["debtor_role"] = "ctx.pop"
    load = fact(run(doc, change), "Load")
    assert load["codes"] == ["E_POP_SETTLEMENT_INVALID"]
    assert "debtor_role 'ctx.pop'" in load["holder"]
    assert models.LOAD_PAYER_ROLE in load["payment_source"]


def test_link_load_fact_not_read_from_document_reads_the_document_the_batch_leaves(default_doc):
    """A later operation of the batch may change what a Load of the link
    meets; the fact names the final document."""
    assert registry.get_spec("set_role_binding") is not None, "set_role_binding is not registered"
    doc = copy.deepcopy(default_doc)
    binding = d.entity_roles(d.require_product(doc, BETA)[1]).pop(models.FUNDING_RAIL_ROLE)
    ctx = run(doc,
              op("update_product_link", pop_id=POP, product_id=BETA, load_target_amount=90),
              op("set_role_binding", product_id=BETA, role=models.FUNDING_RAIL_ROLE, selector=binding))
    load = fact(ctx, "Load")
    assert "codes" not in load and load["debtor_role"] == models.LOAD_PAYER_ROLE
    assert load["operation"] == "update_product_link"


def _loads(ctx: registry.OpContext) -> list[dict[str, Any]]:
    return [f for f in ctx.money_facts if f["amount"] == "Load"]


def test_load_fact_lost_on_rename_of_the_pop_later_in_the_batch(default_doc):
    """A later rename of the Pop does not take the Load fact away: the fact
    follows the link the operation wrote and names the Pop by its new id."""
    alone = run(default_doc, op("update_product_link", pop_id=POP, product_id=ALPHA, load_target_amount=250))
    ctx = run(default_doc,
              op("update_product_link", pop_id=POP, product_id=ALPHA, load_target_amount=250),
              op("rename_pop", pop_id=POP, new_pop_id="pop_x"))
    assert d.find_pop(ctx.doc, POP) is None
    [load] = _loads(ctx)
    assert load["operation"] == "update_product_link" and load["from_kit"] is None
    assert load["pop_id"] == "pop_x" and "Pop 'pop_x'" in load["holder"] and POP not in load["holder"]
    assert load["product_id"] == ALPHA and load["load_target_amount_per_unit"] == 250.0
    assert "removed_later_in_batch" not in load
    # Apart from the Pop's id it is the fact of the operation alone.
    [before] = _loads(alone)
    renamed = dict(before, pop_id="pop_x", holder=before["holder"].replace(POP, "pop_x"))
    assert load == renamed
    assert_valid(ctx.doc)


def test_load_fact_lost_on_rename_of_the_instrument_later_in_the_batch(default_doc):
    vendor_id = d.require_product(default_doc, ALPHA)[0]["vendor_id"]
    ctx = run(default_doc,
              op("update_product_link", pop_id=POP, product_id=ALPHA, load_target_amount=250),
              op("rename_product", vendor_id=vendor_id, product_id=ALPHA, new_product_id="prod_x"))
    [load] = _loads(ctx)
    assert load["operation"] == "update_product_link"
    assert load["product_id"] == "prod_x" and load["vendor_id"] == vendor_id and load["pop_id"] == POP
    assert load["load_target_amount_per_unit"] == 250.0
    # Read from the document the batch leaves: the rail of the renamed instrument.
    rail_vendor, rail, profile = _rail_of(ctx.doc, "prod_x")
    assert load["funding_rail_product"] == {"vendor_id": rail_vendor["vendor_id"],
                                            "product_id": rail["product_id"]}
    assert load["pipeline_profile_id"] == profile["pipeline_profile_id"] and "codes" not in load
    assert_valid(ctx.doc)

    # Both renamed, and the vendor of the instrument too.
    ctx = run(default_doc,
              op("update_product_link", pop_id=POP, product_id=ALPHA, load_target_amount=250),
              op("rename_vendor", vendor_id=vendor_id, new_vendor_id="vendor_x"),
              op("rename_product", product_id=ALPHA, new_product_id="prod_x"),
              op("rename_pop", pop_id=POP, new_pop_id="pop_x"))
    [load] = _loads(ctx)
    assert (load["pop_id"], load["vendor_id"], load["product_id"]) == ("pop_x", "vendor_x", "prod_x")
    assert_valid(ctx.doc)


def test_load_fact_lost_on_rename_after_create_pop_with_a_link(default_doc):
    ctx = run(default_doc,
              op("create_pop", **new_pop(product_links=[{"product_id": ALPHA, "load_target_amount": 5}])),
              op("rename_pop", pop_id="pop_new", new_pop_id="pop_x"))
    [load] = _loads(ctx)
    assert load["operation"] == "create_pop" and load["pop_id"] == "pop_x"
    assert load["holder"].endswith("Pop 'pop_x'") and load["load_target_amount_per_unit"] == 5.0
    assert load["payment_source"] == "the Pop's cash"

    # create_product_link, then both renames; the link of another Pop to the
    # same instrument keeps its own fact.
    ctx = run(default_doc,
              op("create_pop", **new_pop()),
              op("create_product_link", pop_id="pop_new", product_id=ALPHA, load_target_amount=7),
              op("update_product_link", pop_id=POP, product_id=ALPHA, load_target_amount=250),
              op("rename_pop", pop_id="pop_new", new_pop_id="pop_x"),
              op("rename_pop", pop_id=POP, new_pop_id="pop_new"))
    assert [(f["operation"], f["pop_id"], f["load_target_amount_per_unit"]) for f in _loads(ctx)] == [
        ("create_product_link", "pop_x", 7.0), ("update_product_link", "pop_new", 250.0)]


def test_load_fact_lost_when_the_link_or_the_pop_is_removed_later_in_the_batch(default_doc):
    """The fact is never dropped. When a later operation takes the link out,
    it names what the operation wrote, with the ids of that moment, and says
    that the link is gone."""
    [alone] = _loads(run(default_doc, op("update_product_link", pop_id=POP, product_id=ALPHA,
                                         load_target_amount=250)))
    ctx = run(default_doc,
              op("update_product_link", pop_id=POP, product_id=ALPHA, load_target_amount=250),
              op("delete_product_link", pop_id=POP, product_id=ALPHA))
    assert ALPHA not in [link["product_id"] for link in pop_of(ctx.doc)["product_links"]]
    [load] = _loads(ctx)
    said = load.pop("removed_later_in_batch")
    assert load == alone
    assert "removed the link of Pop 'pop_main'" in said and ALPHA in said

    # The link is written again by a later operation: each names what it wrote.
    ctx = run(default_doc,
              op("update_product_link", pop_id=POP, product_id=ALPHA, load_target_amount=250),
              op("delete_product_link", pop_id=POP, product_id=ALPHA),
              op("create_product_link", pop_id=POP, product_id=ALPHA, load_target_amount=100))
    assert [(f["operation"], f["load_target_amount_per_unit"], "removed_later_in_batch" in f)
            for f in _loads(ctx)] == [("update_product_link", 250.0, True), ("create_product_link", 100.0, False)]

    # The Pop itself is removed: the fact of its link says so.
    ctx = run(default_doc,
              op("create_pop", **new_pop(product_links=[{"product_id": ALPHA, "load_target_amount": 5}])),
              op("delete_pop", pop_id="pop_new", on_reference="cascade"))
    assert d.find_pop(ctx.doc, "pop_new") is None
    [load] = _loads(ctx)
    assert load["operation"] == "create_pop" and load["pop_id"] == "pop_new"
    assert load["load_target_amount_per_unit"] == 5.0
    assert "removed Pop 'pop_new'" in load["removed_later_in_batch"]


def test_pop_bank_claim_is_named_once_when_the_batch_sets_the_row(default_doc):
    """bind_pop_custodian and set_deposit_opening of one batch name one row:
    the operation that writes the row names it, with the amount it wrote."""
    assert registry.get_spec("set_deposit_opening") is not None, "set_deposit_opening is not registered"
    ctx = run(
        default_doc,
        op("bind_pop_custodian", pop_id=POP, custodian_product={"product_id": BANK}, cash_share=0.75),
        op("set_deposit_opening", vendor_id=BANK_VENDOR, product_id=BANK, holder_id=POP,
           claim_ref="own_funds", opening_amount=500000.0),
    )
    claims = [f for f in ctx.money_facts if f["amount"] == "Pop bank claim"]
    assert [f["operation"] for f in claims] == ["set_deposit_opening"]
    assert [f["operation"] for f in ctx.money_facts if f["amount"] == "Pop cash"] == ["bind_pop_custodian"]

    # The row of another Pop set in the same batch does not take this Pop's fact away.
    put_claim_row(default_doc, "pop_new", 0.0)
    ctx = run(
        default_doc,
        op("create_pop", **new_pop(own_funds={
            "opening_amount": 50, "daily_income": 5,
            "custodian_product": {"product_id": BANK}, "cash_share": 0.5})),
        op("set_deposit_opening", vendor_id=BANK_VENDOR, product_id=BANK, holder_id="pop_new",
           claim_ref="own_funds", opening_amount=25000.0),
        op("set_own_funds", pop_id=POP, daily_income=31),
    )
    claims = [(f["operation"], f["holder"]) for f in ctx.money_facts if f["amount"] == "Pop bank claim"]
    assert len(claims) == 2
    assert sorted(operation for operation, _ in claims) == ["set_deposit_opening", "set_own_funds"]
    assert next(holder for operation, holder in claims if operation == "set_own_funds").count(POP)

    # Alone, the binding still names the claim.
    ctx = run(default_doc, op("set_own_funds", pop_id=POP, daily_income=31))
    assert [f["amount"] for f in ctx.money_facts] == ["Pop cash", "Pop bank claim"]


def test_pop_bank_claim_is_named_once_by_kit_bank_pop(default_doc):
    assert registry.get_spec("kit_bank_pop") is not None, "kit_bank_pop is not registered"
    ctx = run(default_doc, op("create_pop", **new_pop()),
              op("kit_bank_pop", pop_id="pop_new", custodian_product={"product_id": BANK},
                 cash_share=0.25, top_up_backing_cash=True))
    assert "set_deposit_opening" in [e["op"] for e in ctx.expanded]
    claims = [f for f in ctx.money_facts if f["amount"] == "Pop bank claim"]
    assert len(claims) == 1 and claims[0]["operation"] == "set_deposit_opening"
    assert claims[0]["from_kit"] == "kit_bank_pop"


@pytest.mark.parametrize("empty", ["", "   ", "\t"])
def test_empty_string_ids_accepted_are_refused_in_the_pop_family(empty, default_doc):
    def invalid(operation: dict[str, Any], argument: str) -> None:
        error = refused(default_doc, operation)
        assert error.reason == "invalid_argument", (argument, error.reason, error.message)
        assert "must not be empty" in error.message and argument in error.message

    invalid(op("create_pop", **new_pop(pop_id=empty)), "pop_id")
    invalid(op("clone_pop", pop_id=POP, new_pop_id=empty), "new_pop_id")
    invalid(op("create_spending_need", pop_id=POP, geography="domestic", category=empty,
               presence="e_com", share=0, avg_ticket=5), "category")
    invalid(op("create_pop", **new_pop(spending_needs=[
        {"geography": "domestic", "category": empty, "presence": "e_com", "share": 1.0, "avg_ticket": 5}])),
        "category")
    invalid(op("update_spending_need", pop_id=POP, **GROCERY, new_category=empty), "new_category")
    invalid(op("create_pop", **new_pop(product_links=[{"product_id": empty}])), "product_id")
    invalid(op("create_pop", **new_pop(channel_links=[{"product_id": empty, "spend_share": 0.1}])), "product_id")
    invalid(op("create_pop", **new_pop()) | {"args": {**new_pop(), "product_links": [
        {"vendor_id": empty, "product_id": ALPHA}]}}, "vendor_id")
    invalid(op("set_own_funds", pop_id=POP, custodian_product={"product_id": empty}, cash_share=0.5),
            "product_id")


def test_empty_string_ids_accepted_even_when_such_a_product_is_in_the_draft(default_doc):
    """A hand-written draft may hold a product whose id is the empty string;
    a new link still does not name it."""
    d.require_product(default_doc, BETA)[1]["product_id"] = ""
    error = refused(default_doc, op("create_pop", **new_pop(product_links=[{"product_id": ""}])))
    assert error.reason == "invalid_argument"
    error = refused(default_doc, op("create_pop", **new_pop()),
                    op("create_product_link", pop_id="pop_new", product_id=""))
    assert error.reason == "invalid_argument" and error.details["argument"] == "product_id"


def _nested_object_schemas(schema: dict[str, Any], path: str):
    """Every object schema with declared properties under `schema`."""
    if not isinstance(schema, dict):
        return
    if schema.get("type") == "object" and "properties" in schema:
        yield path, schema
    for key, sub in (schema.get("properties") or {}).items():
        yield from _nested_object_schemas(sub, f"{path}.{key}")
    if isinstance(schema.get("items"), dict):
        yield from _nested_object_schemas(schema["items"], f"{path}[]")
    for index, sub in enumerate(schema.get("anyOf") or []):
        yield from _nested_object_schemas(sub, f"{path}|{index}")


def test_nested_unknown_keys_written_every_pop_object_schema_has_a_fixed_shape():
    money_object = registry.MONEY["anyOf"][1]  # the shared money object is the registry's
    checked = 0
    for name in POP_OPERATIONS:
        for param, schema in registry.get_spec(name).params.items():
            for path, nested in _nested_object_schemas(schema, f"{name}.{param}"):
                if {k: nested[k] for k in money_object if k in nested} == money_object:
                    continue
                assert nested.get("additionalProperties") is False, path
                checked += 1
    assert checked >= 7


def test_nested_unknown_keys_written_are_refused_in_the_pop_family(default_doc):
    def unknown(operation: dict[str, Any], key: str) -> None:
        error = refused(default_doc, operation)
        assert error.reason == "unknown_argument", (key, error.reason, error.message)
        assert error.details["unknown"] == [key]

    unknown(op("bind_pop_custodian", pop_id=POP, cash_share=0.5,
               custodian_product={"product_id": BANK, "branch": "x"}), "branch")
    unknown(op("set_own_funds", pop_id=POP, cash_share=0.5,
               custodian_product={"product_id": BANK, "agent_id": BANK_VENDOR}), "agent_id")
    unknown(op("create_pop", **new_pop(own_funds={
        "opening_amount": 1, "daily_income": 1, "cash_share": 0.5,
        "custodian_product": {"product_id": BANK, "branch": "x"}})), "branch")
    unknown(op("create_pop", **new_pop(own_funds={"opening_amount": 1, "daily_income": 1, "clear": []})), "clear")
    unknown(op("create_pop", **new_pop(spending_needs=[
        dict(GROCERY, share=1.0, avg_ticket=10, mcc="5411")])), "mcc")
    unknown(op("create_pop", **new_pop(product_links=[{"product_id": ALPHA, "load_amount": 5}])), "load_amount")
    unknown(op("create_pop", **new_pop(channel_links=[
        {"product_id": CHANNEL, "spend_share": 0.1, "share": 0.2}])), "share")


def test_optional_fields_not_clearable_set_own_funds_clears_the_claim_ref(default_doc, fixture_doc):
    spec = registry.get_spec("set_own_funds")
    assert spec.params["clear"]["items"]["enum"] == ["claim_ref"]

    # An unbanked Pop: the reference is simply taken out.
    pop_of(fixture_doc)["own_funds"]["claim_ref"] = "savings"
    ctx = run(fixture_doc, op("set_own_funds", pop_id=POP, clear=["claim_ref"]))
    assert "claim_ref" not in pop_of(ctx.doc)["own_funds"]
    assert_valid(ctx.doc)
    # Clearing a field that is not authored changes nothing and is not an error here.
    run(ctx.doc, op("set_own_funds", pop_id=POP, clear=["claim_ref"], daily_income=1))

    error = refused(fixture_doc, op("set_own_funds", pop_id=POP, clear=["claim_ref"], claim_ref="other"))
    assert error.reason == "invalid_argument" and error.details["fields"] == ["claim_ref"]
    assert refused(fixture_doc, op("set_own_funds", pop_id=POP, clear=[])).reason == "nothing_to_change"
    assert refused(fixture_doc, op("set_own_funds", pop_id=POP, clear=["cash_share"])).reason == "invalid_argument"

    # A banked Pop: back at the default reference its claim is another row.
    pop_of(default_doc)["own_funds"]["claim_ref"] = "savings"
    claim_row(default_doc, POP)["claim_ref"] = "savings"
    assert_valid(default_doc)
    error = refused(default_doc, op("set_own_funds", pop_id=POP, clear=["claim_ref"]))
    assert error.reason == "missing_companion"
    assert error.details["expected"]["claim_ref"] == "own_funds"
    for name in ("set_deposit_opening", "clear_deposit_opening"):
        assert registry.get_spec(name) is not None, f"{name} is not registered"
    amount = error.details["expected"]["opening_amount"]
    ctx = run(
        default_doc,
        op("set_own_funds", pop_id=POP, clear=["claim_ref"]),
        op("clear_deposit_opening", vendor_id=BANK_VENDOR, product_id=BANK, holder_id=POP, claim_ref="savings"),
        op("set_deposit_opening", vendor_id=BANK_VENDOR, product_id=BANK, holder_id=POP,
           claim_ref="own_funds", opening_amount=amount),
    )
    assert "claim_ref" not in pop_of(ctx.doc)["own_funds"]
    assert claim_row(ctx.doc, POP)["opening_amount"] == amount and claim_row(ctx.doc, POP, "savings") is None
    assert_valid(ctx.doc)


@pytest.mark.parametrize("key, value, operation", [
    ("own_funds", 5, op("set_own_funds", pop_id=POP, opening_amount=1, daily_income=1)),
    ("own_funds", [1], op("bind_pop_custodian", pop_id=POP, custodian_product={"product_id": BANK}, cash_share=1)),
    ("spending_needs", {"a": 1}, op("create_spending_need", pop_id=POP, geography="domestic",
                                    category="other", presence="e_com", share=0, avg_ticket=5)),
    ("product_links", "none", op("create_product_link", pop_id=POP, product_id=ALPHA)),
    ("channel_links", 0, op("create_channel_link", pop_id=POP, product_id=CHANNEL, spend_share=0.1)),
])
def test_non_mapping_section_crash_a_pop_field_of_another_type_is_refused(key, value, operation, default_doc):
    pop_of(default_doc)[key] = value
    error = refused(default_doc, operation)
    assert error.reason == "not_allowed"
    word = "mapping" if key == "own_funds" else "list"
    assert f"world.pops[{POP}].{key} is not a {word} in the draft" in error.message
    assert error.details["path"] == f"world.pops[{POP}].{key}"


# ------------------------------------------------- renames later in the batch
#
# A deferred check and a money fact know a Pop by the id it had when their
# operation ran. A rename later in the same batch changes that id; the check
# and the fact follow the Pop to its final id (`OpContext.ids`).

RENAME_POP = op("rename_pop", pop_id=POP, new_pop_id="pop_x")
REFUSED_ALONE = [
    op("create_spending_need", pop_id=POP, geography="domestic", category="zz", presence="e_com",
       share=0.5, avg_ticket=5),
    op("update_channel_link", pop_id=POP, product_id=CHANNEL, spend_share=5),
    op("set_own_funds", pop_id=POP, cash_share=0.9),
]
BANK_HALF = [
    op("bind_pop_custodian", pop_id=POP, custodian_product={"product_id": BANK}, cash_share=0.5),
    op("set_deposit_opening", vendor_id=BANK_VENDOR, product_id=BANK, holder_id=POP,
       claim_ref="own_funds", opening_amount=1000000),
]


def facts_of(ctx: registry.OpContext, amount: str) -> list[dict[str, Any]]:
    return [fact for fact in ctx.money_facts if fact["amount"] == amount]


@pytest.mark.parametrize("operation", REFUSED_ALONE, ids=[o["op"] for o in REFUSED_ALONE])
def test_rename_in_batch_a_deferred_check_follows_the_pop_to_its_new_id(default_doc, operation):
    alone = refused(default_doc, operation)
    assert f"'{POP}'" in alone.message
    renamed = refused(default_doc, operation, RENAME_POP)
    assert (renamed.reason, renamed.operation, renamed.index) == (alone.reason, operation["op"], 0)
    assert renamed.details.get("codes") == alone.details.get("codes")
    # The refusal names the Pop by the id it has in the document the batch leaves.
    assert "'pop_x'" in renamed.message and POP not in renamed.message
    # A chain of two renames is followed to its end.
    chained = refused(default_doc, operation, RENAME_POP, op("rename_pop", pop_id="pop_x", new_pop_id="pop_y"))
    assert chained.reason == alone.reason and "'pop_y'" in chained.message


@pytest.mark.parametrize("operation", REFUSED_ALONE, ids=[o["op"] for o in REFUSED_ALONE])
def test_rename_in_batch_a_pop_deleted_later_is_not_checked(default_doc, operation):
    ctx = run(default_doc, operation, op("delete_pop", pop_id=POP, on_reference="cascade"))
    assert d.find_pop(ctx.doc, POP) is None
    # Renamed and then deleted: still nothing to check.
    ctx = run(default_doc, operation, RENAME_POP, op("delete_pop", pop_id="pop_x", on_reference="cascade"))
    assert d.pops(ctx.doc) == []


def test_rename_in_batch_an_earlier_rename_is_not_followed(default_doc):
    """`pop_main` is renamed away and a new Pop takes the id. A check deferred
    by an operation on the new Pop is about the new Pop: the rename happened
    before it and is not followed."""
    need = op("create_spending_need", pop_id=POP, geography="domestic", category="zz", presence="e_com",
              share=0.5, avg_ticket=5)
    clone = op("clone_pop", pop_id="pop_x", new_pop_id=POP)
    amount = refused(default_doc, RENAME_POP, clone).details["expected"]["opening_amount"]
    row = op("set_deposit_opening", vendor_id=BANK_VENDOR, product_id=BANK, holder_id=POP,
             claim_ref="own_funds", opening_amount=amount)
    assert d.find_pop(run(default_doc, RENAME_POP, clone, row).doc, "pop_x") is not None
    error = refused(default_doc, RENAME_POP, clone, row, need)
    assert (error.operation, error.index) == ("create_spending_need", 3)
    assert error.details["pop_id"] == POP
    # A copy is not a rename: the check of the source does not move to the clone.
    error = refused(default_doc, need, op("clone_pop", pop_id=POP, new_pop_id="pop_copy"))
    assert (error.operation, error.details["pop_id"]) == ("create_spending_need", POP)


def test_rename_in_batch_money_facts_name_the_pop_by_its_final_id(default_doc):
    before = run(default_doc, *BANK_HALF)
    assert [f["holder"] for f in facts_of(before, "Pop cash")] == [f"Pop '{POP}'"]
    ctx = run(default_doc, *BANK_HALF, RENAME_POP)
    assert d.find_pop(ctx.doc, "pop_x") is not None
    assert POP not in json.dumps(ctx.money_facts)
    (cash,) = facts_of(ctx, "Pop cash")
    assert cash["holder"] == "Pop 'pop_x'" and cash["pop_id"] == "pop_x"
    assert cash["operation"] == "bind_pop_custodian"
    # The claim is named once, by the operation that wrote its row, under the new id.
    (claim,) = facts_of(ctx, "Pop bank claim")
    assert claim["operation"] == "set_deposit_opening" and claim["holder_id"] == "pop_x"
    assert "Pop 'pop_x'" in claim["holder"]
    # Same facts as without the rename, but for the id.
    assert json.loads(json.dumps(ctx.money_facts).replace("pop_x", POP)) == before.money_facts


def test_rename_in_batch_a_created_pop_is_named_by_its_final_id(default_doc):
    create = op(
        "create_pop", pop_id="pop_new", pop_label="New", pop_count=100, daily_onboard=0, daily_active=0,
        daily_transact_amount=1, refund_to_purchase_ratio=0,
        own_funds={"opening_amount": 10, "daily_income": 1},
        spending_needs=[{**GROCERY, "share": 1, "avg_ticket": 1}],
        product_links=[{"product_id": ALPHA, "load_target_amount": 5, "opening_balance": 1}])
    ctx = run(default_doc, create, op("rename_pop", pop_id="pop_new", new_pop_id="pop_n1"),
              op("rename_pop", pop_id="pop_n1", new_pop_id="pop_n2"))
    assert {f["amount"] for f in ctx.money_facts} == {"Pop cash", "Instrument opening balance", "Load"}
    assert "pop_new" not in json.dumps(ctx.money_facts) and "pop_n1" not in json.dumps(ctx.money_facts)
    for fact in ctx.money_facts:
        assert fact["pop_id"] == "pop_n2" and "'pop_n2'" in fact["holder"], fact


def test_rename_in_batch_money_facts_name_a_renamed_instrument_and_vendor(default_doc):
    link = op("update_product_link", pop_id=POP, product_id=ALPHA, opening_balance=1, load_target_amount=3)
    ctx = run(default_doc, link, op("rename_product", product_id=ALPHA, new_product_id="prod_x"))
    assert ALPHA not in json.dumps(ctx.money_facts)
    (opening,) = facts_of(ctx, "Instrument opening balance")
    assert opening["product_id"] == "prod_x" and "(vendor_alpha, prod_x)" in opening["holder"]
    (load,) = facts_of(ctx, "Load")
    assert load["product_id"] == "prod_x"

    ctx = run(default_doc, link, op("rename_vendor", vendor_id="vendor_alpha", new_vendor_id="v_x"),
              op("rename_product", product_id=ALPHA, new_product_id="prod_x"))
    (opening,) = facts_of(ctx, "Instrument opening balance")
    assert (opening["vendor_id"], opening["product_id"]) == ("v_x", "prod_x")
    assert "(v_x, prod_x)" in opening["holder"]
    assert "vendor_alpha" not in json.dumps(ctx.money_facts)


def test_rename_in_batch_the_pop_bank_claim_names_a_renamed_custodian(default_doc):
    bind_only = op("set_own_funds", pop_id=POP, opening_amount=100)
    amount = refused(default_doc, bind_only).details["expected"]["opening_amount"]
    row = op("set_deposit_opening", vendor_id=BANK_VENDOR, product_id=BANK, holder_id=POP,
             claim_ref="own_funds", opening_amount=amount)
    rename_bank = [op("rename_product", product_id=BANK, new_product_id="bank_x"),
                   op("rename_vendor", vendor_id=BANK_VENDOR, new_vendor_id="bank_v")]
    # Named by this family when no operation of the batch writes the row ...
    ctx = run(default_doc, op("update_pop", pop_id=POP, pop_label="Same claim"),
              op("set_own_funds", pop_id=POP, daily_income=2), *rename_bank)
    assert BANK not in json.dumps(ctx.money_facts) and BANK_VENDOR not in json.dumps(ctx.money_facts)
    # ... and dropped for the one `set_deposit_opening` names, whatever the ids became.
    ctx = run(default_doc, bind_only, row, *rename_bank, RENAME_POP)
    (claim,) = facts_of(ctx, "Pop bank claim")
    assert claim["operation"] == "set_deposit_opening"
    assert (claim["vendor_id"], claim["product_id"], claim["holder_id"]) == ("bank_v", "bank_x", "pop_x")
    for old_id in (BANK, BANK_VENDOR, POP):
        assert old_id not in json.dumps(ctx.money_facts)
