"""World Builder editor: the document and scenario operation family (spec 97
§Document and scenario) and the document helpers every family shares.

Handoff 98 review findings covered here, by finding id:

- `non-mapping-section-crash`: an operation that would write into a place of
  the draft that holds another type is refused and names the place; it does
  not raise `TypeError`, and it does not overwrite what the draft holds;
- `optional-fields-not-clearable`: `set_money` takes `remove`, `set_scenario`
  takes a `clear` list;
- `empty-string-ids-accepted`: the shared `document.require_id`.

The ids used here are the ids of the shipped documents the tests load.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
from engine.world_builder.editor.errors import EditorError, OperationError
from engine.world_builder.editor.session import SessionStore
from engine.world_builder.validation import validate_yaml_string

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
V0_PATH = ROOT / "configs" / "prototype_v0.yaml"

DOCUMENT_OPERATIONS = (
    "set_scenario", "set_simulation", "set_control_defaults", "set_money",
    "set_currency_catalog", "set_fx", "set_mal",
)


@pytest.fixture()
def default_doc() -> dict[str, Any]:
    return d.parse_yaml(DEFAULT_PATH.read_text(encoding="utf-8"))


@pytest.fixture()
def v0_doc() -> dict[str, Any]:
    return d.parse_yaml(V0_PATH.read_text(encoding="utf-8"))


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


def assert_valid(doc: dict[str, Any]) -> None:
    result = validate_yaml_string(d.dump_yaml(doc))
    assert result.valid, [(e.code, e.message) for e in result.errors]


def error_codes(doc: dict[str, Any]) -> list[str]:
    return [e.code for e in validate_yaml_string(d.dump_yaml(doc)).errors]


def test_document_family_registers_exactly_its_operations():
    names = [s.name for s in registry.all_specs() if s.group == "document"]
    assert sorted(names) == sorted(DOCUMENT_OPERATIONS)


# ------------------------------------------------- non-mapping-section-crash

# (path of the place, value the draft holds there, the operation that writes into it)
_WRONG_SECTIONS = [
    ("control_defaults", "closed", op("set_control_defaults", accepting_onboard=True, accepting_transact=True)),
    ("scenario", "x", op("set_scenario", seed=7)),
    ("scenario", ["x"], op("set_scenario", clear=["start_date"])),
    ("simulation", 5, op("set_simulation", amount_scale_dp=2)),
    ("simulation", [1], op("set_simulation", intake_window_ms=10)),
    ("money", 5, op("set_money", default_currency="USD")),
    ("money", ["USD"], op("set_money", enforce_money_object=True)),
    ("currency_catalog", "file.yaml", op("set_currency_catalog", path="x.yaml")),
    ("currency_catalog.local_file", "x.yaml", op("set_currency_catalog", format="json")),
    ("fx", True, op("set_fx", source_policy="local_only")),
    ("fx.sources", ["a"], op("set_fx", local_file={"path": "fx.yaml"})),
    ("world", "none", op("set_mal", mal_label="Everyone else")),
    ("world.mal", "MAL", op("set_mal", mal_label="Everyone else")),
]


def _put(doc: dict[str, Any], path: str, value: Any) -> None:
    *parents, key = path.split(".")
    target = doc
    for name in parents:
        target = target.setdefault(name, {})
    target[key] = value


@pytest.mark.parametrize("path, value, operation", _WRONG_SECTIONS,
                         ids=[f"{p}={v!r}" for p, v, _ in _WRONG_SECTIONS])
def test_non_mapping_section_crash_is_a_named_refusal(path, value, operation, default_doc):
    _put(default_doc, path, value)
    error = refused(default_doc, operation)
    assert error.reason == "not_allowed"
    assert error.message.startswith(f"{path} is not a mapping in the draft; ")
    assert error.details == {"path": path, "expected": "mapping", "found": type(value).__name__}
    assert error.operation == operation["op"]


def test_non_mapping_section_crash_fails_the_session_preview_and_keeps_the_draft():
    """Through the session the refusal is the 422 of a failed preview, not an
    unhandled TypeError (HTTP 500), and the draft stays open and unchanged."""
    text = DEFAULT_PATH.read_text(encoding="utf-8")
    document = d.parse_yaml(text)
    document["control_defaults"] = "closed"
    session = SessionStore().open(yaml_text=d.dump_yaml(document))
    before, revision = session.yaml_text, session.revision
    assert not session.valid

    with pytest.raises(EditorError) as caught:
        session.preview([op("set_control_defaults", accepting_onboard=True, accepting_transact=True)])
    assert caught.value.status == 422 and caught.value.reason == "operation_refused"
    refusal = caught.value.extra["refusal"]
    assert refusal["reason"] == "not_allowed"
    assert refusal["operation"] == "set_control_defaults"
    assert refusal["details"]["path"] == "control_defaults"
    assert session.yaml_text == before and session.revision == revision and session.previews == {}


def test_non_mapping_section_crash_an_absent_or_null_section_is_still_created(default_doc):
    del default_doc["control_defaults"]
    default_doc["scenario"] = None
    ctx = run(default_doc,
              op("set_control_defaults", accepting_onboard=True, accepting_transact=False),
              op("set_scenario", seed=11, market_id="m"))
    assert ctx.doc["control_defaults"] == {"accepting_onboard": True, "accepting_transact": False}
    assert ctx.doc["scenario"] == {"id": "prototype_vendor_pop_v1", "seed": 11, "market_id": "m"}


def test_non_mapping_section_crash_remove_takes_a_malformed_optional_section_out(v0_doc):
    """The optional sections have a repair that needs no YAML editing."""
    for key, operation in (("money", "set_money"), ("fx", "set_fx"),
                           ("currency_catalog", "set_currency_catalog")):
        v0_doc[key] = ["not", "a", "mapping"]
        ctx = run(v0_doc, op(operation, remove=True))
        assert key not in ctx.doc
        del v0_doc[key]


def test_non_mapping_section_crash_writers_refuse_and_readers_stay_tolerant(default_doc):
    """The shared helpers: a reader of a malformed place gets an empty value,
    a writer is refused and nothing is overwritten."""
    doc = copy.deepcopy(default_doc)
    doc["world"] = ["not", "a", "mapping"]
    assert d.world(doc) == {} and d.vendors(doc) == [] and d.pops(doc) == []
    for writer in (d.world, d.vendors, d.pops):
        with pytest.raises(OperationError) as caught:
            writer(doc, create=True)
        assert caught.value.reason == "not_allowed" and caught.value.details["path"] == "world"
    assert doc["world"] == ["not", "a", "mapping"]

    for key, writer in (("vendor_agents", d.vendors), ("pops", d.pops)):
        doc = copy.deepcopy(default_doc)
        doc["world"][key] = {"x": 1}
        assert writer(doc) == []
        with pytest.raises(OperationError) as caught:
            writer(doc, create=True)
        assert caught.value.message.startswith(f"world.{key} is not a list in the draft; ")
        assert doc["world"][key] == {"x": 1}

    doc = copy.deepcopy(default_doc)
    vendor, product = next(d.iter_products(doc))
    product["pipeline_role_bindings"] = "none"
    assert d.bindings(product) == {} and d.entity_roles(product) == {} and d.container_openings(product) == []
    for writer in (d.bindings, d.entity_roles, d.container_openings):
        with pytest.raises(OperationError) as caught:
            writer(product, create=True)
        assert caught.value.reason == "not_allowed"
        assert f"product '{product['product_id']}' pipeline_role_bindings" in caught.value.message
    product["pipeline_role_bindings"] = {"entity_roles": [], "value_container_balances": {}}
    with pytest.raises(OperationError) as caught:
        d.entity_roles(product, create=True)
    assert "pipeline_role_bindings.entity_roles is not a mapping" in caught.value.message
    with pytest.raises(OperationError) as caught:
        d.container_openings(product, create=True)
    assert "pipeline_role_bindings.value_container_balances is not a list" in caught.value.message
    vendor["products"] = "none"
    assert d.products_of(vendor) == []
    with pytest.raises(OperationError) as caught:
        d.products_of(vendor, create=True)
    assert caught.value.details["path"] == f"world.vendor_agents[{vendor['vendor_id']}].products"

    doc = copy.deepcopy(default_doc)
    profile = d.profiles(doc)[0]
    profile["posting_rules"] = {"x": 1}
    assert d.profile_list(profile, "posting_rules") == []
    with pytest.raises(OperationError) as caught:
        d.profile_list(profile, "posting_rules", create=True)
    assert caught.value.details["path"] == (
        f"pipeline.pipeline_profiles[{profile['pipeline_profile_id']}].posting_rules")
    doc["pipeline"]["pipeline_profiles"] = {"x": 1}
    assert d.profiles(doc) == []
    with pytest.raises(OperationError) as caught:
        d.require_pipeline(doc)
    assert caught.value.details["path"] == "pipeline.pipeline_profiles"
    doc["pipeline"] = "v3"
    with pytest.raises(OperationError) as caught:
        d.require_pipeline(doc)
    assert caught.value.reason == "not_allowed" and caught.value.details["path"] == "pipeline"
    del doc["pipeline"]
    with pytest.raises(OperationError) as caught:
        d.require_pipeline(doc)
    assert caught.value.reason == "missing_companion"

    # A section reader gives None for an absent or malformed section.
    assert d.section({"calendars": "x"}, "calendars", kind=list) is None
    assert d.section({}, "calendars", kind=list) is None
    with pytest.raises(OperationError) as caught:
        d.section({"calendars": "x"}, "calendars", kind=list, create=True)
    assert caught.value.message.startswith("calendars is not a list in the draft; ")
    made: dict[str, Any] = {"calendars": None}
    assert d.section(made, "calendars", kind=list, create=True) == [] and made == {"calendars": []}


# --------------------------------------------- optional-fields-not-clearable


def test_optional_fields_not_clearable_set_money_removes_the_section(v0_doc, default_doc):
    assert registry.get_spec("set_money").params["remove"]["type"] == "boolean"

    # A world with no money object: the section added can be taken out again.
    assert "money" not in v0_doc
    added = run(v0_doc, op("set_money", default_currency="USD")).doc
    assert added["money"] == {"default_currency": "USD"}
    removed = run(added, op("set_money", remove=True)).doc
    assert "money" not in removed and removed == v0_doc
    assert_valid(removed)
    # Nothing to remove is not an error, as for set_fx and set_currency_catalog.
    assert "money" not in run(v0_doc, op("set_money", remove=True)).doc

    # A money object needs the money section: the removal is refused and names the fields.
    error = refused(default_doc, op("set_money", remove=True))
    assert error.reason == "not_allowed"
    assert error.details["codes"] == ["E_AMOUNT_CURRENCY_WITHOUT_MONEY"]
    assert "world.pops[pop_main].daily_transact_amount" in error.details["fields"]
    assert "world.pops[pop_main].own_funds.opening_amount" in error.details["fields"]
    assert "world.pops[pop_main].spending_needs[0].avg_ticket" in error.details["fields"]
    assert "world.pops[pop_main].product_links[0].load_target_amount" in error.details["fields"]

    # The check reads the document the batch leaves: a section set again stands.
    ctx = run(default_doc, op("set_money", remove=True),
              op("set_money", default_currency="USD", enforce_money_object=True))
    assert ctx.doc["money"] == {"default_currency": "USD", "enforce_money_object": True}
    assert_valid(ctx.doc)


def test_optional_fields_not_clearable_set_scenario_clears_start_date(default_doc, v0_doc):
    spec = registry.get_spec("set_scenario")
    assert spec.params["clear"]["items"]["enum"] == ["start_date"]

    with_date = run(v0_doc, op("set_scenario", start_date="2026-03-01")).doc
    assert with_date["scenario"]["start_date"] == "2026-03-01"
    cleared = run(with_date, op("set_scenario", clear=["start_date"])).doc
    assert "start_date" not in cleared["scenario"] and cleared == v0_doc
    assert_valid(cleared)

    # With another field in the same call; clearing an absent field changes nothing.
    ctx = run(default_doc, op("set_scenario", seed=99, clear=["start_date"]))
    assert ctx.doc["scenario"]["seed"] == 99 and "start_date" not in ctx.doc["scenario"]
    assert_valid(ctx.doc)

    error = refused(default_doc, op("set_scenario", start_date="today", clear=["start_date"]))
    assert error.reason == "invalid_argument" and error.details["fields"] == ["start_date"]
    assert refused(default_doc, op("set_scenario", clear=["seed"])).reason == "invalid_argument"
    assert refused(default_doc, op("set_scenario", clear=[])).reason == "nothing_to_change"
    assert refused(default_doc, op("set_scenario")).reason == "nothing_to_change"


# ------------------------------------------------- empty-string-ids-accepted


@pytest.mark.parametrize("value", ["", " ", "\n\t", None, 5])
def test_empty_string_ids_accepted_require_id_refuses(value):
    with pytest.raises(OperationError) as caught:
        d.require_id(value, "create_thing: thing_id")
    assert caught.value.reason == "invalid_argument"
    assert caught.value.message == "create_thing: thing_id must not be empty"
    assert caught.value.details == {"argument": "thing_id"}


def test_empty_string_ids_accepted_require_id_returns_the_id():
    assert d.require_id("pop_a", "create_pop: pop_id") == "pop_a"
    assert d.require_id(" a ", "create_pop: pop_id") == " a "
    with pytest.raises(OperationError) as caught:
        d.require_id("", "create_pop: product_links[].product_id", argument="product_links")
    assert caught.value.details == {"argument": "product_links"}


# ------------------------------------------------ the family on shipped worlds


def test_document_operations_apply_on_the_default_config(default_doc):
    ctx = run(
        default_doc,
        op("set_scenario", seed=5, market_id="m2", start_date="2026-02-01"),
        op("set_simulation", tick_wall_clock_base_ms=0, debug_history_default_ticks=3),
        op("set_control_defaults", accepting_onboard=False),
        op("set_money", amount_rounding_mode="half_even"),
        op("set_mal", mal_label="Everyone else"),
    )
    assert ctx.doc["scenario"]["id"] == "prototype_vendor_pop_v1"
    assert ctx.doc["simulation"]["agent_method_order"] == ["Onboard", "Transact"]
    assert ctx.doc["control_defaults"]["accepting_onboard"] is False
    assert ctx.doc["money"]["amount_rounding_mode"] == "half_even"
    assert ctx.doc["world"]["mal"]["mal_label"] == "Everyone else"
    assert_valid(ctx.doc)


def test_first_set_of_an_optional_section_names_what_it_needs(v0_doc):
    for name, args, missing in (
            ("set_money", {"enforce_money_object": True}, "default_currency"),
            ("set_currency_catalog", {"format": "yaml"}, "path"),
            ("set_fx", {"source_refs": ["a"]}, "source_policy")):
        v0_doc.pop(name.removeprefix("set_"), None)
        error = refused(v0_doc, op(name, **args))
        assert error.reason == "missing_companion" and error.details["missing"] == [missing]
    ctx = run(v0_doc, op("set_currency_catalog", path="configs/reference/currencies.yaml", format="yaml"))
    assert ctx.doc["currency_catalog"] == {
        "source_type": "local_file",
        "local_file": {"path": "configs/reference/currencies.yaml", "format": "yaml"}}
