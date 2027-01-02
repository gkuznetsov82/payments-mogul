"""The operation catalog publishes what a generated form needs (spec 97
§Editor UI, ADR-0012 decision 26, criterion 27).

A form is generated from `GET /session/{id}/operations` alone: the argument
schemas of the catalog and `helpers.references`. These tests walk every
argument of every operation and of every kit, at every depth, with no
operation left out, and hold the catalog to that:

- no argument is a bare object, a bare array or an untyped value, except the
  one value whose shape chapter 40 leaves open (`fees[].filter`);
- every form annotation (`x-...`) is one of the documented vocabulary and
  names arguments and reference kinds that exist;
- an argument that names an entity of the draft says which kind, and an
  argument that creates one says so;
- a field an operation refuses a call for lacking is marked required;
- `reference_index` has the entries each kind of picker offers, for the
  shipped worlds, and never fails on a malformed draft;
- criterion 37 (ADR-0012 decision 38): on the default world the
  issuer-profile picker omits a profile that does not post on
  `customer_funds`, the funding-rail picker omits a product whose profile
  does not declare `Load`, and every custodian-role picker offers only the
  roles that resolve to a `CustodianProduct`; a typed id is still taken.

`control_of`, `resolve`, `condition_holds` and `offered` below are the
reference reading of the vocabulary: which control a schema takes, which
argument a name in an annotation means, when a condition holds and which
entries a picker offers.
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
SPEC_97 = ROOT / "docs" / "spec" / "97-world-builder-editor.md"
DEFAULT_WORLD = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
FIXTURE_WORLD = ROOT / "tests" / "fixtures" / "v3_pipeline_full.yaml"
FOUNDATIONS_WORLD = ROOT / "configs" / "prototype_v2_foundations_example.yaml"
SHIPPED_WORLDS = (DEFAULT_WORLD, FIXTURE_WORLD)

PRODUCT_CLASSES = set(INSTRUMENT_PRODUCT_CLASSES) | set(SINK_PRODUCT_CLASSES) | {CUSTODIAN_PRODUCT_CLASS}

#: The only values a form edits as raw JSON: chapter 40 leaves their shape open.
OPEN_SHAPES = {("add_fee", "filter"), ("update_fee", "filter")}

#: Every form annotation of the catalog.
VOCABULARY = {
    "x-ref", "x-new-id", "x-choice", "x-shape", "x-when", "x-required", "x-any-of",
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


def _is_text(schema: dict[str, Any]) -> bool:
    """Text a document may hold as a number: a string, or an integer."""
    return schema.get("anyOf") == [{"type": "string"}, {"type": "integer"}]


def control_of(schema: dict[str, Any]) -> str:
    """The control a generated form gives a schema. `?` is a schema a form
    cannot give a control: a bare object, a bare array or an untyped value."""
    if schema.get("x-open-shape") is True:
        return "json"
    if "anyOf" in schema:
        if schema.get("x-shape") == "money" and _is_money(schema):
            return "money"
        return "text" if schema.get("x-shape") == "text" and _is_text(schema) else "?"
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
    assert bare_shapes() == []


def test_the_open_shape_is_fees_filter_and_nothing_else():
    marked = {(n.operation, n.path) for n in catalog_nodes() if "x-open-shape" in n.schema}
    assert marked == OPEN_SHAPES
    for node in catalog_nodes():
        if "x-open-shape" in node.schema:
            assert node.schema["x-open-shape"] is True and node.schema["type"] == "object"


def undescribed_fields() -> list[tuple[str, str]]:
    """Every schema a form gives a control says what it is: an argument, a
    field of a group, a row of a list, a value and a key of a map. The two
    that have no control of their own need no text: a form of an `anyOf`, and
    the enum item of a multi-select (the list is the control)."""
    found = []
    for node in catalog_nodes():
        if node.part == "form":
            continue
        if node.part == "item" and node.schema.get("type") == "string" and "enum" in node.schema:
            continue
        description = node.schema.get("description")
        if not (isinstance(description, str) and description.strip()):
            found.append((node.operation, node.path))
    return found


def test_every_schema_has_one_type_and_every_field_is_described():
    """A union of types has no control. Every field, at every depth, says
    what it is: the form shows that text beside the label."""
    untyped = []
    for node in catalog_nodes():
        if "anyOf" in node.schema or node.part == "form":
            continue
        if not isinstance(node.schema.get("type"), str):
            untyped.append((node.operation, node.path))
    assert untyped == []
    assert undescribed_fields() == []


# --------------------------------------------------------- the annotation keys


def test_only_the_documented_annotations_are_used():
    used = set()
    for node in catalog_nodes():
        used |= {key for key in node.schema if key.startswith("x-")}
    for entry in registry.catalog():
        used |= {key for key in entry["arguments"] if key.startswith("x-")}
    assert used <= VOCABULARY, sorted(used - VOCABULARY)


def reference_problems() -> list[tuple[tuple[str, str], str]]:
    """What is wrong with the `x-ref` marks of the catalog: `((operation,
    path), why)`. A mark names a kind the index publishes, arguments that
    resolve by the lookup rule, and entry fields the kind has."""
    index = catalog_refs.reference_index(world(DEFAULT_WORLD))
    published = set(catalog_refs.reference_index({}))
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
        kind = mark.get("kind") if isinstance(mark, dict) else None
        if kind not in registry.REF_KINDS or kind not in published:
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
    return problems


def test_reference_marks_name_documented_kinds_and_arguments_that_exist():
    """Every `x-ref`, in every operation and kit: its kind is one the index
    publishes, and each scope, `keys_of` and `of` names an argument of the
    call by the lookup rule."""
    assert reference_problems() == []


def test_new_id_marks_name_a_kind():
    for node in catalog_nodes():
        if "x-new-id" in node.schema:
            assert node.schema["x-new-id"] in registry.REF_KINDS, (node.operation, node.path)
            assert node.schema.get("type") == "string" and "x-ref" not in node.schema, (
                node.operation, node.path)


def _condition_problems(frames: tuple[dict[str, Any], ...], condition: Any) -> list[str]:
    """What is wrong with one condition (of `x-when`, `x-required`, or the
    `when` of an `x-any-of` entry): each name is an argument a form can read
    in the same call, with values that argument can take, or `true` / `false`
    for "holds any value" / "holds none"."""
    if not isinstance(condition, dict) or not condition:
        return ["a condition is a non-empty mapping"]
    problems = []
    for name, values in condition.items():
        target = resolve(frames, name)
        if target is None:
            problems.append(f"no argument '{name}'")
        elif isinstance(values, bool):
            continue
        elif not isinstance(values, list) or not values:
            problems.append(f"'{name}' lists no value")
        elif "enum" in target and not set(values) <= set(target["enum"]):
            problems.append(f"'{name}' cannot be {values}")
        elif target.get("type") == "boolean" and not all(isinstance(v, bool) for v in values):
            problems.append(f"'{name}' is true or false")
    return problems


def _any_of_marks() -> Iterator[tuple[tuple[str, str], dict[str, Any], tuple[dict[str, Any], ...]]]:
    """Every `x-any-of` entry with the frames of the object it sits on."""
    for entry in registry.catalog():
        frames = (entry["arguments"]["properties"],)
        for one in entry["arguments"].get("x-any-of", ()):
            yield (entry["name"], ""), one, frames
    for node in catalog_nodes():
        for one in node.schema.get("x-any-of", ()):
            yield (node.operation, node.path), one, node.frames + (node.schema.get("properties") or {},)


def test_conditions_name_arguments_and_values_they_can_hold():
    """`x-when`, a conditional `x-required` and the `when` of an `x-any-of`
    name arguments of the same call, by the lookup rule."""
    problems = []
    for node in catalog_nodes():
        for key in ("x-when", "x-required"):
            condition = node.schema.get(key)
            if condition is None or (key == "x-required" and condition is True):
                continue
            problems += [((node.operation, node.path, key), why)
                         for why in _condition_problems(node.frames, condition)]
    for where, one, frames in _any_of_marks():
        if "when" in one:
            problems += [(where + ("x-any-of",), why) for why in _condition_problems(frames, one["when"])]
    assert problems == []


def test_at_least_one_of_marks_name_keys_of_the_object_they_sit_on():
    seen = 0
    for where, one, frames in _any_of_marks():
        seen += 1
        assert set(one) <= {"keys", "text", "when"}, where
        assert isinstance(one["text"], str) and one["text"].strip(), where
        assert len(one["keys"]) >= 2 and len(set(one["keys"])) == len(one["keys"]), where
        assert set(one["keys"]) <= set(frames[-1]), where
    assert seen > 0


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


def money_fact_rows() -> list[str]:
    """The row names of the table of spec 97 §Money facts the editor must be
    able to name (its first column)."""
    lines = SPEC_97.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines)
                 if line.startswith("###") and "Money facts the editor must be able to name" in line)
    rows: list[str] = []
    for line in lines[start + 1:]:
        if line.startswith("#"):
            break
        if line.startswith("|"):
            rows.append(line.strip().strip("|").split("|")[0].strip())
    # The header and the rule under it are not amounts.
    return [row for row in rows[2:] if row]


def test_the_money_fact_rows_are_read_from_the_spec():
    rows = money_fact_rows()
    assert len(rows) == len(set(rows)) >= 10
    assert {"Pop bank claim", "Custodian cash", "Scheme settlement container"} <= set(rows)


def money_fact_problems() -> list[tuple[str, str]]:
    """The `x-money-fact` marks that are not well formed or do not name a row
    of the spec's table."""
    rows = set(money_fact_rows())
    found = []
    for node in catalog_nodes():
        fact = node.schema.get("x-money-fact")
        if fact is None:
            continue
        well_formed = (
            isinstance(fact, dict) and set(fact) <= {"amount", "required", "condition"}
            and fact.get("required") in ("always", "conditional")
            and ("condition" in fact) == (fact.get("required") == "conditional")
            and (fact.get("required") == "always" or (isinstance(fact["condition"], str) and fact["condition"])))
        if not well_formed or fact.get("amount") not in rows:
            found.append((node.operation, node.path))
    return found


def test_shapes_and_money_fact_marks_are_well_formed():
    for node in catalog_nodes():
        where = (node.operation, node.path)
        if "x-shape" in node.schema:
            assert node.schema["x-shape"] in registry.SHAPES, where
        if node.schema.get("x-shape") == "money":
            assert _is_money(node.schema), where
        if node.schema.get("x-shape") == "text":
            assert _is_text(node.schema), where
        if node.schema.get("x-shape") == "role_selector":
            assert set(node.schema["properties"]) == {"agent_id", "product_id", "local"}, where
            assert node.schema["x-choice"][0]["required"] is True, where
        if "anyOf" in node.schema:
            assert node.schema.get("x-shape") in ("money", "text"), where
        if "x-from-document" in node.schema:
            assert isinstance(node.schema["x-from-document"], str) and node.schema["x-from-document"], where
    # Every money fact a kit requires is a row of the table of spec 97.
    assert money_fact_problems() == []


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
    found = {(n.operation, n.path) for n in unmarked_id_arguments()}
    assert found == set(PLAIN_TEXT), (sorted(found - set(PLAIN_TEXT)), sorted(set(PLAIN_TEXT) - found))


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
    # mcc is text, whichever form the document holds it in.
    assert vendor["product.coding_table.default.mcc"] == "text" == vendor["product.coding_table.*.mcc"]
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
    with_balance = {"product_class": list(INSTRUMENT_PRODUCT_CLASSES), "balance_container_ref": True}
    for name in ("claims", "settlement_claim_ref", "fee_claim_ref"):
        assert product["properties"][name]["x-required"] == with_balance, name
    for role in ("funding_rail_product", "correspondent_product"):
        fixed = product["properties"]["entity_roles"]["properties"][role]
        assert fixed["x-required"] == with_balance == fixed["x-when"], role
        assert fixed["x-shape"] == "role_selector"
    assert _argument("create_pop", "own_funds.cash_share")["x-required"] == {"custodian_product": True}


# --------------------------------------------------------- the reference index


def is_empty(value: Any) -> bool:
    """Whether an argument holds no value: not given, an empty string, or a
    list, group or map none of whose members holds one. `False` and `0` are
    values."""
    if value is None or (isinstance(value, str) and value == ""):
        return True
    if isinstance(value, dict):
        return all(is_empty(sub) for sub in value.values())
    if isinstance(value, (list, tuple)):
        return all(is_empty(sub) for sub in value)
    return False


def value_of(scopes: list[tuple[dict[str, Any], dict[str, Any]]], name: str) -> Any:
    """The value of the argument a name in an annotation means. `scopes` are
    `(properties, values)` of each enclosing object, outermost first: the name
    is looked up where `resolve` finds it."""
    head, *rest = name.split(".")
    for properties, values in reversed(scopes):
        if head in properties:
            value = values.get(head) if isinstance(values, dict) else None
            for key in rest:
                value = value.get(key) if isinstance(value, dict) else None
            return value
    return None


def condition_holds(condition: Any, scopes: list[tuple[dict[str, Any], dict[str, Any]]]) -> bool:
    """Whether a condition holds for the values a form holds: every named
    argument has one of the listed values, or (`true` / `false`) holds any
    value / none. A missing value does not satisfy a list."""
    if condition is True:
        return True
    for name, wanted in condition.items():
        value = value_of(scopes, name)
        if isinstance(wanted, bool):
            if is_empty(value) == wanted:
                return False
        elif is_empty(value) or value not in wanted:
            return False
    return True


def offered(index: dict[str, list[dict[str, Any]]], mark: dict[str, Any],
            values: dict[str, Any], typed_keys: tuple[str, ...] = ()) -> list[str]:
    """The ids a picker offers for an `x-ref` mark, given the values of the
    arguments its scope names (scope key -> value) and the keys the author
    has typed in the map `keys_of` names.

    A scope with no value does not filter. On a mark with `keys_of` it drops
    every entry instead: the argument names a role of a product the call
    creates, so nothing of the draft is offered before its id is typed."""
    out: list[str] = []
    scopes = [scope for scope in registry.REF_SCOPES if scope in mark]
    unscoped = [scope for scope in scopes if values.get(scope) in (None, "")]
    entries = [] if ("keys_of" in mark and unscoped) else index[mark["kind"]]
    for entry in entries:
        if "classes" in mark and entry.get("product_class") not in mark["classes"]:
            continue
        if any(entry.get(field) != value for field, value in mark.get("where", {}).items()):
            continue
        kept = True
        for scope in scopes:
            value = values.get(scope)
            if scope in unscoped:
                continue
            held = entry.get(scope)
            kept = kept and (value in held if isinstance(held, list) else held == value)
        if kept and entry["id"] not in out:
            out.append(entry["id"])
    if mark.get("context"):
        out += [entry["id"] for entry in index[catalog_refs.CONTEXT_ROLE]]
    out += list(mark.get("also", []))
    if "keys_of" in mark:
        out += [key for key in typed_keys if key not in out]
    return out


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
    # A rule is named by its trigger and found by its position.
    for kind, list_key in (("posting_rule", "posting_rules"), ("asset_transfer", "asset_transfer_rules")):
        profiles = {p["pipeline_profile_id"]: p for p in world(path)["pipeline"]["pipeline_profiles"]}
        for entry in index[kind]:
            rules = profiles[entry["profile"]][list_key]
            assert rules[entry["index"]]["trigger_id"] == entry["id"], (kind, entry)
            same = [i for i, rule in enumerate(rules) if rule["trigger_id"] == entry["id"]]
            assert same[entry["occurrence"]] == entry["index"] and entry["count"] == len(same), (kind, entry)
        assert len(index[kind]) == sum(len(p.get(list_key) or []) for p in profiles.values())


def test_calendars_and_regions_are_indexed_where_a_world_authors_them():
    index = catalog_refs.reference_index(world(FOUNDATIONS_WORLD))
    assert index["calendar"] and index["region"]
    assert {entry["calendar"] for entry in index["region"]} <= {entry["id"] for entry in index["calendar"]}


def test_every_reference_of_the_catalog_offers_entries_on_a_shipped_world():
    """Each `x-ref` of the catalog, read with no scope value, offers entries
    of a shipped world. A role of a product the call creates offers the keys
    typed in its `entity_roles`, and nothing of the draft."""
    indexes = [catalog_refs.reference_index(world(path))
               for path in SHIPPED_WORLDS + (FOUNDATIONS_WORLD,)]
    nothing = []
    for node in catalog_nodes():
        mark = node.schema.get("x-ref")
        if mark is None or not isinstance(mark, dict) or mark.get("kind") not in registry.REF_KINDS:
            continue
        if "keys_of" in mark and set(mark) & set(registry.REF_SCOPES):
            if any(offered(index, mark, {}) for index in indexes) or offered(
                    indexes[0], mark, {}, typed_keys=("a_role",)) != ["a_role"]:
                nothing.append((node.operation, node.path))
        elif not any(offered(index, mark, {}) for index in indexes):
            nothing.append((node.operation, node.path))
    assert nothing == []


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


# ------------------------------------- stage-2 vocabulary: text, conditions, any-of


def test_text_that_may_arrive_as_a_number_is_taken_in_both_forms():
    """An `mcc` a document holds unquoted is an integer: the argument check
    takes it as it is, and still refuses a value that is neither."""
    spec = _spec({"code": registry.text("a code")})
    assert spec.params["code"] == {
        "anyOf": [{"type": "string"}, {"type": "integer"}], "x-shape": "text", "description": "a code"}
    for value in ("5411", 5411, "0000", 0):
        assert registry.check_arguments(spec, {"code": value}) == {"code": value}
    for value in (54.11, True, ["5411"], {"mcc": "5411"}):
        with pytest.raises(OperationError) as caught:
            registry.check_arguments(spec, {"code": value})
        assert caught.value.reason == "invalid_argument", value
    # Every coding table of the catalog takes its mcc that way.
    tables = [n for n in catalog_nodes() if n.name == "mcc" and n.part == "argument"]
    assert {n.operation for n in tables} >= {"create_product", "create_vendor", "update_product"}
    assert [(n.operation, n.path) for n in tables if control_of(n.schema) != "text"] == []


def test_a_condition_may_ask_that_an_argument_holds_any_value():
    schema = registry.required_when(
        registry.when(registry.STRING, kind="a", flag=True), other=registry.GIVEN, none=registry.NOT_GIVEN)
    assert schema["x-when"] == {"kind": ["a"], "flag": [True]}
    assert schema["x-required"] == {"other": True, "none": False}
    properties = {"kind": {}, "flag": {}, "other": {}, "none": {}, "group": {"properties": {"inner": {}}}}

    def holds(condition, **values):
        return condition_holds(condition, [(properties, values)])

    assert holds({"other": True}, other="x") and holds({"other": True}, other=0) and holds(
        {"other": True}, other=False)
    for empty in (None, "", [], {}, {"a": None}, {"a": {"b": ""}}, [None, ""]):
        assert not holds({"other": True}, other=empty), empty
        assert holds({"other": False}, other=empty), empty
    assert holds({"kind": ["a", "b"]}, kind="b") and not holds({"kind": ["a"]}, kind="b")
    assert not holds({"kind": ["a"]}) and holds({"flag": [True]}, flag=True) and not holds({"flag": [True]})
    assert holds({"kind": ["a"], "other": True}, kind="a", other="x")
    assert not holds({"kind": ["a"], "other": True}, kind="a")
    # A dotted name descends from the argument it starts with; a name is
    # looked up in the innermost object that declares it.
    assert holds({"group.inner": True}, group={"inner": 1}) and not holds({"group.inner": True}, group={})
    inner = ({"kind": {}}, {"kind": "a"})
    assert condition_holds({"kind": ["a"], "other": True}, [(properties, {"kind": "b", "other": 1}), inner])


def test_at_least_one_of_is_published_on_the_object_it_is_about():
    one = registry.any_of("a", "b", text="give a or b", when={"kind": "x", "c": registry.GIVEN})
    assert one == {"keys": ["a", "b"], "text": "give a or b", "when": {"kind": ["x"], "c": True}}
    spec = _spec({"a": registry.STRING, "b": registry.STRING}, any_of=(registry.any_of("a", "b", text="one"),))
    assert spec.input_schema()["x-any-of"] == [{"keys": ["a", "b"], "text": "one"}]
    # A hint: a call that gives neither is not refused by the argument check.
    assert registry.check_arguments(spec, {}) == {}
    with pytest.raises(ValueError):
        registry.operation("probe_any_of", group="document", summary="", params={"a": registry.STRING},
                           any_of=(registry.any_of("a", "b", text="one"),))
    assert registry.get_spec("probe_any_of") is None
    published = {e["name"]: e["arguments"] for e in registry.catalog()}
    drivers = {"keys": ["count_cost", "amount_percentage", "formula_ref"],
               "text": "The contract needs at least one amount driver"}
    assert published["add_fee"]["x-any-of"] == [drivers] == published["add_settlement_demand"]["x-any-of"]
    penalty = published["add_non_payment_step"]["x-any-of"]
    assert penalty[0]["keys"] == ["amount_percentage", "fixed_amount"]
    assert penalty[0]["when"] == {"event_type": ["penalty"]}
    assert _argument("add_fee", "non_payment_sequence[]")["x-any-of"] == penalty


# ------------------------------------------- what an operation refuses is marked


def _field(operation: str, path: str, args: dict[str, Any]) -> tuple[
        dict[str, Any], dict[str, Any], list[tuple[dict[str, Any], dict[str, Any]]]]:
    """A field of an operation, by a dotted path of property names: its
    schema, the object schema that holds it, and the `(properties, values)`
    of each enclosing object for the submitted arguments."""
    parent = registry.get_spec(operation).input_schema()
    values: Any = args
    scopes = [(parent["properties"], values)]
    names = path.split(".")
    for name in names[:-1]:
        parent = parent["properties"][name]
        values = values.get(name) if isinstance(values, dict) else None
        scopes.append((parent.get("properties") or {}, values if isinstance(values, dict) else {}))
    return parent["properties"][names[-1]], parent, scopes


def required_mark(operation: str, path: str, args: dict[str, Any]) -> Optional[str]:
    """How the catalog marks a field as required for these arguments:
    `required`, `x-required` (its condition holds) or `x-any-of` (the field
    is one of a group that applies), else None."""
    schema, parent, scopes = _field(operation, path, args)
    name = path.split(".")[-1]
    if name in parent.get("required", ()):
        return "required"
    mark = schema.get("x-required")
    if mark is not None and condition_holds(mark, scopes):
        return "x-required"
    for one in parent.get("x-any-of", ()):
        if name in one["keys"] and ("when" not in one or condition_holds(one["when"], scopes)):
            return "x-any-of"
    return None


def _refusal_cases() -> list[tuple[str, str, dict[str, Any], dict[str, str]]]:
    """Calls on the default world that an operation refuses for a field the
    call lacks: `(label, operation, arguments, refusal field -> argument path
    and the mark expected there)`. Ids are read from the world."""
    doc = world(DEFAULT_WORLD)
    vendors = doc["world"]["vendor_agents"]
    issuer, instrument = next((v, p) for v in vendors for p in v["products"] if p.get("balance_container_ref"))
    custodian = next(p for v in vendors for p in v["products"] if p["product_class"] == CUSTODIAN_PRODUCT_CLASS)
    profiles = {p["pipeline_profile_id"]: p for p in doc["pipeline"]["pipeline_profiles"]}
    issuer_profile_id = instrument["pipeline_profile_id"]
    issuer_profile = profiles[issuer_profile_id]
    ledgers = [row["ledger_ref"] for row in issuer_profile["ledger_construction"]]
    containers = [row["container_ref"] for row in issuer_profile["value_container_construction"]]
    intent_id = issuer_profile["transaction_intents"][0]["intent_id"]
    fee_sequence = issuer_profile["fee_sequences"][0]
    fee = fee_sequence["fees"][0]
    demand_sequence = issuer_profile["settlement_demand_sequences"][0]
    demand = demand_sequence["settlement_demands"][0]
    plus_x = "next_day_plus_x"
    in_profile = {"pipeline_profile_id": issuer_profile_id}

    def product(product_class: str, **more: Any) -> dict[str, Any]:
        return {"product_id": "zz_product", "product_label": "Z", "product_class": product_class, **more}

    with_balance = product(
        "RetailPayment-Card-Prepaid", pipeline_profile_id=issuer_profile_id,
        balance_container_ref=instrument["balance_container_ref"])
    balance_fields = {
        "pipeline_role_bindings.entity_roles.funding_rail_product": "entity_roles.funding_rail_product",
        "pipeline_role_bindings.entity_roles.correspondent_product": "entity_roles.correspondent_product",
        "claims": "claims", "settlement_claim_ref": "settlement_claim_ref", "fee_claim_ref": "fee_claim_ref",
    }
    pop = {
        "pop_id": "zz_pop", "pop_label": "Z", "pop_count": 10, "daily_onboard": 0.1, "daily_active": 0.5,
        "daily_transact_amount": 1, "refund_to_purchase_ratio": 0,
        "spending_needs": [{"geography": "domestic", "category": "x", "presence": "in_person",
                            "share": 1, "avg_ticket": 10}],
        "own_funds": {"opening_amount": 1, "daily_income": 1,
                      "custodian_product": {"product_id": custodian["product_id"]}},
    }
    new_fee = {**in_profile, "sequence_id": fee_sequence["sequence_id"], "fee_id": "zz_fee",
               "beneficiary_role": fee["beneficiary_role"], "settlement_value_date_policy": "same_day"}
    new_demand = {**in_profile, "sequence_id": demand_sequence["sequence_id"],
                  "settlement_demand_id": "zz_demand", "creditor_role": demand["creditor_role"],
                  "debtor_role": demand["debtor_role"], "invoice_issue_date_policy": "same_day",
                  "payment_due_date_policy": "same_day"}
    drivers = {name: name for name in ("count_cost", "amount_percentage", "formula_ref")}
    step = {**in_profile, "fee_id": fee["fee_id"], "event_type": "penalty", "date_policy": "same_day",
            "text": "late"}
    penalty = {**step, "penalty_fee_id": "zz_penalty"}
    vendor_id = {"vendor_id": issuer["vendor_id"]}
    return [
        ("sink without a profile", "create_product", {**vendor_id, **product("SinkProduct")},
         {"pipeline_profile_id": "pipeline_profile_id"}),
        ("generic without a profile", "create_product", {**vendor_id, **product("GenericProduct")},
         {"pipeline_profile_id": "pipeline_profile_id"}),
        ("custodian without a profile", "create_product", {**vendor_id, **product(CUSTODIAN_PRODUCT_CLASS)},
         {"pipeline_profile_id": "pipeline_profile_id"}),
        ("instrument with a balance container", "create_product", {**vendor_id, **with_balance}, balance_fields),
        ("first product with a balance container", "create_vendor",
         {"vendor_id": "zz_vendor", "vendor_label": "Z", "product": with_balance},
         {field: f"product.{path}" for field, path in balance_fields.items()}),
        ("channel with nothing", "create_product", {**vendor_id, **product("SinkChannelProduct")},
         {name: name for name in ("accepted_instrument_classes", "message_pattern", "served_needs",
                                  "coding_table")}),
        ("dual-message channel", "create_product",
         {**vendor_id, **product(
             "SinkChannelProduct", accepted_instrument_classes=["RetailPayment-Card-Prepaid"],
             message_pattern="dual_message", served_needs=[],
             coding_table={"groceries": {"mcc": 5411, "threeds_rate": 0.5}})},
         {"coding_table.default": "coding_table.default", "capture_delay_days": "capture_delay_days"}),
        ("banked Pop without a cash share", "create_pop", pop, {"cash_share": "own_funds.cash_share"}),
        ("posting rule on a plus_x policy", "add_posting_rule",
         {**in_profile, "trigger_id": intent_id, "source_ledger_ref": ledgers[0],
          "destination_ledger_ref": ledgers[1], "value_date_policy": plus_x},
         {"value_date_offset_days": "value_date_offset_days"}),
        ("asset transfer on a plus_x policy", "add_asset_transfer",
         {**in_profile, "trigger_id": intent_id, "source_container_ref": containers[0],
          "destination_container_ref": containers[1], "value_date_policy": plus_x},
         {"value_date_offset_days": "value_date_offset_days"}),
        ("destination on a plus_x policy", "add_destination",
         {**in_profile, "intent_id": intent_id, "destination_role": "ctx.instrument",
          "outgoing_intent_id": "Zz-Forwarded", "routing_completion_mode": "asynchronous",
          "value_date_policy": plus_x},
         {"value_date_offset_days": "value_date_offset_days"}),
        ("fee without a driver", "add_fee", new_fee, drivers),
        ("fee due on a plus_x policy", "add_fee",
         {**new_fee, "amount_percentage": 0.01, "payment_due_date_policy": plus_x},
         {"payment_due_date_offset_days": "payment_due_date_offset_days"}),
        ("fee settled on a plus_x policy", "add_fee",
         {**new_fee, "amount_percentage": 0.01, "settlement_value_date_policy": plus_x},
         {"settlement_value_date_offset_days": "settlement_value_date_offset_days"}),
        ("demand without a driver", "add_settlement_demand", new_demand, drivers),
        ("demand issued on a plus_x policy", "add_settlement_demand",
         {**new_demand, "amount_percentage": 1.0, "invoice_issue_date_policy": plus_x},
         {"invoice_issue_date_offset_days": "invoice_issue_date_offset_days"}),
        ("penalty without an id", "add_non_payment_step", step, {"penalty_fee_id": "penalty_fee_id"}),
        ("penalty without an amount", "add_non_payment_step", penalty,
         {"amount_percentage": "amount_percentage", "fixed_amount": "fixed_amount"}),
        ("recurring penalty without its recurrence", "add_non_payment_step",
         {**penalty, "amount_percentage": 0.1, "continue_while_unpaid": True},
         {"recurrence_date_policy": "recurrence_date_policy", "recurrence_anchor": "recurrence_anchor"}),
        ("step on a plus_x policy", "add_non_payment_step",
         {**step, "event_type": "warning", "date_policy": plus_x}, {"date_offset_days": "date_offset_days"}),
    ]


@pytest.mark.parametrize("case", _refusal_cases(), ids=lambda case: case[0])
def test_a_field_an_operation_refuses_a_call_for_lacking_is_marked_in_the_catalog(case):
    """Spec 97 §Editor UI: required fields are marked before the author
    submits. Each call is refused for fields it lacks; each such field
    carries a mark that applies to the arguments as they were submitted."""
    _, operation, args, fields = case
    with pytest.raises(OperationError) as caught:
        registry.run_batch(world(DEFAULT_WORLD), [{"op": operation, "args": args}])
    refusal = caught.value
    assert refusal.reason in ("missing_required_field", "missing_companion"), refusal.message
    assert sorted(refusal.details["missing"]) == sorted(fields), refusal.message
    for field, path in fields.items():
        assert required_mark(operation, path, args) in ("x-required", "x-any-of"), (field, path)


def test_an_update_marks_no_field_as_required_by_another_field_of_the_call():
    """What an entity already holds counts on an update (an offset, a driver,
    its class), so the operation refuses only what the result lacks: its
    top-level arguments carry no `x-required` and no at-least-one-of."""
    for entry in registry.catalog():
        name = entry["name"]
        if entry["kit"] or not (name.startswith("update_") or name.startswith("set_")):
            continue
        marked = [key for key, schema in entry["arguments"]["properties"].items() if "x-required" in schema]
        assert marked == [] and "x-any-of" not in entry["arguments"], name


# ------------------------------------ roles of a new product; rules and rows that exist


def test_a_role_of_a_product_the_call_creates_offers_only_the_keys_typed():
    index = catalog_refs.reference_index(world(DEFAULT_WORLD))
    assert index["role"]
    for operation, prefix in (("create_product", ""), ("create_vendor", "product.")):
        for path in ("default_product_role", "claims[].custodian_role",
                     "settlement_claim_ref.custodian_role", "fee_claim_ref.custodian_role"):
            node = next(n for n in catalog_nodes() if (n.operation, n.path) == (operation, prefix + path))
            mark = node.schema["x-ref"]
            wanted = {"kind": "role", "keys_of": "entity_roles", "product": "product_id"}
            if path.endswith("custodian_role"):
                # A custodian role is one that resolves to a custodian (decision 38).
                wanted["where"] = {"resolves_to_class": CUSTODIAN_PRODUCT_CLASS}
            assert mark == wanted
            # Both names are arguments of the product being created.
            assert resolve(node.frames, "entity_roles")["propertyNames"]["x-new-id"] == "role"
            assert resolve(node.frames, "product_id")["x-new-id"] == "product"
            # No role of the draft is offered, before or after the new id is typed.
            assert offered(index, mark, {}) == []
            assert offered(index, mark, {"product": "zz_new_product"}) == []
            assert offered(index, mark, {"product": "zz_new_product"},
                           typed_keys=("custodian", "self")) == ["custodian", "self"]


def test_pickers_of_an_existing_rule_or_row_offer_only_those():
    doc = world(DEFAULT_WORLD)
    index = catalog_refs.reference_index(doc)
    profiles = {p["pipeline_profile_id"]: p for p in doc["pipeline"]["pipeline_profiles"]}
    products = {p["product_id"]: p for v in doc["world"]["vendor_agents"] for p in v["products"]}

    # A rule is one of the addressed profile, of the kind the operation changes.
    for kind, list_key, operations in (
            ("posting_rule", "posting_rules", ("update_posting_rule", "delete_posting_rule")),
            ("asset_transfer", "asset_transfer_rules", ("update_asset_transfer", "delete_asset_transfer"))):
        for operation in operations:
            mark = _argument(operation, "trigger_id")["x-ref"]
            assert mark == {"kind": kind, "profile": "pipeline_profile_id"}
            for profile_id, profile in profiles.items():
                triggers = list(dict.fromkeys(rule["trigger_id"] for rule in profile.get(list_key) or []))
                assert offered(index, mark, {"profile": profile_id}) == triggers, (operation, profile_id)
    # A new trigger is still any trigger of the document.
    assert _argument("update_posting_rule", "new_trigger_id")["x-ref"] == {"kind": "trigger"}

    # An opening row to remove is one the product authors.
    mark = _argument("clear_container_opening", "container_ref")["x-ref"]
    assert mark == {"kind": "container", "where": {"has_opening": True},
                    "opening_products": "product_id", "product": "product_id"}
    opened = {pid: [row["container_ref"] for row in
                    (p.get("pipeline_role_bindings") or {}).get("value_container_balances") or []]
              for pid, p in products.items()}
    assert any(opened.values()) and not all(opened.values())
    for product_id, refs in opened.items():
        assert offered(index, mark, {"product": product_id, "opening_products": product_id}) == refs
    for entry in index["container"]:
        assert entry["has_opening"] == bool(entry["opening_products"])
        assert set(entry["opening_products"]) <= set(entry["product"])

    # A claim opening row to remove is one a custodian authors for the holder.
    mark = _argument("clear_deposit_opening", "claim_ref")["x-ref"]
    assert mark == {"kind": "claim", "where": {"has_opening": True}, "holder": "holder_id"}
    rows = [(row["holder_id"], row["claim_ref"]) for p in products.values()
            for row in p.get("deposit_opening_balances") or []]
    assert rows
    for holder in {holder for holder, _ in rows}:
        assert offered(index, mark, {"holder": holder}) == [c for h, c in rows if h == holder]
    assert {(e["holder"], e["id"]) for e in index["claim"] if e["has_opening"]} == set(rows)

    # A ledger map is added to a ledger that has none and changed where one is.
    fixture = world(FIXTURE_WORLD)
    fixture_index = catalog_refs.reference_index(fixture)
    for profile in fixture["pipeline"]["pipeline_profiles"]:
        mapped = [row["ledger_ref"] for row in profile.get("ledger_value_container_map") or []]
        ledgers = [row["ledger_ref"] for row in profile.get("ledger_construction") or []]
        scope = {"profile": profile["pipeline_profile_id"]}
        assert offered(fixture_index, _argument("update_ledger_map", "ledger_ref")["x-ref"], scope) == [
            ref for ref in ledgers if ref in mapped]
        assert offered(fixture_index, _argument("delete_ledger_map", "ledger_ref")["x-ref"], scope) == [
            ref for ref in ledgers if ref in mapped]
        assert offered(fixture_index, _argument("add_ledger_map", "ledger_ref")["x-ref"], scope) == [
            ref for ref in ledgers if ref not in mapped]
    assert any(entry["mapped"] for entry in fixture_index["ledger"])



# ------------------- criterion 37: pickers offer entries that can work (decision 38)

LOAD_ROOT = "Load"
CUSTOMER_FUNDS = "customer_funds"


def _default_parts() -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, tuple[str, dict[str, Any]]]]:
    doc = world(DEFAULT_WORLD)
    profiles = {p["pipeline_profile_id"]: p for p in doc["pipeline"]["pipeline_profiles"]}
    products = {p["product_id"]: (v["vendor_id"], p) for v in doc["world"]["vendor_agents"]
                for p in v["products"]}
    return doc, profiles, products


def _posts_on_customer_funds(profile: dict[str, Any]) -> bool:
    return any(CUSTOMER_FUNDS in (rule.get("source_ledger_ref"), rule.get("destination_ledger_ref"))
               for rule in profile.get("posting_rules") or [])


def _declares_load(profile: dict[str, Any]) -> bool:
    return any(intent["intent_id"] == LOAD_ROOT for intent in profile.get("transaction_intents") or [])


def test_c37_reference_entries_say_what_the_narrowed_pickers_ask_on_the_default_world():
    doc, profiles, products = _default_parts()
    index = catalog_refs.reference_index(doc)

    # Profiles: whether a posting rule debits or credits customer_funds.
    by_profile = {entry["id"]: entry for entry in index["profile"]}
    assert set(by_profile) == set(profiles)
    for profile_id, profile in profiles.items():
        assert by_profile[profile_id]["posts_customer_funds"] is _posts_on_customer_funds(profile), profile_id
    posting = {profile_id for profile_id, entry in by_profile.items() if entry["posts_customer_funds"]}
    issuer_profiles = {p["pipeline_profile_id"] for _, p in products.values() if p.get("balance_container_ref")}
    assert posting == issuer_profiles and 0 < len(posting) < len(profiles)

    # Products: whether the profile the product binds declares Load.
    by_product = {entry["id"]: entry for entry in index["product"]}
    assert set(by_product) == set(products)
    for product_id, (_, product) in products.items():
        declares = _declares_load(profiles[product["pipeline_profile_id"]])
        assert by_product[product_id]["declares_load"] is declares, product_id
    rails = {_role_product(p, "funding_rail_product") for _, p in products.values()
             if p.get("balance_container_ref")}
    declaring = {product_id for product_id, entry in by_product.items() if entry["declares_load"]}
    assert rails <= declaring and 0 < len(declaring) < len(products)
    # No instrument, channel, acquirer, scheme or processor declares Load.
    assert not declaring & {pid for pid, (_, p) in products.items()
                            if p["product_class"] in INSTRUMENT_PRODUCT_CLASSES
                            or p["product_class"] == "SinkChannelProduct"}

    # Roles: the class of the product the selector names by product_id.
    seen_custodian = 0
    for entry in index["role"]:
        _, product = products[entry["product"]]
        selector = product["pipeline_role_bindings"]["entity_roles"][entry["id"]]
        named = selector.get("product_id")
        if named is None:
            assert entry["resolves_to_class"] is None, entry
        else:
            assert entry["resolves_to_class"] == products[named][1]["product_class"], entry
            seen_custodian += entry["resolves_to_class"] == CUSTODIAN_PRODUCT_CLASS
    assert seen_custodian >= 2          # each issuer binds its correspondent


def _role_product(product: dict[str, Any], role: str) -> Optional[str]:
    return product["pipeline_role_bindings"]["entity_roles"].get(role, {}).get("product_id")


def test_c37_the_issuer_profile_picker_omits_a_profile_that_does_not_post_on_customer_funds():
    doc, profiles, _ = _default_parts()
    index = catalog_refs.reference_index(doc)
    mark = _argument("kit_four_party_card_path", "instrument_profile_id")["x-ref"]
    assert mark == {"kind": "profile", "where": {"posts_customer_funds": True}}
    offers = offered(index, mark, {})
    assert offers == [pid for pid, profile in profiles.items() if _posts_on_customer_funds(profile)]
    omitted = [pid for pid in profiles if pid not in offers]
    assert offers and omitted
    assert all(not _posts_on_customer_funds(profiles[pid]) for pid in omitted)


def test_c37_the_funding_rail_picker_omits_a_product_whose_profile_does_not_declare_load():
    doc, profiles, products = _default_parts()
    index = catalog_refs.reference_index(doc)
    node = next(n for n in catalog_nodes()
                if (n.operation, n.path) == ("kit_prepaid_issuer", "funding_rail_product"))
    # The argument is a {vendor_id, product_id} reference: the condition is on its product part.
    mark = node.schema["properties"]["product_id"]["x-ref"]
    assert mark["kind"] == "product" and mark["where"] == {"declares_load": True}
    offers = offered(index, mark, {})
    declaring = [pid for pid, (_, p) in products.items()
                 if _declares_load(profiles[p["pipeline_profile_id"]])]
    assert offers and set(offers) <= set(declaring)
    issuers = [p for _, p in products.values() if p.get("balance_container_ref")]
    assert {_role_product(p, "funding_rail_product") for p in issuers} <= set(offers)
    omitted = [pid for pid in products if pid not in offers]
    assert omitted and all(
        not _declares_load(profiles[products[pid][1]["pipeline_profile_id"]])
        or ("classes" in mark and products[pid][1]["product_class"] not in mark["classes"])
        for pid in omitted)
    # An instrument, a channel and a path sink are among those left out.
    assert {p["product_id"] for p in issuers} <= set(omitted)


@pytest.mark.parametrize("operation, prefix", [("create_product", ""), ("create_vendor", "product.")])
def test_c37_the_funding_rail_picker_of_a_new_instrument_omits_a_product_that_does_not_declare_load(
        operation, prefix):
    """Spec 97 §Companion fixes and criterion 37: "the funding-rail picker
    omits a product whose profile does not declare `Load`". The funding rail
    of a product `create_product` or `create_vendor` creates is a role
    selector: the condition sits on its product part, and on no other
    selector of the catalog."""
    doc, profiles, products = _default_parts()
    index = catalog_refs.reference_index(doc)
    node = next(n for n in catalog_nodes()
                if (n.operation, n.path) == (operation, prefix + "entity_roles.funding_rail_product"))
    assert node.schema["x-shape"] == "role_selector"
    mark = node.schema["properties"]["product_id"]["x-ref"]
    assert mark == {"kind": "product", "where": {"declares_load": True}}
    offers = offered(index, mark, {})
    assert offers == [pid for pid, (_, p) in products.items()
                      if _declares_load(profiles[p["pipeline_profile_id"]])]
    # The rails the shipped instruments bind are on offer; the instruments,
    # the channel and the path sinks are not.
    issuers = [p for _, p in products.values() if p.get("balance_container_ref")]
    assert {_role_product(p, "funding_rail_product") for p in issuers} <= set(offers)
    omitted = [pid for pid in products if pid not in offers]
    assert omitted and {p["product_id"] for p in issuers} <= set(omitted)
    # A role the author names, and the selector of set_role_binding, may
    # name any product: the role is not known to be a funding rail.
    for other in ((operation, prefix + "entity_roles.*"), ("set_role_binding", "selector")):
        selector = next(n for n in catalog_nodes()
                        if (n.operation, n.path) == other and n.schema.get("x-shape") == "role_selector")
        assert selector.schema["properties"]["product_id"]["x-ref"] == {"kind": "product"}


def _custodian_role_nodes() -> list[Node]:
    return [n for n in catalog_nodes()
            if n.part not in ("key", "form") and n.path.split(".")[-1] == "custodian_role"]


def test_c37_every_custodian_role_picker_offers_only_roles_that_resolve_to_a_custodian():
    doc, _, products = _default_parts()
    index = catalog_refs.reference_index(doc)
    nodes = _custodian_role_nodes()
    # Claims of a product, claim ends of a payment policy and of an asset
    # transfer, the claim a ledger maps to: primitives and kits alike.
    operations = {n.operation for n in nodes}
    assert {"set_product_claim", "clear_product_claim", "set_settlement_claim_ref", "set_fee_claim_ref",
            "create_product", "create_vendor", "add_payment_policy", "update_payment_policy",
            "add_asset_transfer", "update_asset_transfer", "add_ledger_map", "update_ledger_map",
            } <= operations
    custodians = {pid for pid, (_, p) in products.items() if p["product_class"] == CUSTODIAN_PRODUCT_CLASS}
    assert custodians
    for node in nodes:
        mark = node.schema.get("x-ref")
        assert mark is not None and mark["kind"] == "role", (node.operation, node.path)
        assert mark.get("where") == {"resolves_to_class": CUSTODIAN_PRODUCT_CLASS}, (node.operation, node.path)
        # A custodian role is a bound role, never a context reference (ADR-0008 decision 75).
        assert "context" not in mark, (node.operation, node.path)
        if "keys_of" in mark:
            # A role of a product the call creates: the keys typed in the same call.
            assert offered(index, mark, {"product": "zz_new"}, typed_keys=("bank",)) == ["bank"]
            continue
        for product_id, (_, product) in products.items():
            roles = product["pipeline_role_bindings"]["entity_roles"]
            scope = ({"product": product_id} if "product" in mark
                     else {"profile": product["pipeline_profile_id"]})
            offers = offered(index, mark, scope)
            resolving = {name for bound_by, (_, bound) in products.items()
                         if ("product" in mark and bound_by == product_id)
                         or ("profile" in mark and bound["pipeline_profile_id"] == product["pipeline_profile_id"])
                         for name, selector in bound["pipeline_role_bindings"]["entity_roles"].items()
                         if selector.get("product_id") in custodians}
            assert set(offers) == resolving, (node.operation, node.path, product_id)
            # Nothing else the product binds is offered: not its rail, not its scheme.
            assert not set(offers) & {name for name, selector in roles.items()
                                      if selector.get("product_id") not in custodians}
    # On an issuer the picker offers the role of its correspondent, and only that.
    issuer_id, (_, issuer) = next((pid, vp) for pid, vp in products.items()
                                  if vp[1].get("balance_container_ref"))
    mark = _argument("set_product_claim", "custodian_role")["x-ref"]
    assert offered(index, mark, {"product": issuer_id}) == [
        name for name, selector in issuer["pipeline_role_bindings"]["entity_roles"].items()
        if selector.get("product_id") in custodians]
    assert len(offered(index, mark, {"product": issuer_id})) == 1


def test_c37_a_typed_id_the_picker_does_not_offer_is_still_taken():
    """The narrowing is the picker's. The operation takes any role the
    product binds, and the loader judges it."""
    client = TestClient(app)
    session_id = client.post("/session/open", json={"template": DEFAULT_WORLD.stem}).json()["session_id"]
    try:
        doc, _, products = _default_parts()
        index = catalog_refs.reference_index(doc)
        issuer_id, (vendor_id, issuer) = next((pid, vp) for pid, vp in products.items()
                                              if vp[1].get("balance_container_ref"))
        mark = _argument("set_product_claim", "custodian_role")["x-ref"]
        not_offered = "funding_rail_product"
        assert not_offered in issuer["pipeline_role_bindings"]["entity_roles"]
        assert not_offered not in offered(index, mark, {"product": issuer_id})
        response = client.post(f"/session/{session_id}/preview", json={"operations": [
            {"op": "set_product_claim", "args": {
                "vendor_id": vendor_id, "product_id": issuer_id, "claim_ref": "a_typed_claim",
                "custodian_role": not_offered}}]})
        assert response.status_code == 200, response.text
        body = response.json()
        # Applied as asked; it is the loader that says the role names no custodian.
        assert "E_CLAIM_CUSTODIAN_INVALID" in [e["code"] for e in body["validation"]["errors"]]
    finally:
        client.post(f"/session/{session_id}/close", json={"on_dirty": "discard"})


def test_the_narrowing_fields_are_read_from_any_draft_without_raising():
    junk = {
        "world": {"vendor_agents": [
            {"vendor_id": "v", "products": [
                {"product_id": "p", "pipeline_profile_id": "prof", "product_class": ["x"],
                 "pipeline_role_bindings": {"entity_roles": {
                     "a": {"product_id": "p"}, "b": {"product_id": "missing"}, "c": {"agent_id": "v"},
                     "d": {"agent_id": "other", "product_id": "p"}, "e": "text", "f": {"product_id": 3}}}},
                {"product_id": "q", "pipeline_profile_id": ["prof"], "product_class": "CustodianProduct"},
                {"product_id": "r", "product_class": "SinkProduct",
                 "pipeline_role_bindings": {"entity_roles": {"bank": {"product_id": "q"}}}},
            ]}]},
        "pipeline": {"pipeline_profiles": [
            {"pipeline_profile_id": "prof", "transaction_intents": "none",
             "posting_rules": [3, {"source_ledger_ref": ["customer_funds"]},
                               {"destination_ledger_ref": "customer_funds"}]},
            {"pipeline_profile_id": "prof", "transaction_intents": [{"intent_id": "Load"}]},
            {"pipeline_profile_id": "other", "transaction_intents": [3, {"intent_id": "Load"}],
             "posting_rules": {"not": "a list"}},
        ]},
    }
    index = catalog_refs.reference_index(junk)
    assert [(e["id"], e["posts_customer_funds"]) for e in index["profile"]] == [
        ("prof", True), ("prof", False), ("other", False)]
    # The profile a product binds is the first of that id.
    assert {e["id"]: e["declares_load"] for e in index["product"]} == {"p": False, "q": False, "r": False}
    roles = {(e["product"], e["id"]): e["resolves_to_class"] for e in index["role"]}
    assert roles == {("p", "a"): None, ("p", "b"): None, ("p", "c"): None, ("p", "d"): None,
                     ("p", "e"): None, ("p", "f"): None, ("r", "bank"): "CustodianProduct"}
