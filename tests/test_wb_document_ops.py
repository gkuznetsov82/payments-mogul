"""World Builder editor: the document and scenario operation family (spec 97
§Document and scenario) and the document helpers every family shares.

Handoff 98 review findings covered here, by finding id:

- `non-mapping-section-crash`: an operation that would write into a place of
  the draft that holds another type is refused and names the place; it does
  not raise `TypeError`, and it does not overwrite what the draft holds;
- `optional-fields-not-clearable`: `set_money` takes `remove`, `set_scenario`
  takes a `clear` list;
- `empty-string-ids-accepted`: the shared `document.require_id`.

Round 2 findings:

- `fx-nested-unknown-keys`: `set_fx` refuses a key the fx config models do not
  define, inside `local_file` and inside a Frankfurter source;
- `sequence-rows-type-error`: the readers of `document.py` pass over a place
  of another type, the fee and demand lists of a sequence included;
- `remove-with-other-arguments`: `remove` is given alone, and `set_money`
  does not remove the section under a custodian opening row.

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
V2_PATH = ROOT / "configs" / "prototype_v2_foundations_example.yaml"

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


@pytest.fixture()
def v2_doc() -> dict[str, Any]:
    return d.parse_yaml(V2_PATH.read_text(encoding="utf-8"))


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


# ---------------------------------------------------- fx-nested-unknown-keys


def _object_schemas(schema: Any, path: str = "") -> list[tuple[str, dict[str, Any]]]:
    """Every object schema with declared properties inside an argument schema."""
    found: list[tuple[str, dict[str, Any]]] = []
    if not isinstance(schema, dict):
        return found
    if schema.get("properties"):
        found.append((path, schema))
        for key, sub in schema["properties"].items():
            found += _object_schemas(sub, f"{path}.{key}")
    if "items" in schema:
        found += _object_schemas(schema["items"], f"{path}[]")
    for index, option in enumerate(schema.get("anyOf") or []):
        found += _object_schemas(option, f"{path}|{index}")
    return found


def test_fx_nested_unknown_keys_every_document_object_schema_has_the_keys_of_its_model():
    """A nested object of a document operation takes the fields of its config
    model and no other key. The one free-form mapping declares no properties."""
    from engine.config import models

    closed = {}
    for name in DOCUMENT_OPERATIONS:
        for argument, schema in registry.get_spec(name).params.items():
            for path, found in _object_schemas(schema, f"{name}.{argument}"):
                assert found.get("additionalProperties") is False, path
                closed[path] = sorted(found["properties"])
    assert closed == {
        "set_fx.local_file": sorted(models.FXLocalFileSource.model_fields),
        "set_fx.frankfurter_sources[]": sorted(models.FrankfurterSourceConfig.model_fields),
    }
    provider_map = registry.get_spec("set_fx").params["frankfurter_sources"]["items"]["properties"][
        "country_provider_map"]
    assert provider_map["type"] == "object" and "properties" not in provider_map

    # The flat operations take the fields of their models (the two the spec
    # fixes, and the id of the only scenario, are not arguments).
    flat = {
        "set_scenario": (set(models.ScenarioConfig.model_fields) - {"id"}) | {"clear"},
        "set_simulation": set(models.SimulationConfig.model_fields) - {
            "agent_method_order", "agent_iteration_policy"},
        "set_control_defaults": set(models.ControlDefaultsConfig.model_fields),
        "set_money": set(models.MoneyConfig.model_fields) | {"remove"},
        "set_currency_catalog": set(models.CurrencyCatalogLocalFile.model_fields) | {
            "allow_local_overrides", "remove"},
        "set_mal": set(models.MalConfig.model_fields),
    }
    for name, expected in flat.items():
        assert set(registry.get_spec(name).params) == expected, name


def test_fx_nested_unknown_keys_local_file_refuses_a_key_the_model_does_not_define(v2_doc):
    error = refused(v2_doc, op("set_fx", source_policy="local_only", local_file={
        "path": "configs/reference/fx_rates.yaml", "format": "yaml", "refresh": "daily"}))
    assert error.reason == "unknown_argument"
    assert error.details["argument"] == "local_file" and error.details["unknown"] == ["refresh"]
    assert error.details["accepted"] == ["enabled", "format", "path"]

    # The valid shape of the closed schema: every field of the model.
    ctx = run(v2_doc, op("set_fx", source_policy="local_only", local_file={
        "enabled": True, "path": "configs/reference/fx_rates.yaml", "format": "yaml"}))
    assert ctx.doc["fx"]["sources"]["local_file"] == {
        "enabled": True, "path": "configs/reference/fx_rates.yaml", "format": "yaml"}
    assert_valid(ctx.doc)


def test_fx_nested_unknown_keys_frankfurter_source_refuses_a_key_the_model_does_not_define(v2_doc):
    error = refused(v2_doc, op("set_fx", source_policy="frankfurter_only", source_refs=["f1"],
                               frankfurter_sources=[{"source_id": "f1", "base_country": "US",
                                                     "default_provider": "ECB", "api_key": "k"}]))
    assert error.reason == "unknown_argument"
    assert error.details["argument"] == "frankfurter_sources" and error.details["unknown"] == ["api_key"]
    assert "[0]" in error.message and "api_key" in error.message

    # The valid shape: every field of the model; the provider map keeps the
    # keys the author chooses.
    source = {"source_id": "f1", "enabled": True, "base_url": "https://api.frankfurter.dev/v2",
              "base_country": "US", "country_provider_map": {"US": "FED", "AE": "CBUAE"},
              "default_provider": "ECB"}
    ctx = run(v2_doc, op("set_fx", source_policy="frankfurter_only", source_refs=["f1"],
                         frankfurter_sources=[source]))
    assert ctx.doc["fx"]["frankfurter_sources"] == [source]
    assert ctx.doc["fx"]["source_refs"] == ["f1"]
    assert_valid(ctx.doc)


# --------------------------------------------------- sequence-rows-type-error

_NOT_A_LIST = (5, True, "x", {"a": 1})
_PROFILE_LISTS = (
    "transaction_intents", "ledger_construction", "posting_rules", "value_container_construction",
    "asset_transfer_rules", "fee_sequences", "settlement_demand_sequences",
    "settlement_payment_policies", "ledger_value_container_map",
)


def _profile_with(doc: dict[str, Any], key: str) -> dict[str, Any]:
    return next(p for p in d.profiles(doc) if p.get(key))


@pytest.mark.parametrize("wrong", _NOT_A_LIST, ids=repr)
@pytest.mark.parametrize("sequences_key, rows_key, noun, id_field", [
    ("fee_sequences", "fees", "fee", "fee_id"),
    ("settlement_demand_sequences", "settlement_demands", "demand", "settlement_demand_id"),
])
def test_sequence_rows_type_error_fee_and_demand_iterators_pass_over_a_wrong_typed_list(
        sequences_key, rows_key, noun, id_field, wrong, default_doc):
    iterate, find = getattr(d, f"iter_{noun}s"), getattr(d, f"find_{noun}")
    rows_of = getattr(d, f"{noun}s_of")
    profile = _profile_with(default_doc, sequences_key)
    pid = profile["pipeline_profile_id"]
    sequences = profile[sequences_key]
    known = sequences[0][rows_key][0][id_field]
    assert find(profile, known) is not None

    # The contract list of every sequence is of another type: nothing is yielded.
    kept = copy.deepcopy(sequences)
    for sequence in sequences:
        sequence[rows_key] = wrong
    assert list(iterate(profile)) == [] and find(profile, known) is None
    assert rows_of(profile, sequences[0]) == []
    with pytest.raises(OperationError) as caught:
        rows_of(profile, sequences[0], create=True)
    assert caught.value.reason == "not_allowed"
    assert caught.value.details == {
        "path": f"pipeline.pipeline_profiles[{pid}].{sequences_key}[{sequences[0]['sequence_id']}].{rows_key}",
        "expected": "list", "found": type(wrong).__name__}
    assert sequences[0][rows_key] == wrong  # nothing is overwritten

    # An absent or null list is created by a writer; a reader gets an empty one.
    sequences[0][rows_key] = None
    assert rows_of(profile, sequences[0]) == [] and sequences[0][rows_key] is None
    assert rows_of(profile, sequences[0], create=True) == [] and sequences[0][rows_key] == []

    # One sequence of another type, and one entry of another type, among good ones.
    profile[sequences_key] = [wrong, *copy.deepcopy(kept)]
    profile[sequences_key][1][rows_key][:0] = [5, "x", [1], None]
    assert [row[id_field] for _, row in iterate(profile)] == [
        row[id_field] for sequence in kept for row in sequence[rows_key]]

    # The sequence list itself of another type.
    profile[sequences_key] = wrong
    assert list(iterate(profile)) == [] and find(profile, known) is None


@pytest.mark.parametrize("wrong", _NOT_A_LIST, ids=repr)
@pytest.mark.parametrize("key", _PROFILE_LISTS)
def test_sequence_rows_type_error_every_rule_list_of_a_profile(key, wrong, default_doc):
    """Intents, ledgers, containers, postings, transfers, payment policies,
    the two sequence lists and the ledger map: a reader gets an empty list, a
    writer is refused and names the list."""
    profile = d.profiles(default_doc)[0]
    profile[key] = wrong
    assert d.profile_list(profile, key) == []
    assert list(d.iter_fees(profile)) is not None and list(d.iter_demands(profile)) is not None
    with pytest.raises(OperationError) as caught:
        d.profile_list(profile, key, create=True)
    assert caught.value.reason == "not_allowed"
    assert caught.value.details["path"] == (
        f"pipeline.pipeline_profiles[{profile['pipeline_profile_id']}].{key}")
    assert profile[key] == wrong


@pytest.mark.parametrize("wrong", [5, True, "x", [1], {"a": 1}], ids=repr)
def test_sequence_rows_type_error_profiles_products_pops_and_links(wrong, default_doc):
    """The finders and iterators over world parties and profiles never raise
    on a place of another type, whichever place it is."""
    pop_id = default_doc["world"]["pops"][0]["pop_id"]
    vendor_id = default_doc["world"]["vendor_agents"][0]["vendor_id"]
    product_id = default_doc["world"]["vendor_agents"][0]["products"][0]["product_id"]
    profile_id = d.profiles(default_doc)[0]["pipeline_profile_id"]

    def read(doc: dict[str, Any]) -> None:
        d.find_vendor(doc, vendor_id), d.find_pop(doc, pop_id), d.find_product(doc, product_id)
        d.find_profile(doc, profile_id), d.mal_id(doc), d.default_currency(doc)
        for _, product in d.iter_products(doc):
            d.entity_roles(product), d.container_openings(product)
            for role in list(d.entity_roles(product)):
                d.resolve_role_product(doc, product, role)
        for field in ("daily_transact_amount", "opening_amount", "load_target_amount", "avg_ticket"):
            d.money_value(doc, 5, field=field)

    places = [
        ("pipeline",), ("pipeline", "pipeline_profiles"), ("pipeline", "pipeline_profiles", 0),
        ("world",), ("world", "vendor_agents"), ("world", "vendor_agents", 0),
        ("world", "vendor_agents", 0, "products"), ("world", "vendor_agents", 0, "products", 0),
        ("world", "vendor_agents", 0, "products", 0, "pipeline_role_bindings"),
        ("world", "vendor_agents", 0, "products", 0, "pipeline_role_bindings", "entity_roles"),
        ("world", "pops"), ("world", "pops", 0), ("world", "pops", 0, "own_funds"),
        ("world", "pops", 0, "spending_needs"), ("world", "pops", 0, "product_links"),
        ("world", "pops", 0, "product_links", 0), ("world", "pops", 0, "channel_links"),
        ("world", "pops", 0, "channel_links", 0), ("world", "mal"), ("money",),
    ]
    for place in places:
        doc = copy.deepcopy(default_doc)
        node = doc
        for key in place[:-1]:
            node = node[key]
        node[place[-1]] = wrong
        read(doc)  # does not raise


def test_sequence_rows_type_error_a_pop_operation_previews_on_such_a_draft():
    """The reproduction: every `settlement_demands` of the funding rail's
    profile is a number. The session opens the draft as invalid, and a link
    edit previews (it names what a Load of the link lacks) instead of raising
    TypeError."""
    document = d.parse_yaml(DEFAULT_PATH.read_text(encoding="utf-8"))
    pop = document["world"]["pops"][0]
    link = pop["product_links"][0]
    instrument = d.require_product(document, link["product_id"], link["vendor_id"])[1]
    from engine.config import models
    rail = d.resolve_role_product(document, instrument, models.FUNDING_RAIL_ROLE)[1]
    profile = d.require_profile(document, rail["pipeline_profile_id"])
    assert d.find_demand(profile, models.SD_LOAD_POP_TO_RAIL) is not None
    for sequence in profile["settlement_demand_sequences"]:
        sequence["settlement_demands"] = 5

    session = SessionStore().open(yaml_text=d.dump_yaml(document))
    assert not session.valid
    preview = session.preview([op("update_product_link", pop_id=pop["pop_id"],
                                  product_id=link["product_id"], load_target_amount=250)])
    load = next(f for f in preview["money_facts"] if f["amount"] == "Load")
    assert load["codes"] == ["E_POP_SETTLEMENT_INVALID"]
    assert models.SD_LOAD_POP_TO_RAIL in load["missing"]
    for sequence in d.require_profile(d.parse_yaml(session.yaml_text), profile["pipeline_profile_id"])[
            "settlement_demand_sequences"]:
        assert sequence["settlement_demands"] == 5  # the draft is not rewritten


# ----------------------------------------------- remove-with-other-arguments


@pytest.mark.parametrize("name, other", [
    ("set_money", {"default_currency": "EUR"}),
    ("set_money", {"enforce_money_object": False}),
    ("set_money", {"amount_rounding_mode": "half_even"}),
    ("set_currency_catalog", {"path": "x.yaml"}),
    ("set_currency_catalog", {"allow_local_overrides": False}),
    ("set_fx", {"source_policy": "local_only"}),
    ("set_fx", {"clear_local_file": True}),
    ("set_fx", {"source_refs": []}),
])
def test_remove_with_other_arguments_is_refused(name, other, v0_doc):
    # A world with the three optional sections and no Pop money object.
    doc = run(v0_doc,
              op("set_money", default_currency="USD"),
              op("set_currency_catalog", path="configs/reference/currencies.yaml"),
              op("set_fx", source_policy="local_only", local_file={"path": "fx.yaml"})).doc
    section = name.removeprefix("set_")
    assert section in doc
    error = refused(doc, op(name, remove=True, **other))
    assert error.reason == "invalid_argument"
    assert "remove takes no other argument" in error.message
    assert error.details == {"argument": "remove", "fields": sorted(other)}
    assert error.operation == name

    # A null beside it is "not given"; without remove the other argument applies.
    assert section not in run(doc, op(name, remove=True, **{key: None for key in other})).doc
    assert section not in run(doc, op(name, remove=True)).doc
    assert section in run(doc, op(name, remove=False, **other)).doc
    assert section in run(doc, op(name, **other)).doc


def test_remove_with_other_arguments_set_fx_does_not_set_and_clear_the_local_file(v2_doc):
    error = refused(v2_doc, op("set_fx", local_file={"path": "fx.yaml"}, clear_local_file=True))
    assert error.reason == "invalid_argument"
    assert error.details == {"argument": "clear_local_file", "fields": ["local_file"]}
    # Each alone still applies.
    assert run(v2_doc, op("set_fx", local_file={"path": "fx.yaml"})).doc["fx"]["sources"] == {
        "local_file": {"path": "fx.yaml"}}
    assert "sources" not in run(v2_doc, op("set_fx", clear_local_file=True)).doc["fx"]


def _scalar_money(doc: dict[str, Any]) -> None:
    """Rewrite every Pop money object of the document as a scalar."""
    for pop in doc["world"]["pops"]:
        pop["daily_transact_amount"] = d.money_amount(pop["daily_transact_amount"])
        for key in ("opening_amount", "daily_income"):
            pop["own_funds"][key] = d.money_amount(pop["own_funds"][key])
        for link in pop["product_links"]:
            for key in ("load_target_amount", "opening_balance"):
                if key in link:
                    link[key] = d.money_amount(link[key])
        for need in pop["spending_needs"]:
            need["avg_ticket"] = d.money_amount(need["avg_ticket"])


def test_remove_with_other_arguments_set_money_keeps_the_section_under_an_opening_row(default_doc):
    """A custodian opening row carries a currency: with no money section the
    loader answers E_CLAIM_OPENING_CURRENCY_INVALID, so the removal is refused
    by the rule that refuses it under a Pop money object."""
    rows = [(vendor["vendor_id"], product["product_id"], len(product["deposit_opening_balances"]))
            for vendor, product in d.iter_products(default_doc) if product.get("deposit_opening_balances")]
    assert rows
    expected = [f"world.vendor_agents[{vendor_id}].products[{product_id}].deposit_opening_balances[{index}]"
                for vendor_id, product_id, count in rows for index in range(count)]

    # Pop money objects and opening rows: the Pop fields are named first, the rows beside them.
    error = refused(default_doc, op("set_money", remove=True))
    assert error.details["codes"] == ["E_AMOUNT_CURRENCY_WITHOUT_MONEY"]
    assert error.details["deposit_opening_rows"] == expected
    assert "deposit_opening_balances[] row(s)" in error.message

    # No Pop money object is left: the opening rows alone refuse the removal.
    _scalar_money(default_doc)
    default_doc["money"]["enforce_money_object"] = False
    assert_valid(default_doc)
    error = refused(default_doc, op("set_money", remove=True))
    assert error.reason == "not_allowed" and error.operation == "set_money"
    assert error.details == {"fields": expected, "codes": ["E_CLAIM_OPENING_CURRENCY_INVALID"]}
    assert expected[0] in error.message
    # What the loader would have said of the document the batch was refused for.
    without = copy.deepcopy(default_doc)
    del without["money"]
    assert error_codes(without) == ["E_CLAIM_OPENING_CURRENCY_INVALID"]

    # The check reads the document the batch leaves: a section set again stands.
    ctx = run(default_doc, op("set_money", remove=True),
              op("set_money", default_currency="USD", enforce_money_object=False))
    assert ctx.doc["money"] == {"default_currency": "USD", "enforce_money_object": False}
    assert_valid(ctx.doc)

    # A list with no row, on any product, needs no currency.
    for _, product in d.iter_products(default_doc):
        if "deposit_opening_balances" in product:
            product["deposit_opening_balances"] = []
    assert "money" not in run(default_doc, op("set_money", remove=True)).doc
