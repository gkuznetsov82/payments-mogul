"""World Builder editor: the structured inspect payload behind the details
pane (spec 97 §Editor UI and acceptance criterion 17; ADR-0012 decision 21;
spec 74 §Visualization interaction minimums).

`inspect_node` / `inspect_edge` answer with labeled fields read from the
parsed draft, an edit hint per editable field that names an operation of the
live registry, the Edit actions of the entity, the kit shape the entity has,
and the analysis attrs under `raw` only.

The worlds are the two shipped templates, a copy of the fixture with every
vendor, product, Pop and profile id and every label replaced (a shape may not
depend on an id), and small hand-built drafts for the cases the templates do
not hold.
"""

from __future__ import annotations

import copy
import dataclasses
import json
from typing import Any, Iterator, Optional

import pytest
from fastapi.testclient import TestClient

from engine import yamlio
from engine.config import models as m
from engine.world_builder.editor import inspect as inspect_mod
from engine.world_builder.editor import registry
from engine.world_builder.editor.errors import EditorError
from engine.world_builder.editor.inspect import inspect_edge, inspect_node
from engine.world_builder.editor.session import store
from engine.world_builder.service import app

TEMPLATES = ("prototype_v3_runtime_example", "v3_pipeline_full")

PAYLOAD_KEYS = {"ok", "node_id", "kind", "id", "title", "shape", "sections", "actions", "raw"}
FIELD_KEYS = {"key", "label", "value", "type", "options", "path", "edit", "help"}
FIELD_TYPES = {"string", "number", "integer", "boolean", "money", "enum", "ref", "list", "object"}
ACTION_KINDS = {"create", "update", "delete", "rename", "clone", "kit"}

#: Operations whose own rules refuse writing the value a field already has,
#: by (operation, argument), with the refusal reason. None does: every
#: editable field of both templates writes its own value back unchanged.
KNOWN_SAME_VALUE_REFUSALS: dict[tuple[str, str], str] = {}


# --------------------------------------------------------------------- helpers


@pytest.fixture(scope="module", params=TEMPLATES)
def session(request):
    return store.open(template=request.param)


@pytest.fixture(scope="module")
def default_session():
    return store.open(template="prototype_v3_runtime_example")


@pytest.fixture(scope="module")
def fixture_session():
    return store.open(template="v3_pipeline_full")


def all_nodes(sess) -> list[dict[str, Any]]:
    """Every node the analysis produces: topology, every profile view, aggregate."""
    analysis = sess.analysis
    nodes = list(analysis["graph"]["nodes"])
    for view in analysis["pipeline_views"]:
        nodes += view["nodes"]
    nodes += (analysis.get("pipeline_aggregate") or {}).get("nodes") or []
    return nodes


def is_stub(node: dict[str, Any]) -> bool:
    return bool(node["attrs"].get("stub_for_profile_id"))


def owning_attrs(sess, node: dict[str, Any]) -> dict[str, Any]:
    """The attrs `raw` must equal. A per-profile jump-target stub carries the
    id of a node another profile owns; inspect answers for the owning node."""
    if not is_stub(node):
        return node["attrs"]
    return next(n["attrs"] for n in all_nodes(sess) if n["id"] == node["id"] and not is_stub(n))


def walk_fields(payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for section in payload["sections"]:
        yield from section["fields"]
        for row in section["rows"] or []:
            yield from row["fields"]


def walk_actions(payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield from payload["actions"]
    for section in payload["sections"]:
        for row in section["rows"] or []:
            yield from row["actions"]


def field_of(payload: dict[str, Any], key: str, section: Optional[str] = None,
             row: Optional[str] = None) -> dict[str, Any]:
    for sec in payload["sections"]:
        if section is not None and sec["title"] != section:
            continue
        if row is None:
            for f in sec["fields"]:
                if f["key"] == key:
                    return f
        for r in sec["rows"] or []:
            if row is not None and r["title"] != row:
                continue
            if row is None and section is None:
                continue
            for f in r["fields"]:
                if f["key"] == key:
                    return f
    raise AssertionError(f"no field '{key}' in section {section!r} row {row!r}")


def section_of(payload: dict[str, Any], title: str) -> dict[str, Any]:
    return next(s for s in payload["sections"] if s["title"] == title)


def hint_batch(field: dict[str, Any], value: Any) -> list[dict[str, Any]]:
    edit = field["edit"]
    return [{"op": edit["op"], "args": {**edit["args"], edit["arg"]: value}}]


def node_of_kind(sess, kind: str) -> dict[str, Any]:
    return next(n for n in all_nodes(sess) if n["kind"] == kind and not is_stub(n))


def product_node(sess, product_class: str, **where: Any) -> str:
    """The node id of the first product of a class (and, optionally, with
    given authored keys present)."""
    for vendor in sess.doc["world"]["vendor_agents"]:
        for product in vendor["products"]:
            if product["product_class"] != product_class:
                continue
            if all((product.get(k) is not None) == v for k, v in where.items()):
                return f"product:{vendor['vendor_id']}/{product['product_id']}"
    raise AssertionError(f"no {product_class} with {where}")


def funding_rail_node(sess) -> str:
    """The product the instruments bind through the contract role funding_rail_product."""
    for vendor in sess.doc["world"]["vendor_agents"]:
        for product in vendor["products"]:
            selector = ((product.get("pipeline_role_bindings") or {}).get("entity_roles") or {}).get(
                m.FUNDING_RAIL_ROLE)
            if selector and selector.get("product_id") and product["product_class"] in m.INSTRUMENT_PRODUCT_CLASSES:
                owner = next(v for v in sess.doc["world"]["vendor_agents"]
                             if any(p["product_id"] == selector["product_id"] for p in v["products"]))
                return f"product:{owner['vendor_id']}/{selector['product_id']}"
    raise AssertionError("no instrument binds a funding rail")


def apply_ops(sess, operations: list[dict[str, Any]]) -> None:
    sess.apply(sess.preview(operations)["preview_id"])


# ------------------------------------------------------ every node answers


def test_every_analysis_node_answers_with_labeled_fields(session):
    nodes = all_nodes(session)
    assert {n["kind"] for n in nodes} >= {
        "vendor", "product", "pop", "pipeline_profile", "pv_intent", "pv_destination",
        "pv_outgoing_intent", "pv_ledger", "pv_container", "pv_posting", "pv_transfer", "pv_fee",
        "pv_settlement_demand", "pv_settlement_policy",
    }
    for node in nodes:
        payload = inspect_node(session, node["id"])
        where = node["id"]
        assert set(payload) == PAYLOAD_KEYS, where
        assert payload["ok"] is True and payload["node_id"] == node["id"], where
        assert isinstance(payload["title"], str) and payload["title"].strip(), where
        assert isinstance(payload["id"], str) and payload["id"], where
        assert isinstance(payload["kind"], str) and payload["kind"], where
        assert any(section["fields"] for section in payload["sections"]), where
        for section in payload["sections"]:
            assert set(section) == {"title", "fields", "rows"}, where
            assert section["title"].strip(), where
            assert section["rows"] is None or isinstance(section["rows"], list), where
            for row in section["rows"] or []:
                assert set(row) == {"title", "node_id", "fields", "actions"}, where
                assert row["title"].strip() and isinstance(row["actions"], list), where
        for field in walk_fields(payload):
            assert set(field) == FIELD_KEYS, (where, field["key"])
            assert isinstance(field["label"], str) and field["label"].strip(), (where, field["key"])
            assert field["type"] in FIELD_TYPES, (where, field["key"], field["type"])
            assert isinstance(field["path"], str) and field["path"], (where, field["key"])
            assert field["options"] is None or isinstance(field["options"], list), (where, field["key"])
            if field["type"] == "enum":
                assert field["options"], (where, field["key"])
        for action in walk_actions(payload):
            assert set(action) == {"label", "op", "args", "kind"}, where
            assert action["label"].strip() and action["kind"] in ACTION_KINDS, where
        # The analysis attrs are the collapsed secondary view, untouched.
        assert payload["raw"] == owning_attrs(session, node), where
        json.dumps(payload)  # the REST layer must be able to serialize it


def test_a_node_kind_answers_with_its_own_kind(session):
    for node in all_nodes(session):
        if is_stub(node):
            continue
        assert inspect_node(session, node["id"])["kind"] == node["kind"], node["id"]


def test_a_jump_target_stub_answers_as_the_node_its_profile_owns(session):
    stubs = [n for n in all_nodes(session) if is_stub(n)]
    assert stubs, "the templates have cross-profile edges"
    for stub in stubs:
        owner = next(n for n in all_nodes(session) if n["id"] == stub["id"] and not is_stub(n))
        payload = inspect_node(session, stub["id"])
        assert payload["kind"] == owner["kind"]
        assert payload["raw"] == owner["attrs"]


def test_row_node_ids_are_nodes_of_the_analysis(session):
    known = {n["id"] for n in all_nodes(session)}
    for node in all_nodes(session):
        for section in inspect_node(session, node["id"])["sections"]:
            for row in section["rows"] or []:
                assert row["node_id"] is None or row["node_id"] in known, (node["id"], row["title"])


# ---------------------------------------------- hints name live operations


def test_every_edit_hint_and_action_names_a_registered_operation(session):
    hints = 0
    for node in all_nodes(session):
        payload = inspect_node(session, node["id"])
        for field in walk_fields(payload):
            edit = field["edit"]
            if edit is None:
                continue
            hints += 1
            assert set(edit) == {"op", "arg", "args"}
            spec = registry.get_spec(edit["op"])
            assert spec is not None, (node["id"], field["key"], edit["op"])
            assert edit["arg"] in spec.params, (node["id"], field["key"], edit)
            assert set(edit["args"]) <= set(spec.params), (node["id"], field["key"], edit)
            assert edit["arg"] not in edit["args"], (node["id"], field["key"], edit)
            # The hint alone addresses the entity: nothing required is left out.
            assert set(spec.required) <= set(edit["args"]) | {edit["arg"]}, (node["id"], field["key"], edit)
        for action in walk_actions(payload):
            spec = registry.get_spec(action["op"])
            assert spec is not None, (node["id"], action)
            assert set(action["args"]) <= set(spec.params), (node["id"], action)
            assert (action["kind"] == "kit") == spec.kit, (node["id"], action)
    assert hints > 100


def test_an_id_is_read_only_and_rename_is_an_action(session):
    for kind, key, rename in (
        ("vendor", "vendor_id", "rename_vendor"),
        ("product", "product_id", "rename_product"),
        ("pop", "pop_id", "rename_pop"),
        ("pipeline_profile", "pipeline_profile_id", "rename_profile"),
        ("pv_fee", "fee_id", "rename_fee"),
        ("pv_settlement_demand", "settlement_demand_id", "rename_demand"),
        ("pv_ledger", "ledger_ref", "rename_ledger"),
        ("pv_container", "container_ref", "rename_container"),
    ):
        payload = inspect_node(session, node_of_kind(session, kind)["id"])
        id_field = payload["sections"][0]["fields"][0]
        assert id_field["key"] == key and id_field["edit"] is None, kind
        assert id_field["value"] == payload["id"], kind
        assert rename in {a["op"] for a in payload["actions"] if a["kind"] == "rename"}, kind


def test_a_field_whose_operation_is_not_registered_is_read_only(default_session, monkeypatch):
    node_id = node_of_kind(default_session, "product")["id"]
    assert field_of(inspect_node(default_session, node_id), "product_label", "Product")["edit"] is not None
    registry.all_specs()  # the families are loaded before one is taken away
    monkeypatch.delitem(registry._REGISTRY, "update_product")
    payload = inspect_node(default_session, node_id)
    assert field_of(payload, "product_label", "Product")["edit"] is None
    assert "update_product" not in {a["op"] for a in payload["actions"]}
    # The rest of the pane is unchanged.
    assert field_of(payload, "pipeline_profile_id", "Pipeline")["edit"]["op"] == "bind_pipeline_profile"


def test_a_hint_whose_argument_is_not_declared_is_dropped(default_session, monkeypatch):
    registry.all_specs()
    spec = registry.get_spec("update_pop")
    narrowed = copy.copy(spec)
    object.__setattr__(narrowed, "params", {k: v for k, v in spec.params.items() if k != "pop_count"})
    monkeypatch.setitem(registry._REGISTRY, "update_pop", narrowed)
    payload = inspect_node(default_session, node_of_kind(default_session, "pop")["id"])
    assert field_of(payload, "pop_count", "Pop")["edit"] is None
    assert field_of(payload, "pop_label", "Pop")["edit"]["op"] == "update_pop"


# ---------------------------------------------------------------- round trip


def editable_fields(sess) -> dict[str, dict[str, Any]]:
    """Every distinct editable field with an authored value. The same field
    is shown by several nodes (a fee by its node and by its profile)."""
    found: dict[str, dict[str, Any]] = {}
    for node in all_nodes(sess):
        for field in walk_fields(inspect_node(sess, node["id"])):
            if field["edit"] is not None and field["value"] is not None:
                found.setdefault(json.dumps([field["edit"], field["path"]], sort_keys=True), field)
    return found


def test_writing_a_field_back_through_its_hint_changes_nothing_else(session):
    """Every editable field, written back with the value it has, through
    `session.preview`: an empty diff, or a diff inside that field."""
    fields = editable_fields(session)
    assert len(fields) > 300
    before = session.yaml_text
    refused: dict[tuple[str, str], set[str]] = {}
    covered: set[tuple[str, str]] = set()
    for field in fields.values():
        edit = field["edit"]
        covered.add((edit["op"], edit["arg"]))
        try:
            body = session.preview(hint_batch(field, field["value"]))
        except EditorError as exc:
            refusal = exc.extra.get("refusal") or {}
            reason = refusal.get("reason") or exc.reason
            assert reason not in (
                "unknown_argument", "missing_argument", "not_found", "unknown_operation",
                "invalid_argument", "invalid_operation",
            ), (field["path"], edit, exc.message)
            refused.setdefault((edit["op"], edit["arg"]), set()).add(reason)
            continue
        outside = [entry["path"] for entry in body["diff"] if not entry["path"].startswith(field["path"])]
        assert not outside, (field["path"], edit, outside)
    assert {k: sorted(v) for k, v in refused.items()} == {
        k: [v] for k, v in KNOWN_SAME_VALUE_REFUSALS.items() if k in covered
    }
    assert session.yaml_text == before  # a preview changes nothing
    # The families the pane edits through are all exercised.
    ops = {op for op, _ in covered}
    assert ops >= {
        "update_vendor", "update_product", "bind_pipeline_profile", "set_role_binding",
        "set_default_product_role", "set_container_opening", "set_deposit_opening",
        "set_settlement_claim_ref", "set_fee_claim_ref", "update_pop", "set_own_funds",
        "update_spending_need", "update_product_link", "update_channel_link", "update_intent",
        "update_destination", "update_ledger", "update_container", "update_posting_rule",
        "update_asset_transfer", "update_fee", "set_fee_price", "set_fee_parties",
        "set_payment_terms", "update_settlement_demand", "set_demand_price", "set_demand_parties",
        "set_demand_netting", "update_payment_policy", "update_ledger_map",
    }


def test_non_payment_steps_round_trip(default_session):
    """The default world authors late-payment terms; each step is a row whose
    fields go through update_non_payment_step."""
    seen = 0
    for node in all_nodes(default_session):
        if node["kind"] not in ("pv_fee", "pv_settlement_demand") or is_stub(node):
            continue
        payload = inspect_node(default_session, node["id"])
        for row in section_of(payload, "Non-payment steps")["rows"]:
            assert "delete_non_payment_step" in {a["op"] for a in row["actions"]}
            keys = [f["key"] for f in row["fields"]]
            assert keys[:5] == ["event_type", "date_policy", "date_offset_days", "overdue_amount", "text"]
            assert ("penalty_fee_id" in keys) == row["title"].endswith("penalty")
            for field in row["fields"]:
                assert field["edit"]["op"] == "update_non_payment_step"
                if field["key"] == "amount_percentage":
                    assert field["label"] == "Penalty share of the unpaid amount"
                assert ("fee_id" in field["edit"]["args"]) != ("settlement_demand_id" in field["edit"]["args"])
                if field["value"] is not None:
                    assert default_session.preview(hint_batch(field, field["value"]))["diff"] == []
                    seen += 1
    assert seen > 10


# ------------------------------------------- a change touches only its field


def changed_paths(sess, field: dict[str, Any], value: Any) -> list[dict[str, Any]]:
    return sess.preview(hint_batch(field, value))["diff"]


def test_changing_a_product_label_changes_exactly_that_field(session):
    payload = inspect_node(session, node_of_kind(session, "product")["id"])
    field = field_of(payload, "product_label", "Product")
    assert field["label"] == "Label" and field["type"] == "string"
    diff = changed_paths(session, field, "A renamed label")
    assert diff == [{"path": field["path"], "change": "changed", "before": field["value"],
                     "after": "A renamed label"}]


def test_changing_pop_count_changes_exactly_that_field(fixture_session):
    # The fixture's Pops are unbanked: pop_count has no companion.
    payload = inspect_node(fixture_session, node_of_kind(fixture_session, "pop")["id"])
    field = field_of(payload, "pop_count", "Pop")
    assert field["type"] == "integer" and field["edit"]["op"] == "update_pop"
    diff = changed_paths(fixture_session, field, field["value"] + 7)
    assert [(e["path"], e["after"]) for e in diff] == [(field["path"], field["value"] + 7)]


def test_changing_pop_count_of_a_banked_pop_needs_its_opening_row_and_the_pane_has_both(default_session):
    """pop_count is a factor of the opening claim (spec 97 §Pops). The own
    funds section carries the custodian's opening row with its own hint, so
    the form can send the two operations as one batch."""
    payload = inspect_node(default_session, node_of_kind(default_session, "pop")["id"])
    count = field_of(payload, "pop_count", "Pop")
    with pytest.raises(EditorError) as refused:
        default_session.preview(hint_batch(count, count["value"] * 2))
    assert refused.value.extra["refusal"]["reason"] == "missing_companion"
    assert refused.value.extra["refusal"]["details"]["companion"] == "set_deposit_opening"

    row = field_of(payload, "custodian_opening_row", "Own funds")
    claim = field_of(payload, "opening_bank_claim", "Own funds")
    assert row["value"] == claim["value"]  # the authored row equals the derived claim
    body = default_session.preview(
        hint_batch(count, count["value"] * 2) + hint_batch(row, claim["value"] * 2))
    assert sorted(e["path"] for e in body["diff"]) == sorted([count["path"], row["path"]])
    # The loader has the last word (here the custodian's cash no longer covers
    # the doubled claim); the claim row itself is no longer what it reports.
    assert "E_POP_CLAIM_OPENING_INVALID" not in {e["code"] for e in body["validation"]["errors"]}


def test_changing_a_link_load_target_changes_exactly_that_field(session):
    payload = inspect_node(session, node_of_kind(session, "pop")["id"])
    row = section_of(payload, "Product links")["rows"][0]
    field = next(f for f in row["fields"] if f["key"] == "load_target_amount")
    assert field["type"] == "money" and field["edit"]["op"] == "update_product_link"
    assert set(field["edit"]["args"]) == {"pop_id", "vendor_id", "product_id"}
    value = copy.deepcopy(field["value"])
    if isinstance(value, dict):
        value["amount"] += 25.0
    else:
        value += 25.0
    diff = changed_paths(session, field, value)
    assert diff and all(e["path"].startswith(field["path"]) for e in diff)
    assert len(diff) == 1


def test_changing_a_fee_percentage_changes_exactly_that_field(session):
    for node in all_nodes(session):
        if node["kind"] != "pv_fee" or is_stub(node):
            continue
        payload = inspect_node(session, node["id"])
        field = field_of(payload, "amount_percentage", "Price")
        if field["value"] is None:
            continue
        assert field["edit"]["op"] == "set_fee_price" and field["type"] == "number"
        assert set(field["edit"]["args"]) == {"pipeline_profile_id", "fee_id"}
        diff = changed_paths(session, field, field["value"] + 0.001)
        assert [(e["path"], e["change"]) for e in diff] == [(field["path"], "changed")]
        return
    raise AssertionError("no fee with amount_percentage")


def test_a_field_path_is_the_path_the_preview_diff_reports(default_session):
    """Paths have the form of the diff, so the form can mark the field a
    preview changes."""
    payload = inspect_node(default_session, node_of_kind(default_session, "pv_posting")["id"])
    field = field_of(payload, "amount_basis", "Posting rule")
    diff = changed_paths(default_session, field, "fee_amount" if field["value"] != "fee_amount" else "x")
    assert [e["path"] for e in diff] == [field["path"]]
    assert ".posting_rules[" in field["path"] and field["path"].startswith("pipeline.pipeline_profiles[")


# ----------------------------------------------------------- field contents


def test_product_fields_are_labeled_typed_and_optioned(default_session):
    issuer = inspect_node(default_session, product_node(
        default_session, "RetailPayment-Card-Prepaid", balance_container_ref=True))
    titles = [s["title"] for s in issuer["sections"]]
    assert titles[:3] == ["Product", "Pipeline", "Frictions"]
    assert {"Balances and claims", "Container openings", "Held by Pops"} <= set(titles)

    cls = field_of(issuer, "product_class", "Product")
    assert cls["label"] == "Class" and cls["type"] == "enum" and cls["edit"] is None
    assert set(cls["options"]) == set(m.INSTRUMENT_PRODUCT_CLASSES + m.SINK_PRODUCT_CLASSES
                                      + (m.CUSTODIAN_PRODUCT_CLASS,))
    profile = field_of(issuer, "pipeline_profile_id", "Pipeline")
    assert profile["label"] == "Pipeline profile" and profile["type"] == "ref"
    assert profile["options"] == [p["pipeline_profile_id"]
                                  for p in default_session.doc["pipeline"]["pipeline_profiles"]]
    friction = field_of(issuer, "onboarding_friction", "Frictions")
    assert friction["label"] == "Onboarding friction (min-max)" and friction["type"] == "object"
    assert set(friction["value"]) == {"min", "max"}
    balance = field_of(issuer, "balance_container_ref", "Balances and claims")
    assert balance["label"] == "Balance container" and balance["type"] == "ref"
    assert balance["value"] in balance["options"]  # the context-scoped containers of its profile
    # Every bound role is a row with its selector.
    roles = section_of(issuer, "Pipeline")["rows"]
    product = next(p for v in default_session.doc["world"]["vendor_agents"] for p in v["products"]
                   if p["product_id"] == issuer["id"])
    assert [r["title"] for r in roles] == list(product["pipeline_role_bindings"]["entity_roles"])
    assert all(r["fields"][1]["edit"]["op"] == "set_role_binding" for r in roles)
    # The claims it holds, with the opening the custodian authors for each.
    claims = section_of(issuer, "Balances and claims")["rows"]
    assert [r["title"] for r in claims] == [c["claim_ref"] for c in product["claims"]]
    for row in claims:
        opening = next(f for f in row["fields"] if f["key"] == "opening_amount")
        assert opening["edit"]["op"] == "set_deposit_opening"
        assert opening["edit"]["args"]["holder_id"] == issuer["id"]
    # Held by Pops: the links that name it.
    held = section_of(issuer, "Held by Pops")["rows"]
    assert held and all(r["node_id"].startswith("pop:") for r in held)

    channel = inspect_node(default_session, product_node(default_session, "SinkChannelProduct"))
    pattern = field_of(channel, "message_pattern", "Channel")
    assert pattern["type"] == "enum" and pattern["options"] == list(m.CHANNEL_MESSAGE_PATTERNS)
    assert field_of(channel, "capture_delay_days", "Channel")["type"] == "integer"
    assert section_of(channel, "Served needs")["rows"] and section_of(channel, "Coding table")["rows"]
    assert "default" in {r["title"] for r in section_of(channel, "Coding table")["rows"]}

    custodian = inspect_node(default_session, product_node(default_session, "CustodianProduct"))
    deposits = section_of(custodian, "Deposit openings")["rows"]
    assert deposits and all(
        {f["key"] for f in r["fields"]} == {"holder_id", "claim_ref", "opening_amount", "currency"}
        for r in deposits)
    assert "set_deposit_opening" in {a["op"] for a in custodian["actions"]}
    # A custodian is held by the Pops that bank at it.
    banked = section_of(custodian, "Held by Pops")["rows"]
    assert [r["node_id"] for r in banked] == [
        f"pop:{p['pop_id']}" for p in default_session.doc["world"]["pops"]
        if (p["own_funds"].get("custodian_product") or {}).get("product_id") == custodian["id"]]
    assert banked and {f["edit"]["op"] for f in banked[0]["fields"]} == {"set_own_funds"}
    assert "set_deposit_opening" not in {a["op"] for a in issuer["actions"]}


def test_product_actions_are_the_edit_actions_of_a_product(session):
    payload = inspect_node(session, node_of_kind(session, "product")["id"])
    ops = {a["op"]: a for a in payload["actions"]}
    assert set(ops) >= {
        "update_product", "rename_product", "clone_product", "delete_product",
        "bind_pipeline_profile", "set_role_binding", "set_container_opening", "set_product_claim",
    }
    assert ops["delete_product"]["kind"] == "delete" and ops["clone_product"]["kind"] == "clone"
    assert all(set(a["args"]) == {"product_id", "vendor_id"} for a in ops.values())

    vendor = inspect_node(session, node_of_kind(session, "vendor")["id"])
    assert {a["op"] for a in vendor["actions"]} == {
        "create_product", "update_vendor", "rename_vendor", "clone_vendor", "delete_vendor"}
    rows = section_of(vendor, "Products")["rows"]
    assert rows and all(r["node_id"].startswith("product:") for r in rows)


def test_pop_own_funds_show_the_derived_opening_cash_and_claim(default_session):
    payload = inspect_node(default_session, node_of_kind(default_session, "pop")["id"])
    pop = default_session.doc["world"]["pops"][0]
    own = pop["own_funds"]
    opening = field_of(payload, "opening_amount", "Own funds")
    assert opening["label"] == "Opening amount per person" and opening["type"] == "money"
    assert opening["value"] == own["opening_amount"]
    share = field_of(payload, "cash_share", "Own funds")
    assert share["label"] == "Cash share" and share["value"] == own["cash_share"]
    custodian = field_of(payload, "custodian_product", "Own funds")
    assert custodian["type"] == "ref" and custodian["value"] in custodian["options"]

    total = own["opening_amount"]["amount"] * pop["pop_count"]
    cash = field_of(payload, "opening_cash", "Own funds")
    claim = field_of(payload, "opening_bank_claim", "Own funds")
    assert cash["value"] == pytest.approx(own["cash_share"] * total)
    assert claim["value"] == pytest.approx((1 - own["cash_share"]) * total)
    for derived in (cash, claim):
        assert derived["edit"] is None and "(derived)" in derived["label"]
        assert "cash_share" in derived["help"] and "pop_count" in derived["help"]
    assert payload["shape"]["kit"] == "kit_bank_pop"
    assert {"update_pop", "rename_pop", "clone_pop", "delete_pop", "set_own_funds",
            "bind_pop_custodian", "unbind_pop_custodian", "create_spending_need",
            "create_product_link", "create_channel_link"} <= {a["op"] for a in payload["actions"]}
    needs = section_of(payload, "Spending needs")["rows"]
    assert len(needs) == len(pop["spending_needs"])
    assert {f["key"] for f in needs[0]["fields"]} == {"geography", "category", "presence", "share", "avg_ticket"}
    assert next(f for f in needs[0]["fields"] if f["key"] == "geography")["options"] == list(m.NEED_GEOGRAPHIES)


def test_an_unbanked_pop_keeps_everything_as_cash(fixture_session):
    payload = inspect_node(fixture_session, node_of_kind(fixture_session, "pop")["id"])
    assert payload["shape"] is None
    assert field_of(payload, "opening_bank_claim", "Own funds")["value"] == 0
    assert "unbind_pop_custodian" not in {a["op"] for a in payload["actions"]}
    assert "bind_pop_custodian" in {a["op"] for a in payload["actions"]}
    with pytest.raises(AssertionError):
        field_of(payload, "custodian_opening_row", "Own funds")


def test_profile_lists_its_products_and_every_rule_list(session):
    for node in all_nodes(session):
        if node["kind"] != "pipeline_profile":
            continue
        payload = inspect_node(session, node["id"])
        profile = next(p for p in session.doc["pipeline"]["pipeline_profiles"]
                       if p["pipeline_profile_id"] == payload["id"])
        titles = [s["title"] for s in payload["sections"]]
        assert titles == [
            "Pipeline profile", "Bound products", "Transaction intents", "Ledgers", "Value containers",
            "Posting rules", "Asset transfers", "Fees", "Settlement demands", "Payment policies",
            "Ledger maps"]
        counts = {s["title"]: len(s["rows"] or []) for s in payload["sections"]}
        assert counts["Transaction intents"] == len(profile.get("transaction_intents") or [])
        assert counts["Ledgers"] == len(profile.get("ledger_construction") or [])
        assert counts["Value containers"] == len(profile.get("value_container_construction") or [])
        assert counts["Posting rules"] == len(profile.get("posting_rules") or [])
        assert counts["Asset transfers"] == len(profile.get("asset_transfer_rules") or [])
        assert counts["Fees"] == sum(len(s.get("fees") or []) for s in profile.get("fee_sequences") or [])
        assert counts["Settlement demands"] == sum(
            len(s.get("settlement_demands") or []) for s in profile.get("settlement_demand_sequences") or [])
        assert counts["Payment policies"] == len(profile.get("settlement_payment_policies") or [])
        assert counts["Ledger maps"] == len(profile.get("ledger_value_container_map") or [])
        assert counts["Bound products"] >= 1
        for row in section_of(payload, "Value containers")["rows"]:
            flag = next(f for f in row["fields"] if f["key"] == "context_scoped")
            pattern = next(f for f in row["fields"] if f["key"] == "path_pattern")
            assert flag["value"] is m.is_holder_scoped_pattern(pattern["value"])
        ops = {a["op"] for a in payload["actions"]}
        assert {"rename_profile", "clone_profile", "delete_profile", "add_intent", "add_ledger",
                "add_container", "add_posting_rule", "add_asset_transfer", "add_fee",
                "add_settlement_demand", "add_payment_policy", "add_ledger_map"} <= ops


def test_fee_and_demand_group_price_parties_and_terms_by_their_operations(session):
    fee = inspect_node(session, node_of_kind(session, "pv_fee")["id"])
    assert [s["title"] for s in fee["sections"]][:6] == [
        "Fee", "Parties", "Price", "Payment terms", "Other", "Non-payment steps"]
    assert {f["edit"]["op"] for f in section_of(fee, "Price")["fields"]} == {"set_fee_price"}
    assert [f["key"] for f in section_of(fee, "Price")["fields"]] == [
        "count_cost", "amount_percentage", "formula_ref"]
    assert {f["edit"]["op"] for f in section_of(fee, "Parties")["fields"]} == {"set_fee_parties"}
    assert [f["key"] for f in section_of(fee, "Parties")["fields"]] == [
        "beneficiary_role", "payer_role", "beneficiary_product_role"]
    assert {f["edit"]["op"] for f in section_of(fee, "Payment terms")["fields"]} == {"set_payment_terms"}
    policy = field_of(fee, "settlement_value_date_policy", "Payment terms")
    assert policy["type"] == "enum" and "same_day" in policy["options"]
    assert {"update_fee", "set_fee_price", "set_fee_parties", "set_payment_terms", "rename_fee",
            "delete_fee"} <= {a["op"] for a in fee["actions"]}

    demand = inspect_node(session, node_of_kind(session, "pv_settlement_demand")["id"])
    assert {f["edit"]["op"] for f in section_of(demand, "Price")["fields"]} == {"set_demand_price"}
    assert {f["edit"]["op"] for f in section_of(demand, "Parties")["fields"]} == {"set_demand_parties"}
    assert field_of(demand, "netting", "Netting")["edit"]["op"] == "set_demand_netting"
    assert {f["edit"]["op"] for f in section_of(demand, "Payment terms")["fields"]} == {"set_payment_terms"}
    assert set(field_of(demand, "netting", "Netting")["edit"]["args"]) == {
        "pipeline_profile_id", "settlement_demand_id"}
    assert {"update_settlement_demand", "set_demand_price", "set_demand_parties", "set_demand_netting",
            "set_payment_terms", "rename_demand", "delete_settlement_demand"} <= {
        a["op"] for a in demand["actions"]}


def test_ledger_and_container_name_the_rules_that_use_them(default_session):
    doc = default_session.doc
    for profile in doc["pipeline"]["pipeline_profiles"]:
        pid = profile["pipeline_profile_id"]
        for ledger in profile.get("ledger_construction") or []:
            payload = inspect_node(default_session, f"pv:{pid}:ledger:{ledger['ledger_ref']}")
            uses = section_of(payload, "Rules that use it")["rows"]
            postings = [r for r in profile.get("posting_rules") or []
                        if ledger["ledger_ref"] in (r["source_ledger_ref"], r["destination_ledger_ref"])]
            assert len([u for u in uses if u["title"].startswith("Posting rule")]) == len(postings)
            assert field_of(payload, "normal_side", "Ledger")["options"] == ["debit", "credit"]
        for container in profile.get("value_container_construction") or []:
            ref = container["container_ref"]
            payload = inspect_node(default_session, f"pv:{pid}:container:{ref}")
            flag = field_of(payload, "context_scoped", "Value container")
            assert flag["type"] == "boolean" and flag["edit"] is None
            openings = section_of(payload, "Opening amounts by product")["rows"]
            bound = [(v, p) for v in doc["world"]["vendor_agents"] for p in v["products"]
                     if p.get("pipeline_profile_id") == pid]
            assert len(openings) == len(bound)
            for row, (_, product) in zip(openings, bound):
                authored = next(
                    (b["opening_amount"] for b in (product.get("pipeline_role_bindings") or {}).get(
                        "value_container_balances") or [] if b["container_ref"] == ref), None)
                amount = next(f for f in row["fields"] if f["key"] == "opening_amount")
                assert amount["value"] == authored
                # A context-scoped container takes no opening row.
                assert (amount["edit"] is None) == flag["value"]


def test_regions_and_calendars_answer_and_edit(fixture_session):
    sess = store.open(yaml_text=fixture_session.yaml_text)
    vendor_id = sess.doc["world"]["vendor_agents"][0]["vendor_id"]
    pop_id = sess.doc["world"]["pops"][0]["pop_id"]
    apply_ops(sess, [
        {"op": "create_calendar", "args": {"calendar_id": "cal_a", "weekend_profile": "fri_sat"}},
        {"op": "create_calendar", "args": {"calendar_id": "cal_b"}},
        {"op": "create_region", "args": {"region_id": "reg_a", "calendar_id": "cal_a", "label": "North"}},
        {"op": "set_vendor_region", "args": {"vendor_id": vendor_id, "region_id": "reg_a"}},
        {"op": "set_pop_region", "args": {"pop_id": pop_id, "region_id": "reg_a"}},
    ])
    region = inspect_node(sess, "region:reg_a")
    assert region["kind"] == "region" and region["title"] == "North"
    assert region["raw"] == {"calendar_id": "cal_a"}
    calendar_ref = field_of(region, "calendar_id", "Region")
    assert calendar_ref["type"] == "ref" and calendar_ref["options"] == ["cal_a", "cal_b"]
    diff = sess.preview(hint_batch(calendar_ref, "cal_b"))["diff"]
    assert [(e["path"], e["after"]) for e in diff] == [("regions[reg_a].calendar_id", "cal_b")]
    assert calendar_ref["path"] == "regions[reg_a].calendar_id"
    members = section_of(region, "Vendors and Pops in this region")["rows"]
    assert {r["node_id"] for r in members} == {f"vendor:{vendor_id}", f"pop:{pop_id}"}
    assert {a["op"] for a in region["actions"]} == {"update_region", "delete_region"}

    calendar = inspect_node(sess, "calendar:cal_a")
    weekend = field_of(calendar, "weekend_profile", "Calendar")
    assert weekend["type"] == "enum" and weekend["options"] == ["sat_sun", "fri_sat"]
    assert sess.preview(hint_batch(weekend, "fri_sat"))["diff"] == []
    assert [r["node_id"] for r in section_of(calendar, "Regions that use this calendar")["rows"]] == [
        "region:reg_a"]
    # The region of a vendor and of a Pop is a ref to the regions that exist.
    vendor = inspect_node(sess, f"vendor:{vendor_id}")
    assert field_of(vendor, "region_id", "Vendor")["options"] == ["reg_a"]
    assert sess.preview(hint_batch(field_of(vendor, "region_id", "Vendor"), "reg_a"))["diff"] == []
    for source, target, kind in (
        (f"vendor:{vendor_id}", "region:reg_a", "in_region"),
        (f"pop:{pop_id}", "region:reg_a", "in_region"),
        ("region:reg_a", "calendar:cal_a", "uses_calendar"),
    ):
        edge = inspect_edge(sess, source, target, kind)
        assert edge["kind"] == kind and any(f["edit"] for f in walk_fields(edge))


# -------------------------------------------------------------------- shapes


def renamed_copy(sess):
    """The same world with every vendor, product, Pop and profile id and every
    label replaced by a neutral one, through the rename operations."""
    copy_session = store.open(yaml_text=sess.yaml_text)
    doc = copy_session.doc
    ops: list[dict[str, Any]] = []
    for i, profile in enumerate(doc["pipeline"]["pipeline_profiles"]):
        ops.append({"op": "rename_profile", "args": {
            "pipeline_profile_id": profile["pipeline_profile_id"], "new_pipeline_profile_id": f"q{i}"}})
    for i, vendor in enumerate(doc["world"]["vendor_agents"]):
        for j, product in enumerate(vendor["products"]):
            ops.append({"op": "rename_product", "args": {
                "product_id": product["product_id"], "vendor_id": vendor["vendor_id"],
                "new_product_id": f"x{i}_{j}"}})
            ops.append({"op": "update_product", "args": {
                "product_id": f"x{i}_{j}", "vendor_id": vendor["vendor_id"], "product_label": f"X {i} {j}"}})
        ops.append({"op": "rename_vendor", "args": {
            "vendor_id": vendor["vendor_id"], "new_vendor_id": f"y{i}"}})
        ops.append({"op": "update_vendor", "args": {"vendor_id": f"y{i}", "vendor_label": f"Y {i}"}})
    for i, pop in enumerate(doc["world"]["pops"]):
        ops.append({"op": "rename_pop", "args": {"pop_id": pop["pop_id"], "new_pop_id": f"z{i}"}})
        ops.append({"op": "update_pop", "args": {"pop_id": f"z{i}", "pop_label": f"Z {i}"}})
    apply_ops(copy_session, ops)
    assert copy_session.valid, copy_session.validation["errors"][:3]
    return copy_session


def shapes_in_order(sess) -> list[Optional[str]]:
    """The kit of every vendor, product, Pop and profile, in document order."""
    doc = sess.doc
    out: list[Optional[str]] = []
    for vendor in doc["world"]["vendor_agents"]:
        shape = inspect_node(sess, f"vendor:{vendor['vendor_id']}")["shape"]
        out.append(shape and shape["kit"])
        for product in vendor["products"]:
            shape = inspect_node(sess, f"product:{vendor['vendor_id']}/{product['product_id']}")["shape"]
            out.append(shape and shape["kit"])
    for pop in doc["world"]["pops"]:
        shape = inspect_node(sess, f"pop:{pop['pop_id']}")["shape"]
        out.append(shape and shape["kit"])
    for profile in doc["pipeline"]["pipeline_profiles"]:
        shape = inspect_node(sess, f"pipeline_profile:{profile['pipeline_profile_id']}")["shape"]
        out.append(shape and shape["kit"])
    return out


def test_the_parties_of_both_worlds_have_their_kit_shape(session):
    def shape_of(node_id: str) -> dict[str, Any]:
        shape = inspect_node(session, node_id)["shape"]
        assert shape is not None and set(shape) == {"kit", "label", "why"}, node_id
        assert shape["label"].strip() and shape["why"].strip(), node_id
        return shape

    assert shape_of(product_node(session, "CustodianProduct"))["kit"] == "kit_custodian_bank"
    assert shape_of(product_node(session, "SinkChannelProduct"))["kit"] == "kit_channel"
    assert shape_of(funding_rail_node(session))["kit"] == "kit_funding_rail"
    issuers = 0
    path_sinks = 0
    for vendor in session.doc["world"]["vendor_agents"]:
        for product in vendor["products"]:
            node_id = f"product:{vendor['vendor_id']}/{product['product_id']}"
            if (product["product_class"] in m.INSTRUMENT_PRODUCT_CLASSES
                    and product.get("balance_container_ref")):
                assert shape_of(node_id)["kit"] == "kit_prepaid_issuer"
                issuers += 1
            elif product["product_class"] == "SinkProduct" and node_id != funding_rail_node(session):
                assert shape_of(node_id)["kit"] == "kit_path_sink"  # acquirer, scheme, processor
                path_sinks += 1
            # A vendor with one product has the shape of that product.
            if len(vendor["products"]) == 1:
                assert shape_of(f"vendor:{vendor['vendor_id']}")["kit"] == shape_of(node_id)["kit"]
    assert issuers >= 1 and path_sinks == 3
    registered = registry.get_spec("kit_custodian_bank").shape
    assert isinstance(registered, str) and registered.strip()
    assert shape_of(product_node(session, "CustodianProduct"))["label"] == registered


def test_a_shape_does_not_depend_on_ids_or_labels(session):
    renamed = renamed_copy(session)
    ids = {v["vendor_id"] for v in renamed.doc["world"]["vendor_agents"]}
    assert all(i.startswith("y") for i in ids)
    assert shapes_in_order(renamed) == shapes_in_order(session)
    assert set(shapes_in_order(renamed)) >= {
        "kit_custodian_bank", "kit_prepaid_issuer", "kit_channel", "kit_funding_rail", "kit_path_sink"}


def structural_world() -> dict[str, Any]:
    """A draft with neutral ids that holds the shapes the templates do not:
    a rail nobody binds yet (recognised by the demand its profile declares), a
    sink that forwards nothing, an instrument with no balance container, and a
    vendor whose two products disagree. It is a draft, not a loadable world."""
    return {
        "pipeline": {"pipeline_schema_version": "v3_runtime", "pipeline_profiles": [
            {"pipeline_profile_id": "f1", "transaction_intents": [{"intent_id": "Load", "destinations": []}],
             "settlement_demand_sequences": [{"sequence_id": "s", "settlement_demands": [
                 {"settlement_demand_id": m.SD_LOAD_POP_TO_RAIL, "trigger_ids": ["Load"],
                  "creditor_role": "self_agent", "debtor_role": "ctx.pop", "amount_percentage": 1.0}]}]},
            {"pipeline_profile_id": "f2", "transaction_intents": [
                {"intent_id": "A", "destinations": [
                    {"destination_role": "next", "outgoing_intent_id": "B", "value_date_policy": "same_day"}]}]},
            {"pipeline_profile_id": "f3", "transaction_intents": [{"intent_id": "A", "destinations": []}]},
        ]},
        "world": {
            "vendor_agents": [
                {"vendor_id": "a1", "vendor_label": "A1", "products": [
                    {"product_id": "b1", "product_label": "B1", "product_class": "SinkProduct",
                     "pipeline_profile_id": "f1"}]},
                {"vendor_id": "a2", "vendor_label": "A2", "products": [
                    {"product_id": "b2", "product_label": "B2", "product_class": "SinkProduct",
                     "pipeline_profile_id": "f2"},
                    {"product_id": "b3", "product_label": "B3", "product_class": "SinkProduct",
                     "pipeline_profile_id": "f3"}]},
                {"vendor_id": "a3", "vendor_label": "A3", "products": [
                    {"product_id": "b4", "product_label": "B4", "product_class": "RetailPayment-Card-Prepaid"},
                    {"product_id": "b5", "product_label": "B5", "product_class": "CustodianProduct"}]},
            ],
            "pops": [{"pop_id": "c1", "pop_label": "C1", "pop_count": 10}],
        },
    }


def test_shapes_come_from_class_and_structure():
    sess = store.open(yaml_text=yamlio.dump(structural_world(), sort_keys=False))

    def kit(node_id: str) -> Optional[str]:
        shape = inspect_node(sess, node_id)["shape"]
        return shape and shape["kit"]

    # A sink whose profile declares the load demand is a rail before any instrument binds it.
    rail = inspect_node(sess, "product:a1/b1")["shape"]
    assert rail["kit"] == "kit_funding_rail" and m.SD_LOAD_POP_TO_RAIL in rail["why"]
    assert kit("vendor:a1") == "kit_funding_rail"
    assert kit("product:a2/b2") == "kit_path_sink"   # forwards an intent
    assert kit("product:a2/b3") is None              # forwards nothing
    assert kit("vendor:a2") is None                  # its products do not agree
    assert kit("product:a3/b4") is None              # an instrument with no balance container
    assert kit("product:a3/b5") == "kit_custodian_bank"
    assert kit("vendor:a3") is None
    assert kit("pop:c1") is None
    assert kit("pipeline_profile:f1") == "kit_funding_rail"
    assert kit("pipeline_profile:f3") is None

    # Binding through the contract role is what makes a sink a rail.
    binder = structural_world()
    binder["pipeline"]["pipeline_profiles"][0]["settlement_demand_sequences"] = []
    binder["world"]["vendor_agents"][2]["products"][0]["pipeline_role_bindings"] = {
        "entity_roles": {m.FUNDING_RAIL_ROLE: {"product_id": "b3"}}}
    sess = store.open(yaml_text=yamlio.dump(binder, sort_keys=False))
    bound = inspect_node(sess, "product:a2/b3")["shape"]
    assert bound["kit"] == "kit_funding_rail" and m.FUNDING_RAIL_ROLE in bound["why"]
    assert inspect_node(sess, "product:a1/b1")["shape"] is None  # no demand, no binder, forwards nothing


def test_an_invalid_draft_still_shows_labeled_fields():
    """A draft may be invalid (ADR-0012 decision 5): every node the analysis
    can draw still answers."""
    sess = store.open(yaml_text=yamlio.dump(structural_world(), sort_keys=False))
    assert not sess.valid
    for node in all_nodes(sess):
        payload = inspect_node(sess, node["id"])
        assert any(section["fields"] for section in payload["sections"]), node["id"]
        assert payload["raw"] == owning_attrs(sess, node), node["id"]
        for field in walk_fields(payload):
            assert field["label"].strip() and field["type"] in FIELD_TYPES
    pop = inspect_node(sess, "pop:c1")
    assert field_of(pop, "opening_amount", "Own funds")["value"] is None
    assert field_of(pop, "opening_amount", "Own funds")["edit"]["op"] == "set_own_funds"


def test_a_malformed_draft_does_not_break_the_pane():
    """Rows of the wrong type, missing ids, duplicate ids and half-authored
    rules: whatever the analysis can draw, inspect can label."""
    doc = {
        "simulation": {"amount_scale_dp": "two"},
        "regions": [{"region_id": "r1"}, {"region_id": "r1", "calendar_id": "c9"}, "junk"],
        "calendars": [{"calendar_id": "c1", "non_working_overrides": "x"}],
        "pipeline": {"pipeline_profiles": [{
            "pipeline_profile_id": "p1",
            "transaction_intents": [
                {"intent_id": "A", "destinations": [
                    {"destination_role": "x", "outgoing_intent_id": "B"},
                    {"destination_role": "x", "outgoing_intent_id": "C"}, "junk", {}]},
                {"intent_id": "A"}, "junk"],
            "ledger_construction": [{"ledger_ref": "l"}, {"ledger_ref": "l", "path_pattern": 5}],
            "value_container_construction": [{"container_ref": "c", "path_pattern": None}],
            "posting_rules": [{"trigger_id": "zz"}, "junk", {}],
            "asset_transfer_rules": [{}, {"trigger_id": "A", "source_claim": "x"}],
            "fee_sequences": [{"fees": [{"fee_id": "f", "trigger_ids": ["A", "q"],
                                         "non_payment_sequence": [{"event_type": "penalty"}, "junk"]}]}, "junk"],
            "settlement_demand_sequences": [{"sequence_id": "s", "settlement_demands": [
                {"settlement_demand_id": "d", "trigger_ids": ["f"]}]}],
            "settlement_payment_policies": [{}, {"applies_to_category": "fee", "source_container_ref": "c"}],
            "ledger_value_container_map": [{"ledger_ref": "l", "container_ref": "c"}, {}],
        }]},
        "world": {
            "vendor_agents": [
                {"vendor_id": "v", "region_id": "r1", "products": [
                    {"product_id": "p", "pipeline_profile_id": "p1",
                     "pipeline_role_bindings": {
                         "entity_roles": {"r": "notadict", "s": {"product_id": "p"}, "t": {"agent_id": "v"}},
                         "value_container_balances": [
                             {"container_ref": "c"}, {"container_ref": "c", "opening_amount": "x"}]},
                     "claims": "x", "coding_table": [], "served_needs": {}, "settlement_claim_ref": "bad",
                     "deposit_opening_balances": [{"holder_id": "q"}]},
                    {"product_id": "p2", "product_class": "CustodianProduct",
                     "claims": [{"claim_ref": "a", "custodian_role": "s"}, {}],
                     "pipeline_role_bindings": {"entity_roles": {"s": {"product_id": "p2"}}}},
                    "junk"]},
                {"vendor_id": "w"}, "junk"],
            "pops": [
                {"pop_id": "q", "own_funds": 5, "pop_count": "many", "region_id": "r1", "spending_needs": "x",
                 "product_links": [{"vendor_id": "v", "product_id": "p", "known": "yes"},
                                   {"vendor_id": "v", "product_id": "p"}],
                 "channel_links": [{"vendor_id": "v", "product_id": "p"}]},
                {"pop_id": "q2", "pop_count": 3, "own_funds": {
                    "custodian_product": {"vendor_id": "v", "product_id": "p2"}, "cash_share": "x",
                    "opening_amount": {"amount": "no"}}},
            ],
        },
    }
    sess = store.open(yaml_text=yamlio.dump(doc, sort_keys=False))
    nodes = all_nodes(sess)
    assert {n["kind"] for n in nodes} >= {"vendor", "product", "pop", "region", "calendar", "pv_fee", "pv_posting"}
    for node in nodes:
        payload = inspect_node(sess, node["id"])
        assert any(section["fields"] for section in payload["sections"]), node["id"]
        for field in walk_fields(payload):
            assert field["label"].strip() and field["type"] in FIELD_TYPES, (node["id"], field["key"])
        json.dumps(payload)
    edges = sess.analysis["graph"]["edges"] + [e for v in sess.analysis["pipeline_views"] for e in v["edges"]]
    assert edges
    for edge in edges:
        json.dumps(inspect_edge(sess, edge["source"], edge["target"], edge["kind"]))
    # A duplicated id falls back to positions, as the preview diff does.
    payload = inspect_node(sess, "pv:p1:ledger:l")
    assert field_of(payload, "path_pattern", "Ledger")["path"] == (
        "pipeline.pipeline_profiles[p1].ledger_construction[0].path_pattern")


def test_kits_are_looked_up_when_inspect_is_called(default_session, monkeypatch):
    registry.all_specs()
    node_id = node_of_kind(default_session, "pop")["id"]
    custodian_id = product_node(default_session, "CustodianProduct")
    for kit in ("kit_bank_pop", "kit_attach_instrument", "kit_attach_channel", "kit_custodian_bank"):
        monkeypatch.delitem(registry._REGISTRY, kit, raising=False)
    payload = inspect_node(default_session, node_id)
    assert not [a for a in payload["actions"] if a["kind"] == "kit"]
    # The registry is the one place a shape is named: no kit, no shape.
    assert payload["shape"] is None
    assert inspect_node(default_session, custodian_id)["shape"] is None

    def kit_spec(name: str, shape: str, params: tuple[str, ...]) -> registry.OperationSpec:
        return registry.OperationSpec(
            name=name, group="kits", summary=name, params={p: registry.STRING for p in params},
            required=(), companions=(), codes=(), handler=lambda ctx, args: None, kit=True,
            shape=shape, authors="test")

    monkeypatch.setitem(registry._REGISTRY, "kit_bank_pop",
                        kit_spec("kit_bank_pop", "Bank customer", ("pop_id", "cash_share")))
    monkeypatch.setitem(registry._REGISTRY, "kit_attach_channel",
                        kit_spec("kit_attach_channel", "Channel link", ("segment",)))
    monkeypatch.setitem(registry._REGISTRY, "kit_custodian_bank",
                        kit_spec("kit_custodian_bank", "House bank", ("vendor_id",)))
    payload = inspect_node(default_session, node_id)
    kits = {a["op"]: a for a in payload["actions"] if a["kind"] == "kit"}
    assert set(kits) == {"kit_bank_pop", "kit_attach_channel"}
    assert kits["kit_bank_pop"]["args"] == {"pop_id": payload["id"]}
    assert kits["kit_attach_channel"]["args"] == {}  # an argument the kit does not declare is not prefilled
    # The registered kit names the shape.
    assert payload["shape"]["label"] == "Bank customer"
    assert inspect_node(default_session, custodian_id)["shape"]["label"] == "House bank"


def offered_shapes(sess) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Every shape and every kit action the pane offers over the whole world:
    `{kit: labels}` of the `shape` objects and of the kit actions."""
    shapes: dict[str, set[str]] = {}
    actions: dict[str, set[str]] = {}
    for node in all_nodes(sess):
        payload = inspect_node(sess, node["id"])
        if payload["shape"] is not None:
            shapes.setdefault(payload["shape"]["kit"], set()).add(payload["shape"]["label"])
        for action in walk_actions(payload):
            if action["kind"] == "kit":
                actions.setdefault(action["op"], set()).add(action["label"])
    return shapes, actions


def test_the_offered_shapes_are_the_shapes_of_the_registered_kits(session):
    """Review round 2: a shape is named by its kit in the registry and nowhere
    else, so what the pane offers is what the registered kits declare."""
    registered = {spec.name: spec.shape for spec in registry.all_specs() if spec.kit}
    assert all(registered.values()), registered
    shapes, actions = offered_shapes(session)
    assert set(shapes) >= {
        "kit_custodian_bank", "kit_prepaid_issuer", "kit_channel", "kit_funding_rail", "kit_path_sink"}
    assert set(actions) == {"kit_bank_pop", "kit_attach_instrument", "kit_attach_channel"}
    assert shapes == {kit: {registered[kit]} for kit in shapes}
    assert actions == {kit: {f"Kit: {registered[kit]}"} for kit in actions}


def test_a_kit_that_declares_no_shape_is_not_offered(default_session, monkeypatch):
    """Review round 2: Inspect keeps no shape names of its own. A kit whose
    registration names no shape is offered neither as the shape of an entity
    nor as a kit action; the other kits are offered as before."""
    kits = [spec for spec in registry.all_specs() if spec.kit]
    before_shapes, before_actions = offered_shapes(default_session)
    assert "kit_bank_pop" in before_shapes and "kit_bank_pop" in before_actions
    for name in ("kit_bank_pop", "kit_custodian_bank"):
        monkeypatch.setitem(
            registry._REGISTRY, name, dataclasses.replace(registry.get_spec(name), shape=None))
    shapes, actions = offered_shapes(default_session)
    assert set(shapes) == set(before_shapes) - {"kit_bank_pop", "kit_custodian_bank"}
    assert set(actions) == set(before_actions) - {"kit_bank_pop"}
    for spec in kits:
        monkeypatch.setitem(registry._REGISTRY, spec.name, dataclasses.replace(spec, shape=None))
    assert offered_shapes(default_session) == ({}, {})


# ------------------------------------------------------ spec 97 criterion 17


@pytest.mark.parametrize("kind", ["product", "pop", "pv_fee", "pipeline_profile"])
def test_criterion_17_selection_shows_labeled_fields_and_raw_only_under_raw(session, kind):
    node = node_of_kind(session, kind)
    payload = inspect_node(session, node["id"])
    fields = list(walk_fields(payload))
    assert len(fields) >= 3
    assert all(f["label"].strip() and f["label"] != f["key"] for f in fields)
    # The main content is read from the document, field by field.
    assert payload["sections"][0]["fields"], kind
    # The analysis attrs are the collapsed view and nothing else carries them.
    assert node["attrs"] and payload["raw"] == node["attrs"]
    assert "attrs" not in payload
    for section in payload["sections"]:
        assert "attrs" not in section and "raw" not in section
        for row in section["rows"] or []:
            assert "attrs" not in row and "raw" not in row
    assert all(f["value"] != node["attrs"] for f in fields)
    assert all(f["key"] not in ("attrs", "raw") for f in fields)


def test_inspect_reads_the_document_not_the_analysis(default_session):
    """A value the analysis attrs do not carry is still a labeled field."""
    node = node_of_kind(default_session, "pop")
    payload = inspect_node(default_session, node["id"])
    assert "daily_active" not in node["attrs"]
    assert field_of(payload, "daily_active", "Pop")["value"] == default_session.doc["world"]["pops"][0]["daily_active"]


# --------------------------------------------------------------------- edges


def test_product_link_edge(session):
    edge = next(e for e in session.analysis["graph"]["edges"] if e["kind"] == "linked_to")
    payload = inspect_edge(session, edge["source"], edge["target"], "linked_to")
    assert payload["kind"] == "product_link"
    assert payload["edge"] == {"source": edge["source"], "target": edge["target"], "kind": "linked_to"}
    assert payload["node_id"] == f"{edge['source']}->{edge['target']}:linked_to"
    assert payload["raw"] == edge["attrs"]
    assert set(payload) == PAYLOAD_KEYS | {"edge"}
    pop = next(p for p in session.doc["world"]["pops"] if f"pop:{p['pop_id']}" == edge["source"])
    link = next(l for l in pop["product_links"]
                if f"product:{l['vendor_id']}/{l['product_id']}" == edge["target"])
    editable = {f["key"]: f for f in walk_fields(payload) if f["edit"]}
    assert set(editable) == {"known", "onboarded_count", "load_target_amount", "loads_per_month",
                             "withdraws_per_month", "opening_balance", "daily_attrition"}
    for key, field in editable.items():
        assert field["edit"]["op"] == "update_product_link" and field["edit"]["arg"] == key
        assert field["edit"]["args"] == {"pop_id": pop["pop_id"], "vendor_id": link["vendor_id"],
                                         "product_id": link["product_id"]}
        assert field["value"] == link.get(key)
    assert field_of(payload, "load_target_amount", "Product link")["label"] == "Load target per onboarded person"
    assert [(a["op"], a["kind"]) for a in payload["actions"]] == [
        ("update_product_link", "update"), ("delete_product_link", "delete")]
    attrition = editable["daily_attrition"]
    diff = session.preview(hint_batch(attrition, 0.5))["diff"]
    assert [e["path"] for e in diff] == [attrition["path"]]


def test_channel_link_edge(session):
    edge = next(e for e in session.analysis["graph"]["edges"] if e["kind"] == "spends_at")
    payload = inspect_edge(session, edge["source"], edge["target"], "spends_at")
    assert payload["kind"] == "channel_link" and payload["raw"] == edge["attrs"]
    editable = {f["key"]: f for f in walk_fields(payload) if f["edit"]}
    assert set(editable) == {"known", "spend_share"}
    assert all(f["edit"]["op"] == "update_channel_link" for f in editable.values())
    assert editable["spend_share"]["label"] == "Spend share"
    assert [a["op"] for a in payload["actions"]] == ["update_channel_link", "delete_channel_link"]
    diff = session.preview(hint_batch(editable["spend_share"], 0.25))["diff"]
    assert [e["path"] for e in diff] == [editable["spend_share"]["path"]]


def test_every_topology_edge_answers(session):
    kinds = set()
    for edge in session.analysis["graph"]["edges"]:
        payload = inspect_edge(session, edge["source"], edge["target"], edge["kind"])
        kinds.add(payload["kind"])
        assert payload["title"].strip() and any(s["fields"] for s in payload["sections"])
        assert isinstance(payload["raw"], dict)
        for field in walk_fields(payload):
            assert field["label"].strip() and field["type"] in FIELD_TYPES
            if field["edit"] is not None:
                spec = registry.get_spec(field["edit"]["op"])
                assert field["edit"]["arg"] in spec.params and set(field["edit"]["args"]) <= set(spec.params)
        for action in walk_actions(payload):
            assert set(action["args"]) <= set(registry.get_spec(action["op"]).params)
    assert kinds == {"product_link", "channel_link", "role_binding", "binds_profile", "owns", "holds_claim_at"}


def test_role_binding_and_profile_binding_edges(default_session):
    edges = default_session.analysis["graph"]["edges"]
    binding = next(e for e in edges if e["kind"] == "role_binding" and e["source"] != e["target"])
    payload = inspect_edge(default_session, binding["source"], binding["target"], "role_binding")
    assert payload["kind"] == "role_binding"
    rows = section_of(payload, "Role binding")["rows"]
    same_ends = [e for e in edges if (e["source"], e["target"], e["kind"]) ==
                 (binding["source"], binding["target"], "role_binding")]
    assert sorted(r["title"] for r in rows) == sorted(e["attrs"]["role_name"] for e in same_ends)
    if len(same_ends) == 1:
        assert payload["raw"] == binding["attrs"]
    else:
        assert payload["raw"] == {"edges": [e["attrs"] for e in same_ends]}
    selector = rows[0]["fields"][1]
    assert selector["edit"]["op"] == "set_role_binding" and selector["edit"]["args"]["role"] == rows[0]["title"]
    assert default_session.preview(hint_batch(selector, selector["value"]))["diff"] == []
    assert rows[0]["actions"][0]["op"] == "clear_role_binding"

    bound = next(e for e in edges if e["kind"] == "binds_profile")
    payload = inspect_edge(default_session, bound["source"], bound["target"], "binds_profile")
    assert payload["kind"] == "binds_profile"
    profile = field_of(payload, "pipeline_profile_id", "Profile binding")
    assert profile["edit"]["op"] == "bind_pipeline_profile"
    assert f"pipeline_profile:{profile['value']}" == bound["target"]
    assert {(a["op"], a["kind"]) for a in payload["actions"]} == {
        ("bind_pipeline_profile", "update"), ("bind_pipeline_profile", "delete")}
    unbind = next(a for a in payload["actions"] if a["kind"] == "delete")
    assert unbind["args"]["unbind"] is True


def test_a_pipeline_edge_answers_with_its_attrs_as_labeled_fields(default_session):
    view = default_session.analysis["pipeline_views"][0]
    edge = view["edges"][0]
    payload = inspect_edge(default_session, edge["source"], edge["target"], edge["kind"])
    assert payload["kind"] == edge["kind"] and payload["raw"] == edge["attrs"]
    assert [f["label"] for f in payload["sections"][0]["fields"]][:3] == ["From", "To", "Connection"]
    assert payload["actions"] == []


def test_an_unknown_node_or_edge_is_404(default_session):
    with pytest.raises(EditorError) as missing:
        inspect_node(default_session, "product:nobody/nothing")
    assert missing.value.status == 404 and missing.value.reason == "node_not_found"
    assert missing.value.extra["node_id"] == "product:nobody/nothing"
    edge = default_session.analysis["graph"]["edges"][0]
    with pytest.raises(EditorError) as missing:
        inspect_edge(default_session, edge["source"], edge["target"], "no_such_kind")
    assert missing.value.status == 404 and missing.value.reason == "node_not_found"


def test_a_text_that_does_not_parse_is_409():
    sess = store.open(yaml_text="world: [unclosed")
    assert sess.doc is None
    with pytest.raises(EditorError) as refused:
        inspect_node(sess, "vendor:x")
    assert refused.value.status == 409 and refused.value.reason == "document_unparsed"
    with pytest.raises(EditorError) as refused:
        inspect_edge(sess, "pop:x", "product:y/z", "linked_to")
    assert refused.value.status == 409 and refused.value.reason == "document_unparsed"


# ------------------------------------------- numbers too large to compute with

#: An integer Python cannot write as digits, as YAML writes it, and its value.
HUGE_HEX = "0x" + "F" * 6000
HUGE = int("F" * 6000, 16)
#: An integer that can be written as digits and that no float holds.
BEYOND_FLOAT = 10 ** 400
#: Stands in the dumped YAML for the number under test.
MARKER = 918273645546372819


def numeric_leaves(node: Any, trail: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    if isinstance(node, dict):
        for key, child in node.items():
            yield from numeric_leaves(child, trail + (key,))
    elif isinstance(node, list):
        for index, child in enumerate(node):
            yield from numeric_leaves(child, trail + (index,))
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        yield trail


def text_with(doc: dict[str, Any], trails: list[tuple[Any, ...]], literal: str) -> str:
    """The YAML of `doc` with `literal` written at each of the given places."""
    changed = copy.deepcopy(doc)
    for trail in trails:
        holder: Any = changed
        for token in trail[:-1]:
            holder = holder[token]
        holder[trail[-1]] = MARKER
    text = yamlio.dump(changed, sort_keys=False)
    assert text.count(str(MARKER)) == len(trails)
    return text.replace(str(MARKER), literal)


def beyond_float(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    try:
        float(value)
    except OverflowError:
        return True
    return False


def shown_values(node: Any) -> Iterator[Any]:
    """Every value of the labeled part of a payload (`raw` is the analysis' own)."""
    if isinstance(node, dict):
        for key, child in node.items():
            if key != "raw":
                yield key
                yield from shown_values(child)
    elif isinstance(node, list):
        for child in node:
            yield from shown_values(child)
    else:
        yield node


#: The panes that read a Pop, its links or a fee price.
READING_KINDS = {"pop", "product", "vendor", "pipeline_profile", "pv_fee"}


def inspect_everything(sess, analysis: dict[str, Any], kinds: Optional[set[str]] = None) -> list[dict[str, Any]]:
    """Every node and topology edge of `analysis` (or the nodes of the given
    kinds and the edges of the Pops), inspected on the draft of `sess`.
    Nothing may raise, whatever the draft holds."""
    import types

    from engine.world_builder.editor import api as editor_api

    view = types.SimpleNamespace(doc=sess.doc, analysis=analysis, session_id=sess.session_id)
    payloads = []
    for node in all_nodes(view):
        if kinds is not None and node["kind"] not in kinds:
            continue
        try:
            payloads.append(inspect_node(view, node["id"]))
        except EditorError:        # a node this draft no longer has
            continue
    for edge in analysis["graph"]["edges"]:
        if kinds is not None and not edge["source"].startswith("pop:"):
            continue
        try:
            payloads.append(inspect_edge(view, edge["source"], edge["target"], edge["kind"]))
        except EditorError:
            continue
    for payload in payloads:
        assert not [v for v in shown_values(payload) if beyond_float(v)], payload["node_id"]
        json.dumps(editor_api.json_safe(payload))               # the route can answer it
    return payloads


def pop_fee_and_link_numbers(doc: dict[str, Any]) -> list[tuple[Any, ...]]:
    """Where the numbers of the first Pop (its links and needs included) and
    of the first priced fee are."""
    trails = [("world", "pops", 0) + t for t in numeric_leaves(doc["world"]["pops"][0])]
    assert any("product_links" in t for t in trails) and any("own_funds" in t for t in trails)
    for pi, profile in enumerate(doc["pipeline"]["pipeline_profiles"]):
        for si, sequence in enumerate(profile.get("fee_sequences") or []):
            for fi, fee in enumerate(sequence.get("fees") or []):
                priced = list(numeric_leaves(fee))
                if any("count_cost" in t or "amount_percentage" in t for t in priced):
                    return trails + [("pipeline", "pipeline_profiles", pi, "fee_sequences", si, "fees", fi) + t
                                     for t in priced]
    raise AssertionError("no priced fee")


@pytest.mark.parametrize("literal, value", [(HUGE_HEX, HUGE), (str(BEYOND_FLOAT), BEYOND_FLOAT),
                                            ("-" + HUGE_HEX, -HUGE)],
                         ids=["too_long_to_write", "beyond_float", "negative"])
def test_a_number_too_large_to_compute_with_never_breaks_a_pane(fixture_session, literal, value):
    """A huge integer in each numeric field of a Pop, of its product links
    and of a fee price, one at a time and all at once: every pane answers,
    and shows the number as text."""
    doc = fixture_session.doc
    trails = pop_fee_and_link_numbers(doc)
    assert len(trails) > 15
    pop_id = doc["world"]["pops"][0]["pop_id"]
    for chosen in [[t] for t in trails] + [trails]:
        sess = store.open(yaml_text=text_with(doc, chosen, literal))
        try:
            assert sess.doc is not None
            holder: Any = sess.doc
            for token in chosen[0]:
                holder = holder[token]
            assert holder == value                            # the draft holds the number itself
            # One number: the panes that read it. All at once: every pane.
            kinds = READING_KINDS if len(chosen) == 1 else None
            payloads = inspect_everything(sess, fixture_session.analysis, kinds)
            if sess.analysis["graph"]["nodes"]:               # and on the graph of the draft itself
                payloads += inspect_everything(sess, sess.analysis, kinds)
            texts = [v for p in payloads for v in shown_values(p)
                     if isinstance(v, str) and "integer too large to show" in v]
            assert texts, chosen
            assert all(("-0x" in t) is (value < 0) and f"{value.bit_length()} bits" in t for t in texts)
        finally:
            store.close(sess.session_id, on_dirty="discard")

    # The field itself reads as text, and what is derived from it is not computed.
    sess = store.open(yaml_text=text_with(doc, [("world", "pops", 0, "pop_count")], literal))
    try:
        view = __import__("types").SimpleNamespace(doc=sess.doc, analysis=fixture_session.analysis, session_id="s")
        pane = inspect_node(view, f"pop:{pop_id}")
        shown = field_of(pane, "pop_count")
        assert isinstance(shown["value"], str) and "integer too large to show" in shown["value"]
        assert field_of(pane, "opening_cash", "Own funds")["value"] is None
        assert sess.doc["world"]["pops"][0]["pop_count"] == value   # the draft is not changed
    finally:
        store.close(sess.session_id, on_dirty="discard")


def test_a_draft_without_such_a_number_is_read_as_it_is(fixture_session):
    assert inspect_mod._showable(fixture_session.doc) is fixture_session.doc
    doc = {"a": [1, {"b": HUGE, HUGE: "key"}], "c": {HUGE, 2}, "d": (BEYOND_FLOAT, "x"), "e": 2 ** 1000, "f": 1.5}
    shown = inspect_mod._showable(doc)
    assert shown is not doc and doc["a"][1]["b"] == HUGE
    assert list(shown) == list(doc) and shown["e"] == 2 ** 1000 and shown["f"] == 1.5 and shown["a"][0] == 1
    text = inspect_mod.int_text(HUGE)
    assert shown["a"][1] == {"b": text, text: "key"}
    assert shown["c"] == {text, 2} and shown["d"] == (inspect_mod.int_text(BEYOND_FLOAT), "x")
    assert inspect_mod._number(BEYOND_FLOAT) is None and inspect_mod._number(HUGE) is None
    assert inspect_mod._number(7) == 7.0 and inspect_mod._amount({"amount": HUGE}) == 0.0


# ---------------------------------------------------------------------- REST


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_rest_inspect_node_and_edge(client):
    opened = client.post("/session/open", json={"template": "v3_pipeline_full"}).json()
    sid = opened["session_id"]
    node = next(n for n in opened["analysis"]["graph"]["nodes"] if n["kind"] == "product")
    res = client.get(f"/session/{sid}/inspect", params={"node_id": node["id"]})
    assert res.status_code == 200
    body = res.json()
    assert body == inspect_node(store.get(sid), node["id"])
    assert body["raw"] == node["attrs"] and body["sections"][0]["fields"][0]["label"] == "Product id"

    pv_node = opened["analysis"]["pipeline_views"][0]["nodes"][0]
    res = client.get(f"/session/{sid}/inspect", params={"node_id": pv_node["id"]})
    assert res.status_code == 200 and res.json()["kind"] == pv_node["kind"]

    for kind in ("linked_to", "spends_at"):
        edge = next(e for e in opened["analysis"]["graph"]["edges"] if e["kind"] == kind)
        res = client.get(f"/session/{sid}/inspect", params={
            "edge_source": edge["source"], "edge_target": edge["target"], "edge_kind": kind})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["kind"] == {"linked_to": "product_link", "spends_at": "channel_link"}[kind]
        assert body == inspect_edge(store.get(sid), edge["source"], edge["target"], kind)


@pytest.mark.parametrize("literal", [HUGE_HEX, str(BEYOND_FLOAT)], ids=["too_long_to_write", "beyond_float"])
def test_rest_inspect_answers_for_a_pop_count_no_float_holds(client, fixture_session, literal):
    text = text_with(fixture_session.doc, [("world", "pops", 0, "pop_count")], literal)
    opened = client.post("/session/open", json={"yaml_text": text})
    assert opened.status_code == 200, opened.text
    sid = opened.json()["session_id"]
    pop_id = fixture_session.doc["world"]["pops"][0]["pop_id"]
    assert f"pop:{pop_id}" in {n["id"] for n in opened.json()["analysis"]["graph"]["nodes"]}
    res = client.get(f"/session/{sid}/inspect", params={"node_id": f"pop:{pop_id}"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True and body["kind"] == "pop"
    assert "integer too large to show" in field_of(body, "pop_count")["value"]
    for edge in opened.json()["analysis"]["graph"]["edges"]:
        res = client.get(f"/session/{sid}/inspect", params={
            "edge_source": edge["source"], "edge_target": edge["target"], "edge_kind": edge["kind"]})
        assert res.status_code == 200, (edge, res.text)
    client.post(f"/session/{sid}/close", json={"on_dirty": "discard"})


def test_rest_inspect_refusals(client):
    sid = client.post("/session/open", json={"template": "v3_pipeline_full"}).json()["session_id"]
    res = client.get(f"/session/{sid}/inspect", params={"node_id": "vendor:nobody"})
    assert res.status_code == 404
    assert res.json()["ok"] is False and res.json()["reason"] == "node_not_found"

    res = client.get(f"/session/{sid}/inspect", params={
        "edge_source": "pop:nobody", "edge_target": "product:a/b", "edge_kind": "linked_to"})
    assert res.status_code == 404 and res.json()["reason"] == "node_not_found"

    # Either a node, or all three parts of an edge.
    assert client.get(f"/session/{sid}/inspect").status_code == 400
    res = client.get(f"/session/{sid}/inspect", params={"edge_source": "pop:x", "edge_kind": "linked_to"})
    assert res.status_code == 400 and res.json()["reason"] == "invalid_request"
    res = client.get(f"/session/{sid}/inspect", params={
        "node_id": "vendor:x", "edge_source": "a", "edge_target": "b", "edge_kind": "owns"})
    assert res.status_code == 400

    assert client.get("/session/sess_missing/inspect", params={"node_id": "vendor:x"}).status_code == 404

    unparsed = client.post("/session/open", json={"yaml_text": "world: [unclosed"}).json()["session_id"]
    res = client.get(f"/session/{unparsed}/inspect", params={"node_id": "vendor:x"})
    assert res.status_code == 409 and res.json()["reason"] == "document_unparsed"


def test_the_module_keeps_no_shipped_id():
    """No vendor, product, Pop, profile, fee or container id of a shipped
    world is written into the module (CLAUDE.md: no hardcoding of world
    behavior). Contract tokens come from engine.config.models."""
    source = open(inspect_mod.__file__, encoding="utf-8").read()
    shipped: set[str] = set()
    for template in TEMPLATES:
        doc = store.open(template=template).doc
        for vendor in doc["world"]["vendor_agents"]:
            shipped.add(vendor["vendor_id"])
            shipped |= {p["product_id"] for p in vendor["products"]}
        shipped |= {p["pop_id"] for p in doc["world"]["pops"]}
        for profile in doc["pipeline"]["pipeline_profiles"]:
            shipped.add(profile["pipeline_profile_id"])
            shipped |= {c["container_ref"] for c in profile.get("value_container_construction") or []}
            shipped |= {l["ledger_ref"] for l in profile.get("ledger_construction") or []}
            for seq in profile.get("fee_sequences") or []:
                shipped |= {f["fee_id"] for f in seq.get("fees") or []}
    # `own_funds` is the chapter 40 key of a Pop's funds (and the default
    # claim ref token); a shipped profile also uses the word as a ref.
    shipped -= {m.DEFAULT_POP_CLAIM_REF}
    assert len(shipped) > 40
    assert sorted(token for token in shipped if f'"{token}"' in source or f"'{token}'" in source) == []
