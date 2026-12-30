"""The operation catalog publishes what a generated form needs (spec 97
§Editor UI, ADR-0012 decision 26, criterion 27).

A form is generated from `GET /session/{id}/operations` alone: the argument
schemas of the catalog and `helpers.references`. These tests walk every
argument of every operation, at every depth, and hold the catalog to that:

- no argument is a bare object, a bare array or an untyped value, except the
  one value whose shape chapter 40 leaves open (`fees[].filter`);
- every form annotation (`x-...`) is one of the documented vocabulary and
  names arguments and reference kinds that exist;
- an argument that names an entity of the draft says which kind, and an
  argument that creates one says so;
- `reference_index` has the entries each kind of picker offers, for the
  shipped worlds, and never fails on a malformed draft.

`control_of` and `offered` below are the reference reading of the vocabulary:
which control a schema takes and which entries a picker offers.
"""

from __future__ import annotations

import copy
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional

import pytest
from fastapi.testclient import TestClient

from engine import yamlio
from engine.config.models import (
    CUSTODIAN_PRODUCT_CLASS,
    INSTRUMENT_PRODUCT_CLASSES,
    SINK_PRODUCT_CLASSES,
)
from engine.world_builder.editor import catalog_refs, registry
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.session import store
from engine.world_builder.service import app

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WORLD = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
FIXTURE_WORLD = ROOT / "tests" / "fixtures" / "v3_pipeline_full.yaml"
FOUNDATIONS_WORLD = ROOT / "configs" / "prototype_v2_foundations_example.yaml"
SHIPPED_WORLDS = (DEFAULT_WORLD, FIXTURE_WORLD)

PRODUCT_CLASSES = set(INSTRUMENT_PRODUCT_CLASSES) | set(SINK_PRODUCT_CLASSES) | {CUSTODIAN_PRODUCT_CLASS}

#: The operation modules whose arguments are annotated in the second stage of
#: review fix 3. Their operations are walked like every other; what the walk
#: finds in them is tolerated while the module is named here. The second stage
#: annotates them and empties this constant. A module that has nothing left to
#: annotate may not stay in it.
ANNOTATED_IN_STAGE_2: tuple[str, ...] = ("kits", "delete_ops")

#: The only values a form edits as raw JSON: chapter 40 leaves their shape open.
OPEN_SHAPES = {("add_fee", "filter"), ("update_fee", "filter")}

#: Every form annotation of the catalog.
VOCABULARY = {
    "x-ref", "x-new-id", "x-choice", "x-shape", "x-when", "x-required",
    "x-money-fact", "x-from-document", "x-open-shape",
}
#: The keys of `x-ref` beside `kind` and the scope keys.
REF_OPTIONS = {"classes", "context", "also", "where", "keys_of", "of"}


def world(path: Path) -> dict[str, Any]:
    return yamlio.load(path.read_text(encoding="utf-8"))


def module_of(operation: str) -> str:
    return registry.get_spec(operation).handler.__module__.rsplit(".", 1)[-1]


# ------------------------------------------------------------------- the walk


@dataclass(frozen=True)
class Node:
    """One schema of the catalog: an argument, or a part of one."""

    operation: str
    #: Dotted path from the operation's arguments; `[]` is a list item, `*` a
    #: value of a map with authored keys, `(key)` the key of such a map.
    path: str
    #: The property name the schema sits under (the argument name at the top).
    name: str
    schema: dict[str, Any]
    #: The `properties` of each enclosing object, outermost first. An argument
    #: name in an annotation is looked up in the innermost one that has it.
    frames: tuple[dict[str, Any], ...]
    part: str  # "argument" | "item" | "value" | "key" | "form"


def _walk(operation: str, path: str, name: str, schema: Any, frames: tuple[dict[str, Any], ...],
          part: str) -> Iterator[Node]:
    if not isinstance(schema, dict):
        yield Node(operation, path, name, {}, frames, part)
        return
    yield Node(operation, path, name, schema, frames, part)
    for form in schema.get("anyOf", ()):
        yield from _walk(operation, path, name, form, frames, "form")
    properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    inner = frames + (properties,)
    for key, sub in properties.items():
        yield from _walk(operation, f"{path}.{key}", key, sub, inner, "argument")
    if "items" in schema:
        yield from _walk(operation, f"{path}[]", name, schema["items"], frames, "item")
    if isinstance(schema.get("additionalProperties"), dict):
        yield from _walk(operation, f"{path}.*", name, schema["additionalProperties"], inner, "value")
    if "propertyNames" in schema:
        yield from _walk(operation, f"{path}(key)", name, schema["propertyNames"], frames, "key")


def catalog_nodes() -> list[Node]:
    nodes: list[Node] = []
    for entry in registry.catalog():
        arguments = entry["arguments"]
        frames = (arguments["properties"],)
        for name, schema in arguments["properties"].items():
            nodes.extend(_walk(entry["name"], name, name, schema, frames, "argument"))
    return nodes


def resolve(frames: tuple[dict[str, Any], ...], name: str) -> Optional[dict[str, Any]]:
    """The schema of the argument an annotation names: looked up in the object
    that holds the annotated field, then in each enclosing object. A dotted
    name descends from the argument it starts with."""
    head, *rest = name.split(".")
    for properties in reversed(frames):
        if head in properties:
            schema = properties[head]
            for key in rest:
                schema = (schema.get("properties") or {}).get(key) if isinstance(schema, dict) else None
                if schema is None:
                    return None
            return schema
    return None


def _is_money(schema: dict[str, Any]) -> bool:
    forms = schema.get("anyOf")
    if not isinstance(forms, list) or len(forms) != 2:
        return False
    number = [f for f in forms if f.get("type") == "number"]
    objects = [f for f in forms if f.get("type") == "object"]
    return (len(number) == 1 and len(objects) == 1
            and set(objects[0].get("properties", {})) == {"amount", "currency"}
            and objects[0].get("additionalProperties") is False)


def control_of(schema: dict[str, Any]) -> str:
    """The control a generated form gives a schema. `?` is a schema a form
    cannot give a control: a bare object, a bare array or an untyped value."""
    if schema.get("x-open-shape") is True:
        return "json"
    if "anyOf" in schema:
        return "money" if schema.get("x-shape") == "money" and _is_money(schema) else "?"
    declared = schema.get("type")
    if declared == "string":
        if "x-ref" in schema:
            return "picker"
        return "select" if "enum" in schema else "text"
    if declared in ("number", "integer", "boolean"):
        return declared
    if declared == "array":
        items = schema.get("items")
        if not isinstance(items, dict) or not items:
            return "?"
        return "multi-select" if items.get("type") == "string" and "enum" in items else "rows"
    if declared == "object":
        each = schema.get("additionalProperties")
        if each is False:
            return "group" if schema.get("properties") else "?"
        if isinstance(each, dict) and each and isinstance(schema.get("propertyNames"), dict):
            return "map"
    return "?"


def split_by_stage(found: list[tuple[str, str]]) -> tuple[list[tuple[str, str]], dict[str, list[tuple[str, str]]]]:
    """`found` as (what must hold now, what stage 2 completes by module)."""
    now: list[tuple[str, str]] = []
    later: dict[str, list[tuple[str, str]]] = {}
    for operation, path in found:
        module = module_of(operation)
        if module in ANNOTATED_IN_STAGE_2:
            later.setdefault(module, []).append((operation, path))
        else:
            now.append((operation, path))
    return now, later


# ------------------------------------------------------------ shapes, at depth


def bare_shapes() -> list[tuple[str, str]]:
    found = []
    for node in catalog_nodes():
        if node.part == "key":
            if node.schema.get("type") != "string":
                found.append((node.operation, node.path))
            continue
        control = control_of(node.schema)
        if control == "?" or (control == "json" and (node.operation, node.path) not in OPEN_SHAPES):
            found.append((node.operation, node.path))
    return found


def test_no_argument_is_a_bare_object_a_bare_array_or_an_untyped_value():
    """At every depth of every operation a form finds a control: a field, a
    group, rows, a map with a declared value shape, a picker. Raw JSON is left
    to the open shape alone."""
    now, _ = split_by_stage(bare_shapes())
    assert now == []


def test_the_open_shape_is_fees_filter_and_nothing_else():
    marked = {(n.operation, n.path) for n in catalog_nodes() if "x-open-shape" in n.schema}
    assert marked == OPEN_SHAPES
    for node in catalog_nodes():
        if "x-open-shape" in node.schema:
            assert node.schema["x-open-shape"] is True and node.schema["type"] == "object"


def test_every_schema_has_one_type_and_every_field_is_described():
    """A union of types has no control. Every field, at every depth, says
    what it is: the form shows that text beside the label."""
    untyped, undescribed = [], []
    for node in catalog_nodes():
        if "anyOf" in node.schema or node.part == "form":
            continue
        if not isinstance(node.schema.get("type"), str):
            untyped.append((node.operation, node.path))
        if node.part == "argument" and not node.schema.get("description"):
            undescribed.append((node.operation, node.path))
    assert split_by_stage(untyped)[0] == []
    assert split_by_stage(undescribed)[0] == []


def test_stage_2_modules_still_have_something_to_annotate():
    """`ANNOTATED_IN_STAGE_2` names only modules the walk still finds gaps in,
    so it cannot outlive the work it stands for."""
    _, bare = split_by_stage(bare_shapes())
    _, plain = split_by_stage([(n.operation, n.path) for n in unmarked_id_arguments()])
    for module in ANNOTATED_IN_STAGE_2:
        assert bare.get(module) or plain.get(module), (
            f"{module} is fully annotated: remove it from ANNOTATED_IN_STAGE_2")
    assert set(ANNOTATED_IN_STAGE_2) <= {module_of(e["name"]) for e in registry.catalog()}


# --------------------------------------------------------- the annotation keys


def test_only_the_documented_annotations_are_used():
    used = set()
    for node in catalog_nodes():
        used |= {key for key in node.schema if key.startswith("x-")}
    for entry in registry.catalog():
        used |= {key for key in entry["arguments"] if key.startswith("x-")}
    assert used <= VOCABULARY, sorted(used - VOCABULARY)


def test_reference_marks_name_documented_kinds_and_arguments_that_exist():
    index = catalog_refs.reference_index(world(DEFAULT_WORLD))
    fields = {kind: set().union(*(entry.keys() for entry in entries)) if entries else set()
              for kind, entries in index.items()}
    problems = []
    for node in catalog_nodes():
        mark = node.schema.get("x-ref")
        if mark is None:
            continue
        where = (node.operation, node.path)
        if node.schema.get("type") != "string":
            problems.append((where, "a reference is a string"))
        kind = mark.get("kind")
        if kind not in registry.REF_KINDS:
            problems.append((where, f"unknown kind {kind!r}"))
            continue
        unknown = set(mark) - {"kind"} - REF_OPTIONS - set(registry.REF_SCOPES)
        if unknown:
            problems.append((where, f"unknown keys {sorted(unknown)}"))
        for scope in set(mark) & set(registry.REF_SCOPES):
            if resolve(node.frames, mark[scope]) is None:
                problems.append((where, f"scope {scope}: no argument '{mark[scope]}'"))
            if scope not in fields[kind]:
                problems.append((where, f"scope {scope}: entries of kind {kind} have no such field"))
        for option in ("keys_of", "of"):
            if option in mark and resolve(node.frames, mark[option]) is None:
                problems.append((where, f"{option}: no argument '{mark[option]}'"))
        if "keys_of" in mark and control_of(resolve(node.frames, mark["keys_of"]) or {}) != "map":
            problems.append((where, "keys_of names an argument that is not a map"))
        if "of" in mark:
            product = resolve(node.frames, mark["of"]) or {}
            if kind != "vendor" or product.get("x-ref", {}).get("vendor") != node.name:
                problems.append((where, "of: the vendor part of a product reference that names it back"))
        if "classes" in mark and (kind != "product" or not set(mark["classes"]) <= PRODUCT_CLASSES
                                  or not mark["classes"]):
            problems.append((where, f"classes {mark.get('classes')}"))
        if "context" in mark and (kind != "role" or mark["context"] is not True):
            problems.append((where, "context is for a role reference"))
        if "also" in mark and not (mark["also"] and all(isinstance(v, str) for v in mark["also"])):
            problems.append((where, "also lists literal tokens"))
        for field in mark.get("where", {}):
            if field not in fields[kind]:
                problems.append((where, f"where: entries of kind {kind} have no field '{field}'"))
    assert problems == []


def test_new_id_marks_name_a_kind():
    for node in catalog_nodes():
        if "x-new-id" in node.schema:
            assert node.schema["x-new-id"] in registry.REF_KINDS, (node.operation, node.path)
            assert node.schema.get("type") == "string" and "x-ref" not in node.schema, (
                node.operation, node.path)


def test_conditions_name_arguments_and_values_they_can_hold():
    """`x-when` and a conditional `x-required` name an argument a form can
    read in the same call, and values that argument can take."""
    problems = []
    for node in catalog_nodes():
        for key in ("x-when", "x-required"):
            condition = node.schema.get(key)
            if condition is None or (key == "x-required" and condition is True):
                continue
            where = (node.operation, node.path, key)
            if not isinstance(condition, dict) or not condition:
                problems.append((where, "a condition is a non-empty mapping"))
                continue
            for name, values in condition.items():
                target = resolve(node.frames, name)
                if target is None:
                    problems.append((where, f"no argument '{name}'"))
                    continue
                if not isinstance(values, list) or not values:
                    problems.append((where, f"'{name}' lists no value"))
                elif "enum" in target and not set(values) <= set(target["enum"]):
                    problems.append((where, f"'{name}' cannot be {values}"))
                elif target.get("type") == "boolean" and not all(isinstance(v, bool) for v in values):
                    problems.append((where, f"'{name}' is true or false"))
    assert problems == []


def _choices() -> Iterator[tuple[tuple[str, str], dict[str, Any], dict[str, Any]]]:
    """Every `x-choice` with the properties of the object it is about."""
    for entry in registry.catalog():
        for one in entry["arguments"].get("x-choice", ()):
            yield (entry["name"], ""), one, entry["arguments"]["properties"]
    for node in catalog_nodes():
        for one in node.schema.get("x-choice", ()):
            yield (node.operation, node.path), one, node.schema.get("properties") or {}


def test_choices_are_among_keys_of_the_object_they_sit_on():
    seen = 0
    for where, one, properties in _choices():
        seen += 1
        assert set(one) == {"options", "required"} and isinstance(one["required"], bool), where
        assert len(one["options"]) >= 2, where
        labels = [option["label"] for option in one["options"]]
        assert len(set(labels)) == len(labels), where
        firsts = [option["keys"][0] for option in one["options"]]
        assert len(set(firsts)) == len(firsts), where
        for option in one["options"]:
            assert set(option) <= {"label", "keys", "with"} and option["keys"], where
            for key in option["keys"] + option.get("with", []):
                assert key in properties, (where, key)
    assert seen > 0


def test_shapes_and_money_fact_marks_are_well_formed():
    for node in catalog_nodes():
        where = (node.operation, node.path)
        if "x-shape" in node.schema:
            assert node.schema["x-shape"] in registry.SHAPES, where
        if node.schema.get("x-shape") == "money":
            assert _is_money(node.schema), where
        if node.schema.get("x-shape") == "role_selector":
            assert set(node.schema["properties"]) == {"agent_id", "product_id", "local"}, where
            assert node.schema["x-choice"][0]["required"] is True, where
        if "anyOf" in node.schema:
            assert node.schema.get("x-shape") == "money", where
        fact = node.schema.get("x-money-fact")
        if fact is not None:
            assert set(fact) <= {"amount", "required", "condition"} and fact["amount"], where
            assert fact["required"] in ("always", "conditional"), where
            assert ("condition" in fact) == (fact["required"] == "conditional"), where
        if "x-from-document" in node.schema:
            assert isinstance(node.schema["x-from-document"], str) and node.schema["x-from-document"], where


# ------------------------------------------- references and ids, by argument name

#: A string argument of one of these names is the id of an entity: it names an
#: existing one (`x-ref`) or creates one (`x-new-id`).
_ID_NAME = re.compile(r"(^|_)(id|ids|ref|role|product)$")

#: The arguments of those names that are plain text, and why.
PLAIN_TEXT = {
    ("set_scenario", "market_id"): "a free label of the scenario; no entity has it",
    ("set_mal", "mal_id"): "renames the one built-in MAL; nothing is picked or created",
    ("set_fx", "frankfurter_sources[].source_id"): "an fx source is not an entity a picker lists",
    ("add_fee", "formula_ref"): "a formula name the runtime does not expand",
    ("update_fee", "formula_ref"): "a formula name the runtime does not expand",
    ("add_settlement_demand", "formula_ref"): "a formula name the runtime does not expand",
    ("update_settlement_demand", "formula_ref"): "a formula name the runtime does not expand",
    ("set_fee_price", "formula_ref"): "a formula name the runtime does not expand",
    ("set_demand_price", "formula_ref"): "a formula name the runtime does not expand",
    ("create_product", "settlement_claim_ref.claim_ref"): "names an entry of claims given in the same call",
    ("create_product", "fee_claim_ref.claim_ref"): "names an entry of claims given in the same call",
    ("create_vendor", "product.settlement_claim_ref.claim_ref"): "names an entry of claims given in the same call",
    ("create_vendor", "product.fee_claim_ref.claim_ref"): "names an entry of claims given in the same call",
}


def unmarked_id_arguments() -> list[Node]:
    found = []
    for node in catalog_nodes():
        if node.part not in ("argument", "item") or node.schema.get("type") != "string":
            continue
        if "enum" in node.schema or "x-ref" in node.schema or "x-new-id" in node.schema:
            continue
        if _ID_NAME.search(node.name):
            found.append(node)
    return found


def test_an_argument_that_names_an_entity_is_a_reference_or_a_new_id():
    """A form offers the entries of the draft for an argument that names an
    existing party, and keeps a text field for one that creates an id. Every
    argument named like an id says which of the two it is."""
    now, _ = split_by_stage([(n.operation, n.path) for n in unmarked_id_arguments()])
    assert set(now) == set(PLAIN_TEXT), (
        sorted(set(now) - set(PLAIN_TEXT)), sorted(set(PLAIN_TEXT) - set(now)))


def test_every_reference_kind_the_spec_lists_is_used():
    """Spec 97 §Editor UI: vendor, product, Pop, profile, calendar, region,
    role, intent, fee, demand, container, ledger."""
    used = {n.schema["x-ref"]["kind"] for n in catalog_nodes() if "x-ref" in n.schema}
    assert {"vendor", "product", "pop", "profile", "calendar", "region", "role", "intent",
            "fee", "demand", "container", "ledger"} <= used
    assert used <= set(registry.REF_KINDS)


def _argument(operation: str, path: str) -> dict[str, Any]:
    return next(n.schema for n in catalog_nodes() if (n.operation, n.path) == (operation, path))


def _controls(operation: str) -> dict[str, str]:
    """Path -> control of every argument of an operation, at every depth."""
    return {n.path: control_of(n.schema) for n in catalog_nodes()
            if n.operation == operation and n.part not in ("key", "form")}


def test_the_criterion_27_operations_of_this_stage_need_no_json():
    """create_vendor and create_pop: every argument, at every depth, has a
    control, and existing parties are picked."""
    for operation in ("create_vendor", "create_pop"):
        controls = _controls(operation)
        assert "?" not in controls.values() and "json" not in controls.values(), operation
    vendor = _controls("create_vendor")
    assert vendor["vendor_id"] == "text" and _argument("create_vendor", "vendor_id")["x-new-id"] == "vendor"
    assert vendor["region_id"] == "picker"
    assert vendor["product"] == "group"
    assert vendor["product.product_class"] == "select"
    assert vendor["product.pipeline_profile_id"] == "picker"
    assert vendor["product.entity_roles"] == "map" and vendor["product.entity_roles.*"] == "group"
    assert vendor["product.entity_roles.*.product_id"] == "picker"
    assert vendor["product.coding_table"] == "map" and vendor["product.coding_table.default"] == "group"
    assert vendor["product.accepted_instrument_classes"] == "multi-select"
    assert vendor["product.served_needs"] == "rows"
    assert vendor["product.value_container_balances[].container_ref"] == "picker"
    pop = _controls("create_pop")
    assert pop["own_funds"] == "group" and pop["own_funds.opening_amount"] == "money"
    assert pop["own_funds.custodian_product"] == "group"
    assert pop["own_funds.custodian_product.product_id"] == "picker"
    assert pop["spending_needs"] == "rows" and pop["spending_needs[].avg_ticket"] == "money"
    assert pop["product_links[].product_id"] == "picker" and pop["region_id"] == "picker"
    # Required fields are marked: by `required`, and by `x-required` where the
    # class table asks for a field the argument check does not.
    product = _argument("create_vendor", "product")
    assert product["required"] == ["product_id", "product_label", "product_class"]
    assert product["properties"]["message_pattern"]["x-required"] == {"product_class": ["SinkChannelProduct"]}
    assert product["properties"]["coding_table"]["properties"]["default"]["x-required"] is True


# --------------------------------------------------------- the reference index


def offered(index: dict[str, list[dict[str, Any]]], mark: dict[str, Any],
            values: dict[str, Any]) -> list[str]:
    """The ids a picker offers for an `x-ref` mark, given the values of the
    arguments its scope names (scope key -> value; a missing value does not
    filter)."""
    out: list[str] = []
    for entry in index[mark["kind"]]:
        if "classes" in mark and entry.get("product_class") not in mark["classes"]:
            continue
        if any(entry.get(field) != value for field, value in mark.get("where", {}).items()):
            continue
        kept = True
        for scope in registry.REF_SCOPES:
            value = values.get(scope)
            if scope not in mark or value in (None, ""):
                continue
            held = entry.get(scope)
            kept = kept and (value in held if isinstance(held, list) else held == value)
        if kept and entry["id"] not in out:
            out.append(entry["id"])
    if mark.get("context"):
        out += [entry["id"] for entry in index[catalog_refs.CONTEXT_ROLE]]
    return out + list(mark.get("also", []))


@pytest.mark.parametrize("path", SHIPPED_WORLDS, ids=lambda p: p.name)
def test_every_reference_kind_has_entries_for_a_shipped_world(path):
    index = catalog_refs.reference_index(world(path))
    assert set(index) == set(registry.REF_KINDS) | {catalog_refs.CONTEXT_ROLE}
    for kind, entries in index.items():
        for entry in entries:
            assert isinstance(entry["id"], str) and entry["id"], (kind, entry)
            assert isinstance(entry["label"], str) and entry["label"], (kind, entry)
    # Neither shipped world authors a calendar or a region.
    empty = {kind for kind, entries in index.items() if not entries}
    assert empty == {"calendar", "region"}


def test_calendars_and_regions_are_indexed_where_a_world_authors_them():
    index = catalog_refs.reference_index(world(FOUNDATIONS_WORLD))
    assert index["calendar"] and index["region"]
    assert {entry["calendar"] for entry in index["region"]} <= {entry["id"] for entry in index["calendar"]}


def test_every_reference_of_the_catalog_offers_entries_on_the_default_world():
    """Each `x-ref` of the catalog, read with no scope value, offers entries
    of the default world (calendars and regions aside, which it has none of)."""
    index = catalog_refs.reference_index(world(DEFAULT_WORLD))
    for node in catalog_nodes():
        mark = node.schema.get("x-ref")
        if mark is None or mark["kind"] in ("calendar", "region"):
            continue
        assert offered(index, mark, {}), (node.operation, node.path)


def test_pickers_offer_the_entries_their_scope_selects():
    doc = world(DEFAULT_WORLD)
    index = catalog_refs.reference_index(doc)
    vendors = {v["vendor_id"]: v for v in doc["world"]["vendor_agents"]}
    products = {p["product_id"]: (v, p) for v in vendors.values() for p in v["products"]}
    profiles = {p["pipeline_profile_id"]: p for p in doc["pipeline"]["pipeline_profiles"]}
    instrument_id, (issuer, instrument) = next(
        (pid, vp) for pid, vp in products.items() if vp[1].get("balance_container_ref"))
    profile = profiles[instrument["pipeline_profile_id"]]

    # A product picker offers the classes the argument accepts.
    custodian = _argument("bind_pop_custodian", "custodian_product.product_id")["x-ref"]
    assert custodian["classes"] == [CUSTODIAN_PRODUCT_CLASS]
    assert offered(index, custodian, {}) == [
        pid for pid, (_, p) in products.items() if p["product_class"] == CUSTODIAN_PRODUCT_CLASS]
    channel = _argument("create_channel_link", "product_id")["x-ref"]
    assert offered(index, channel, {}) == [
        pid for pid, (_, p) in products.items() if p["product_class"] == "SinkChannelProduct"]
    # The vendor argument narrows a product picker.
    any_product = _argument("rename_product", "product_id")["x-ref"]
    assert offered(index, any_product, {}) == list(products)
    assert offered(index, any_product, {"vendor": issuer["vendor_id"]}) == [
        p["product_id"] for p in issuer["products"]]

    # A container of a product is one of the profile the product binds.
    opening = _argument("set_container_opening", "container_ref")["x-ref"]
    assert offered(index, opening, {"product": instrument_id}) == [
        c["container_ref"] for c in profile["value_container_construction"]
        if "{ctx.holder}" not in c["path_pattern"]]
    balance = _argument("update_product", "balance_container_ref")["x-ref"]
    assert offered(index, balance, {"product": instrument_id}) == [instrument["balance_container_ref"]]
    in_profile = _argument("create_product", "balance_container_ref")["x-ref"]
    assert offered(index, in_profile, {"profile": instrument["pipeline_profile_id"]}) == [
        instrument["balance_container_ref"]]

    # A role of a product is one it binds; a role of a rule is one a product
    # that runs the profile binds, or a context reference.
    bound = list(instrument["pipeline_role_bindings"]["entity_roles"])
    assert offered(index, _argument("clear_role_binding", "role")["x-ref"], {"product": instrument_id}) == bound
    party = offered(index, _argument("set_demand_parties", "debtor_role")["x-ref"],
                    {"profile": instrument["pipeline_profile_id"]})
    assert set(bound) <= set(party) and {"ctx.pop", "ctx.instrument", "load_payer"} <= set(party)
    assert f"ctx.instrument.{bound[0]}" in party
    custodian_role = offered(index, _argument("add_ledger_map", "custodian_role")["x-ref"],
                             {"profile": instrument["pipeline_profile_id"]})
    assert not [role for role in custodian_role if role.startswith("ctx.")]

    # Fees, demands, ledgers and intents are those of the addressed profile.
    for kind, operation, argument, expected in (
        ("fee", "set_fee_price", "fee_id",
         [f["fee_id"] for s in profile.get("fee_sequences", []) for f in s["fees"]]),
        ("demand", "set_demand_netting", "settlement_demand_id",
         [x["settlement_demand_id"] for s in profile.get("settlement_demand_sequences", [])
          for x in s["settlement_demands"]]),
        ("ledger", "update_ledger", "ledger_ref", [x["ledger_ref"] for x in profile["ledger_construction"]]),
        ("intent", "update_intent", "intent_id", [x["intent_id"] for x in profile["transaction_intents"]]),
    ):
        mark = _argument(operation, argument)["x-ref"]
        assert mark["kind"] == kind
        assert offered(index, mark, {"profile": instrument["pipeline_profile_id"]}) == expected, kind

    # A trigger is an id of any profile.
    triggers = offered(index, _argument("add_posting_rule", "trigger_id")["x-ref"], {})
    for one in profiles.values():
        assert {i["intent_id"] for i in one.get("transaction_intents", [])} <= set(triggers)

    # A claim is one its holder declares; a link is one of the addressed Pop.
    pop = doc["world"]["pops"][0]
    claim = _argument("set_deposit_opening", "claim_ref")["x-ref"]
    assert offered(index, claim, {"holder": instrument_id}) == [c["claim_ref"] for c in instrument["claims"]]
    assert offered(index, claim, {"holder": pop["pop_id"]}) == [pop["own_funds"].get("claim_ref", "own_funds")]
    linked = _argument("update_product_link", "product_id")["x-ref"]
    assert offered(index, linked, {"pop": pop["pop_id"]}) == [l["product_id"] for l in pop["product_links"]]
    holders = offered(index, _argument("set_deposit_opening", "holder_id")["x-ref"], {})
    assert pop["pop_id"] in holders and instrument_id in holders


def _paths(value: Any, prefix: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    yield prefix
    if isinstance(value, dict):
        for key, sub in value.items():
            yield from _paths(sub, prefix + (key,))
    elif isinstance(value, list):
        for i, sub in enumerate(value):
            yield from _paths(sub, prefix + (i,))


def _replaced(doc: Any, path: tuple[Any, ...], value: Any) -> Any:
    out = copy.deepcopy(doc)
    if not path:
        return copy.deepcopy(value)
    holder = out
    for key in path[:-1]:
        holder = holder[key]
    holder[path[-1]] = copy.deepcopy(value)
    return out


_WRONG = (None, 7, 1.5, True, "text", "", [], ["text"], [None], {}, {"x": 1}, {1: 2})


@pytest.mark.parametrize("path", SHIPPED_WORLDS, ids=lambda p: p.name)
def test_reference_index_reads_any_malformed_draft(path, caplog):
    """Every node of a shipped world replaced, in turn, by a value of another
    shape: the index is still built, kind by kind, with text ids only, and no
    kind is given up on."""
    doc = world(path)
    kinds = set(registry.REF_KINDS) | {catalog_refs.CONTEXT_ROLE}
    # Deep paths of one list repeat a shape; every third is enough of them.
    paths = [p for i, p in enumerate(_paths(doc)) if len(p) <= 4 or i % 3 == 0]
    with caplog.at_level(logging.WARNING, logger=catalog_refs.logger.name):
        for at in paths:
            for wrong in _WRONG:
                index = catalog_refs.reference_index(_replaced(doc, at, wrong))
                assert set(index) == kinds
                for entries in index.values():
                    assert all(isinstance(e["id"], str) and e["id"].strip() for e in entries)
    assert caplog.records == [], caplog.records[0].getMessage() if caplog.records else ""


@pytest.mark.parametrize("draft", [
    None, [], "text", 7,
    {"world": None, "pipeline": None},
    {"world": [], "pipeline": []},
    {"world": {"vendor_agents": {"vendor_id": "v"}, "pops": "p"}},
    {"world": {"vendor_agents": [None, 3, {"vendor_id": None}, {"vendor_id": "  "},
                                 {"vendor_id": "v", "products": [None, {"product_id": 7}, {
                                     "product_id": "p", "product_class": ["x"], "pipeline_profile_id": {},
                                     "pipeline_role_bindings": {"entity_roles": {7: {}, "": {}, "r": "x",
                                                                                "s": {"product_id": 3}}},
                                     "claims": [{"claim_ref": "c", "custodian_role": {"a": 1}}, "x"]}]}],
               "pops": [{"pop_id": "a", "own_funds": "x", "product_links": {"product_id": "p"},
                         "channel_links": [{"product_id": []}]}]},
     "pipeline": {"pipeline_profiles": [7, {"pipeline_profile_id": "q",
                                            "transaction_intents": [{"intent_id": "i", "destinations": "x"},
                                                                    {"intent_id": "j", "destinations": [3, {}]}],
                                            "fee_sequences": [{"sequence_id": 3, "fees": [{"fee_id": []}]}],
                                            "settlement_demand_sequences": "x",
                                            "value_container_construction": [{"container_ref": "c",
                                                                              "path_pattern": 5}],
                                            "ledger_construction": [{"ledger_ref": None}]}]},
     "calendars": {"calendar_id": "c"}, "regions": [{"region_id": 3}, {"region_id": "r", "label": 9}]},
], ids=lambda d: type(d).__name__)
def test_reference_index_of_a_draft_that_is_not_a_world(draft, caplog):
    with caplog.at_level(logging.WARNING, logger=catalog_refs.logger.name):
        index = catalog_refs.reference_index(draft)
    assert set(index) == set(registry.REF_KINDS) | {catalog_refs.CONTEXT_ROLE}
    assert caplog.records == []
    # The context references do not come from the draft.
    assert [e["id"] for e in index[catalog_refs.CONTEXT_ROLE]][:4] == [
        "ctx.instrument", "ctx.upstream", "ctx.origin", "ctx.pop"]


def test_reference_index_keeps_what_can_be_read_beside_what_cannot():
    index = catalog_refs.reference_index({
        "world": {"vendor_agents": [{"vendor_id": "v", "products": [
            {"product_id": 7}, {"product_id": "p", "pipeline_profile_id": "q",
                                "pipeline_role_bindings": {"entity_roles": {"r": {"product_id": "p"}, 3: {}}}}]}],
            "pops": "x"},
        "pipeline": {"pipeline_profiles": [{"pipeline_profile_id": "q", "value_container_construction": [
            {"container_ref": "c", "path_pattern": "[{ctx.holder}]"}, {"container_ref": "k"}]}]},
    })
    assert [e["id"] for e in index["product"]] == ["p"]
    assert [(e["id"], e["product"], e["profile"]) for e in index["role"]] == [("r", "p", "q")]
    assert [(e["id"], e["context_scoped"], e["product"]) for e in index["container"]] == [
        ("c", True, ["p"]), ("k", False, ["p"])]
    assert index["pop"] == [] and index["claim"] == []


# --------------------------------------------------- the service publishes both


def test_the_catalog_route_publishes_the_annotations_and_the_index():
    client = TestClient(app)
    state = client.post("/session/open", json={"yaml_text": DEFAULT_WORLD.read_text(encoding="utf-8")}).json()
    try:
        body = client.get(f"/session/{state['session_id']}/operations").json()
        published = {e["name"]: e for e in body["operations"] + body["kits"]}
        # The route gives the catalog as the registry declares it, unchanged.
        assert published == {e["name"]: e for e in registry.catalog()}
        for spec in registry.all_specs():
            assert published[spec.name]["arguments"]["properties"] == spec.params
        assert published["set_role_binding"]["arguments"]["properties"]["selector"]["x-shape"] == "role_selector"
        assert published["bind_pipeline_profile"]["arguments"]["x-choice"] == [{
            "options": [{"label": "bind", "keys": ["pipeline_profile_id"]},
                        {"label": "remove", "keys": ["unbind"]}],
            "required": True}]
        assert body["helpers"]["references"] == catalog_refs.reference_index(world(DEFAULT_WORLD))
        # With no session the index is that of an empty draft.
        blank = client.get("/operations").json()["helpers"]["references"]
        assert blank == catalog_refs.reference_index({})
    finally:
        store.close(state["session_id"], on_dirty="discard")


# ----------------------------------------------------- the argument check itself


def _spec(params: dict[str, Any], **more: Any) -> registry.OperationSpec:
    return registry.OperationSpec(
        name="probe", group="document", summary="", params=params, required=(), companions=(),
        codes=(), handler=lambda ctx, args: None, **more)


def test_a_map_with_authored_keys_checks_every_value():
    row = {"type": "object", "properties": {"n": registry.NUMBER}, "required": ["n"],
           "additionalProperties": False}
    spec = _spec({"table": registry.mapping_of(row, fixed={"default": row})})
    assert registry.check_arguments(spec, {"table": {"default": {"n": 1}, "a": {"n": 2}, "b": None}}) == {
        "table": {"default": {"n": 1}, "a": {"n": 2}}}
    for table, reason in (({"a": 3}, "invalid_argument"), ({"a": {}}, "invalid_argument"),
                          ({"a": {"n": 1, "m": 2}}, "unknown_argument"),
                          ({"default": {"m": 2}}, "invalid_argument")):
        with pytest.raises(OperationError) as caught:
            registry.check_arguments(spec, {"table": table})
        assert caught.value.reason == reason, table
        assert caught.value.details["argument"] == "table"
    # A map of plain values, and keys the author names freely.
    spec = _spec({"names": registry.mapping_of(registry.STRING)})
    assert registry.check_arguments(spec, {"names": {"a": "x", "b c": "y"}}) == {"names": {"a": "x", "b c": "y"}}
    with pytest.raises(OperationError):
        registry.check_arguments(spec, {"names": {"a": 1}})


def test_annotations_are_published_and_not_checked():
    """A form annotation never refuses a value: the operation does that."""
    spec = _spec({
        "vendor_id": registry.ref("vendor", "v", of="product_id"),
        "product_id": registry.ref("product", "p", classes=["SinkProduct"], vendor="vendor_id"),
        "new": registry.new_id("product", "n"),
        "late": registry.required_when(registry.when(registry.STRING, kind="a"), kind="a"),
        "kind": registry.enum(("a", "b")),
        "amount": registry.money_fact(registry.NUMBER, "Custodian cash"),
        "receipt": registry.money_fact(registry.NUMBER, "Path-sink or rail vault", condition="with a fee"),
        "read": registry.from_document(registry.STRING, "read from the draft"),
        "open": registry.open_shape("anything"),
    }, choices=(registry.choice(registry.option("a", "vendor_id"), registry.option("b", "new"), required=True),))
    given = {"vendor_id": "no such vendor", "product_id": "nor product", "new": "x", "kind": "b",
             "late": "given though kind is b", "open": {"any": [1, {"thing": None}]}}
    assert registry.check_arguments(spec, given) == {**given, "open": {"any": [1, {}]}}
    assert registry.check_arguments(spec, {}) == {}
    schema = spec.input_schema()
    assert schema["x-choice"] == [{"options": [{"label": "a", "keys": ["vendor_id"]},
                                               {"label": "b", "keys": ["new"]}], "required": True}]
    assert schema["properties"]["amount"]["x-money-fact"] == {"amount": "Custodian cash", "required": "always"}
    assert schema["properties"]["receipt"]["x-money-fact"] == {
        "amount": "Path-sink or rail vault", "required": "conditional", "condition": "with a fee"}
    assert schema["properties"]["late"]["x-when"] == {"kind": ["a"]}
    assert schema["properties"]["late"]["x-required"] == {"kind": ["a"]}
    assert schema["properties"]["read"]["x-from-document"] == "read from the draft"
    assert schema["properties"]["open"] == {"type": "object", "description": "anything", "x-open-shape": True}
    assert schema["properties"]["product_id"]["x-ref"] == {
        "kind": "product", "classes": ["SinkProduct"], "vendor": "vendor_id"}


def test_the_helpers_refuse_what_the_vocabulary_does_not_have():
    with pytest.raises(ValueError):
        registry.ref("merchant")
    with pytest.raises(ValueError):
        registry.ref("product", sibling="vendor_id")
    with pytest.raises(ValueError):
        registry.new_id("merchant")
    with pytest.raises(ValueError):
        registry.operation("probe_choice", group="document", summary="", params={"a": registry.STRING},
                           choices=(registry.choice(registry.option("a", "a"), registry.option("b", "b")),))
    assert registry.get_spec("probe_choice") is None


def test_a_role_selector_is_checked_as_before():
    spec = _spec({"selector": registry.role_selector()})
    for selector in ({"agent_id": "v"}, {"product_id": "p"}, {"agent_id": "v", "product_id": "p"},
                     {"local": True}):
        assert registry.check_arguments(spec, {"selector": selector}) == {"selector": selector}
    with pytest.raises(OperationError) as caught:
        registry.check_arguments(spec, {"selector": {"vendor_id": "v"}})
    assert caught.value.reason == "unknown_argument"
    with pytest.raises(OperationError) as caught:
        registry.check_arguments(spec, {"selector": {"local": "yes"}})
    assert caught.value.reason == "invalid_argument"
