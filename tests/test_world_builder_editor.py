"""World Builder `v0.5_editor`: the acceptance criteria of spec 97, items 1-20,
at the service level (handoff 98; ADR-0012).

Every test drives the REST routes of spec 97 §Session API through
`fastapi.testclient.TestClient(engine.world_builder.service.app)`, the way the
editor UI does. What a test asserts is read from the text of its criterion,
not from the implementation. One test or a small group per criterion, named
`test_cNN_...`; four further tests hold the rules of §Session API that no
criterion states on its own (an atomic batch, an operation the catalog does
not name, a stale preview, confirming a batch that leaves hard errors).

Criteria 10, 11, 12 and 20 are covered in depth elsewhere
(`tests/test_world_builder_mcp.py` over stdio, `tests/test_world_builder_assistant.py`);
the tests here are the short service-level statement of each. Criteria 17 and
18 are UI criteria; their service side is tested here.

The ids of the kit-built world are this file's own. The ids used with a
shipped world are the ids of that world.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from engine.config.loader import load_config_from_string
from engine.world_builder import assistant_adapter
from engine.world_builder.editor import drafts as drafts_store
from engine.world_builder.editor import registry
from engine.world_builder.editor.session import SessionStore, store
from engine.world_builder.mcp.server import McpServer
from engine.world_builder.mcp.tools import ToolHost
from engine.world_builder.service import app

REPO = Path(__file__).resolve().parents[1]
DEFAULT_WORLD = REPO / "configs" / "prototype_v3_runtime_example.yaml"
FIXTURE_WORLD = REPO / "tests" / "fixtures" / "v3_pipeline_full.yaml"
BRIEF_FILE = REPO / "docs" / "spec" / "102-world-builder-learning-path.md"

BLANK = "blank_v3"
DEFAULT = "prototype_v3_runtime_example"
FIXTURE = "v3_pipeline_full"
SHIPPED = {DEFAULT: DEFAULT_WORLD, FIXTURE: FIXTURE_WORLD}

PREPAID = "RetailPayment-Card-Prepaid"

#: The kits of spec 97 §Kits.
SPEC_KITS = (
    "kit_custodian_bank", "kit_prepaid_issuer", "kit_funding_rail", "kit_path_sink",
    "kit_channel", "kit_four_party_card_path", "kit_bank_pop", "kit_attach_instrument",
    "kit_attach_channel",
)


# ------------------------------------------------------------------ fixtures


@pytest.fixture(autouse=True)
def drafts_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Nothing is written outside pytest's tmp_path."""
    directory = tmp_path / "drafts"
    monkeypatch.setenv("PAYMENTS_MOGUL_WB_DRAFTS_DIR", str(directory))
    return directory


#: Sessions a module-scoped fixture keeps open across tests.
_KEPT_OPEN: set[str] = set()


@pytest.fixture(autouse=True)
def close_sessions() -> Iterator[None]:
    yield
    for session in store.sessions():
        if session.session_id not in _KEPT_OPEN:
            store.close(session.session_id, on_dirty="discard")


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


# ------------------------------------------------------------------- helpers


def op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


def open_session(client: TestClient, **source: Any) -> dict[str, Any]:
    response = client.post("/session/open", json=source)
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["session_id"]
    return state


def get_state(client: TestClient, session_id: str) -> dict[str, Any]:
    response = client.get(f"/session/{session_id}")
    assert response.status_code == 200, response.text
    return response.json()


def post_preview(client: TestClient, session_id: str, *operations: dict[str, Any]) -> httpx.Response:
    return client.post(f"/session/{session_id}/preview", json={"operations": list(operations)})


def preview(client: TestClient, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    response = post_preview(client, session_id, *operations)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["preview_id"]
    return body


def refusal(client: TestClient, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    """The refusal of a batch that cannot be applied: 422, with the named reason."""
    response = post_preview(client, session_id, *operations)
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["ok"] is False and body["reason"] == "operation_refused"
    assert "preview_id" not in body
    assert isinstance(body["refusal"]["reason"], str) and body["refusal"]["reason"]
    return body["refusal"]


def confirm(client: TestClient, session_id: str, preview_id: str) -> dict[str, Any]:
    response = client.post(f"/session/{session_id}/apply", json={"preview_id": preview_id})
    assert response.status_code == 200, response.text
    return response.json()


def edit(client: TestClient, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    """Preview a batch and confirm it."""
    return confirm(client, session_id, preview(client, session_id, *operations)["preview_id"])


def error_codes(report: dict[str, Any]) -> list[str]:
    return [e["code"] for e in report["errors"]]


def validate_text(client: TestClient, yaml_text: str) -> dict[str, Any]:
    response = client.post("/validate", json={"yaml_text": yaml_text})
    assert response.status_code == 200, response.text
    return response.json()


def node_ids(analysis: dict[str, Any]) -> set[str]:
    return {node["id"] for node in analysis["graph"]["nodes"]}


def vendor_of(doc: dict[str, Any], vendor_id: str) -> Optional[dict[str, Any]]:
    return next((v for v in doc["world"]["vendor_agents"] if v["vendor_id"] == vendor_id), None)


def product_of(doc: dict[str, Any], product_id: str) -> Optional[dict[str, Any]]:
    for vendor in doc["world"]["vendor_agents"]:
        for product in vendor["products"]:
            if product["product_id"] == product_id:
                return product
    return None


def pop_of(doc: dict[str, Any], pop_id: str) -> Optional[dict[str, Any]]:
    return next((p for p in doc["world"]["pops"] if p["pop_id"] == pop_id), None)


def profile_of(doc: dict[str, Any], profile_id: str) -> Optional[dict[str, Any]]:
    return next((p for p in doc["pipeline"]["pipeline_profiles"]
                 if p["pipeline_profile_id"] == profile_id), None)


def assert_unchanged(client: TestClient, before: dict[str, Any]) -> None:
    """The session is as `before` showed it: same document, same revision, no
    preview added."""
    after = get_state(client, before["session_id"])
    assert after["document"]["yaml_text"] == before["document"]["yaml_text"]
    assert after["document"]["parsed"] == before["document"]["parsed"]
    assert after["revision"] == before["revision"]
    assert after["undo_depth"] == before["undo_depth"]
    assert after["dirty"] == before["dirty"]
    assert after["pending_previews"] == before["pending_previews"]


# ------------------------------------------- a world built on the blank skeleton
#
# Ids of this file's own choosing; nothing here is an id of a shipped world.

BANK_V, BANK, BANK_PROFILE = "v_quay_bank", "p_quay_deposits", "quay_bank_profile"
RAIL_V, RAIL, RAIL_PROFILE = "v_ferry", "p_ferry", "ferry_profile"
ISSUER_V, CARD, CARD_PROFILE = "v_heron", "p_heron_card", "heron_card_profile"
MARKET_V, MARKET, MARKET_PROFILE = "v_market", "p_market", "market_profile"
ROWERS = "pop_rowers"
NEED = {"geography": "domestic", "category": "fish", "presence": "in_person"}

KIT_CUSTODIAN = op(
    "kit_custodian_bank", vendor_id=BANK_V, product_id=BANK, pipeline_profile_id=BANK_PROFILE,
    cash_opening_amount=500000)
KIT_RAIL = op(
    "kit_funding_rail", vendor_id=RAIL_V, product_id=RAIL, pipeline_profile_id=RAIL_PROFILE,
    settlement_opening_amount=0)
KIT_ISSUER = op(
    "kit_prepaid_issuer", vendor_id=ISSUER_V, product_id=CARD, pipeline_profile_id=CARD_PROFILE,
    funding_rail_product={"product_id": RAIL}, correspondent_product={"product_id": BANK},
    customer_funds_cash_opening_amount=0, settlement_claim_opening_amount=20000,
    fee_claim_opening_amount=500)
KIT_CHANNEL = op(
    "kit_channel", vendor_id=MARKET_V, product_id=MARKET, pipeline_profile_id=MARKET_PROFILE,
    accepted_instrument_classes=[PREPAID], message_pattern="single_message", served_needs=[NEED],
    coding_table={"default": {"mcc": "5422", "threeds_rate": 0.0}}, destination_role="ctx.instrument")
CREATE_ROWERS = op(
    "create_pop", pop_id=ROWERS, pop_label="Rowers", pop_count=400, daily_onboard=0.1,
    daily_active=0.5, daily_transact_amount=15, refund_to_purchase_ratio=0.01,
    own_funds={"opening_amount": 80, "daily_income": 8},
    spending_needs=[{**NEED, "share": 1.0, "avg_ticket": 12}])
# (1 - 0.5) x 80 x 400 = 16000 opens as the Pop's claim at the bank.
KIT_BANK_POP = op("kit_bank_pop", pop_id=ROWERS, custodian_product={"product_id": BANK}, cash_share=0.5)
LINK_CARD = op("create_product_link", pop_id=ROWERS, product_id=CARD, load_target_amount=40,
               loads_per_month=2, opening_balance=0)
LINK_MARKET = op("create_channel_link", pop_id=ROWERS, product_id=MARKET, spend_share=1.0)

# One confirmed batch each. The parties a kit depends on come before it: the
# bank and the rail before the issuer, the issuer before its channel, the Pop
# before it is banked, and the links last.
KIT_WORLD_BATCHES: tuple[tuple[dict[str, Any], ...], ...] = (
    (KIT_CUSTODIAN,), (KIT_RAIL,), (KIT_ISSUER,), (KIT_CHANNEL,), (CREATE_ROWERS,),
    (KIT_BANK_POP,), (LINK_CARD, LINK_MARKET),
)


def build_kit_world(client: TestClient, upto: int = len(KIT_WORLD_BATCHES)) -> dict[str, Any]:
    """A blank_v3 session with the first `upto` batches previewed and confirmed."""
    state = open_session(client, template=BLANK)
    for batch in KIT_WORLD_BATCHES[:upto]:
        state = edit(client, state["session_id"], *batch)
    return state


# ====================================================================== 1
# A blank v3_runtime skeleton can be opened, and create_vendor plus create_pop
# can be previewed.

FIRST_VENDOR = op(
    "create_vendor", vendor_id="v_first", vendor_label="First vendor",
    product={"product_id": "p_first", "product_label": "First product",
             "product_class": "GenericProduct", "pipeline_profile_id": "first_profile"})
FIRST_POP = op(
    "create_pop", pop_id="pop_first", pop_label="First Pop", pop_count=100, daily_onboard=0.1,
    daily_active=0.5, daily_transact_amount=20, refund_to_purchase_ratio=0.01,
    own_funds={"opening_amount": 10, "daily_income": 1},
    spending_needs=[{**NEED, "share": 1.0, "avg_ticket": 10}])


def test_c01_blank_v3_skeleton_opens(client: TestClient) -> None:
    state = open_session(client, template=BLANK)
    assert state["source"] == {"kind": "template", "template": BLANK}
    document = state["document"]
    assert document["parses"] is True
    assert document["parsed"]["pipeline"]["pipeline_schema_version"] == "v3_runtime"
    assert document["parsed"]["world"]["vendor_agents"] == []
    assert document["parsed"]["world"]["pops"] == []
    assert yaml.safe_load(document["yaml_text"]) == document["parsed"]
    # A skeleton is a draft: it has no vendor and no Pop yet, and says so.
    assert state["valid"] is False
    assert "E_WORLD_MISSING_VENDOR" in error_codes(state["validation"])
    assert state["revision"] == 0 and state["undo_depth"] == 0 and state["dirty"] is False
    assert state["analysis"]["graph"]["nodes"] == []
    # The three templates of spec 97 §Session API are the ones on offer.
    assert client.get("/templates").json()["templates"] == [BLANK, DEFAULT, FIXTURE]


def test_c01_create_vendor_and_create_pop_preview_on_the_blank_skeleton(client: TestClient) -> None:
    state = open_session(client, template=BLANK)
    session_id = state["session_id"]

    vendor = preview(client, session_id, op("create_profile", pipeline_profile_id="first_profile"),
                     FIRST_VENDOR)
    assert vendor_of(vendor["document"]["parsed"], "v_first")["products"][0]["product_id"] == "p_first"
    assert "E_WORLD_MISSING_VENDOR" not in error_codes(vendor["validation"])
    assert "vendor:v_first" in vendor["graph_diff"]["nodes_added"]

    pop = preview(client, session_id, FIRST_POP)
    assert pop_of(pop["document"]["parsed"], "pop_first")["pop_count"] == 100
    assert "pop:pop_first" in pop["graph_diff"]["nodes_added"]
    assert any(row["path"].startswith("world.pops") for row in pop["diff"])

    both = preview(client, session_id, op("create_profile", pipeline_profile_id="first_profile"),
                   FIRST_VENDOR, FIRST_POP)
    parsed = both["document"]["parsed"]
    assert vendor_of(parsed, "v_first") is not None and pop_of(parsed, "pop_first") is not None
    codes = error_codes(both["validation"])
    assert "E_WORLD_MISSING_VENDOR" not in codes and "E_WORLD_MISSING_POP" not in codes
    assert both["valid"] == both["validation"]["valid"]

    # Three previews, and the skeleton is still the skeleton.
    after = get_state(client, session_id)
    assert after["document"]["yaml_text"] == state["document"]["yaml_text"]
    assert after["revision"] == 0 and after["undo_depth"] == 0 and after["dirty"] is False
    assert len(after["pending_previews"]) == 3


def test_c01_a_generic_product_names_the_profile_the_skeleton_still_lacks(client: TestClient) -> None:
    """Spec 97 class rules: a GenericProduct binds a profile when the world has
    a pipeline, and `create_product` for such a class is refused until the
    profile exists. The refusal says what is missing."""
    state = open_session(client, template=BLANK)
    refused = refusal(client, state["session_id"], FIRST_VENDOR)
    assert refused["operation"] == "create_vendor"
    assert "first_profile" in refused["message"] or "pipeline_profile_id" in refused["message"]
    assert_unchanged(client, state)


def test_c01_an_empty_session_and_a_yaml_text_can_be_opened(client: TestClient) -> None:
    empty = open_session(client)
    assert empty["source"]["kind"] == "empty"
    assert empty["document"]["parses"] is True and empty["document"]["parsed"] == {}
    assert empty["valid"] is False

    text = DEFAULT_WORLD.read_text(encoding="utf-8")
    from_text = open_session(client, yaml_text=text)
    assert from_text["document"]["yaml_text"] == text
    assert from_text["valid"] is True

    response = client.post("/session/open", json={"template": "no_such_template"})
    assert response.status_code == 400 and response.json()["reason"] == "unknown_template"
    response = client.post("/session/open", json={"template": BLANK, "yaml_text": "a: 1"})
    assert response.status_code == 400 and response.json()["ok"] is False
    assert client.get("/session/sess_missing").status_code == 404


def test_c01_an_empty_session_is_completed_through_operations_alone(client: TestClient) -> None:
    """Spec 97 §Scope: named operations for every authorable section. Nothing
    of the document has to be typed: the sections the blank skeleton ships are
    the ones the document operations write."""
    state = open_session(client)
    session_id = state["session_id"]
    state = edit(
        client, session_id,
        op("set_scenario", seed=1, market_id="market_local_v0", start_date="2026-01-01"),
        op("set_simulation", tick_wall_clock_base_ms=10000, intake_window_ms=9500,
           debug_history_max_ticks=30, debug_history_default_ticks=7, count_rounding_mode="half_up",
           amount_rounding_mode="half_up", amount_scale_dp=2),
        op("set_control_defaults", accepting_onboard=True, accepting_transact=True),
        op("set_money", default_currency="USD", amount_rounding_mode="half_up", enforce_money_object=True),
        op("create_pipeline"))
    parsed = state["document"]["parsed"]
    assert parsed["scenario"]["id"] == "prototype_vendor_pop_v1"
    assert parsed["simulation"]["agent_method_order"] == ["Onboard", "Transact"]
    assert parsed["simulation"]["agent_iteration_policy"] == "stable_sorted_ids"
    assert parsed["pipeline"] == {"pipeline_schema_version": "v3_runtime", "pipeline_profiles": []}
    for batch in KIT_WORLD_BATCHES:
        state = edit(client, session_id, *batch)
    assert state["valid"] is True, state["validation"]["errors"]
    exported = client.post(f"/session/{session_id}/export")
    assert exported.status_code == 200, exported.text
    # It is the world the same batches build on the blank_v3 template.
    twin = build_kit_world(client)
    assert yaml.safe_load(exported.json()["normalized_yaml"])["world"] == yaml.safe_load(
        client.post(f"/session/{twin['session_id']}/export").json()["normalized_yaml"])["world"]


# ====================================================================== 2
# Every operation in the catalog can be previewed on
# configs/prototype_v3_runtime_example.yaml or refused with a named reason.
#
# One batch per catalog entry, on the default world. The outcome is
#   "valid"            previewed, and the loader accepts the proposed document;
#   "E_..."            previewed; the edit leaves that hard error for the author;
#   "refused:<reason>" the batch cannot be applied, and the refusal names why.
# The operation the entry is for is the last one of its batch; what comes
# before it builds what the default world does not have (it ships no calendar
# and no region, some rows are unique per Pop, and a vendor keeps a product).

D_ALPHA_V, D_ALPHA = "vendor_alpha", "prod_prepaid_alpha"
D_BETA_V, D_BETA = "vendor_beta", "prod_prepaid_beta"
D_BANK_V, D_BANK = "vendor_proto_bank", "prod_proto_bank_deposits"
D_ACQUIRER_V, D_ACQUIRING = "vendor_acquirer_row", "prod_acquiring"
D_SCHEME_V, D_SCHEME_ACCESS = "vendor_scheme", "prod_scheme_access"
D_CHANNEL, D_RAIL = "prod_card_acceptance", "prod_bank_transfer"
D_POP = "pop_main"
P_ISSUER, P_SCHEME, P_PROCESSOR = "prepaid_card_pipeline", "scheme_access_pipeline", "processor_services_pipeline"
P_ACCEPT, P_ACQUIRER, P_RAIL = "card_acceptance_pipeline", "acquiring_pipeline", "funding_rail_pipeline"

_CAL = op("create_calendar", calendar_id="cal_north", weekend_profile="sat_sun")
_REG = op("create_region", region_id="region_north", calendar_id="cal_north", label="North")
_GROCERY = {"geography": "domestic", "category": "grocery", "presence": "in_person"}
_TRAVEL = {"geography": "overseas", "category": "travel", "presence": "in_person"}
_CORRESPONDENT = "correspondent_product"


def _sink_roles(vendor_id: str, product_id: str) -> dict[str, Any]:
    """The two roles a sink profile of the default world resolves on its product."""
    return {"self_agent": {"agent_id": vendor_id}, "self_product": {"product_id": product_id}}


_BETA_SECOND_PRODUCT = op(
    "create_product", vendor_id=D_BETA_V, product_id="prod_beta_second", product_label="Beta second",
    product_class="SinkProduct", pipeline_profile_id=P_ACQUIRER,
    entity_roles=_sink_roles(D_BETA_V, "prod_beta_second"), default_product_role="self_product")
_NEW_POP = op(
    "create_pop", pop_id="pop_north", pop_label="North segment", pop_count=500, daily_onboard=0.05,
    daily_active=0.3, daily_transact_amount=12, refund_to_purchase_ratio=0.01,
    own_funds={"opening_amount": 50, "daily_income": 5},
    spending_needs=[{**_GROCERY, "share": 1.0, "avg_ticket": 9}])
_PROBE_CONTAINER = {"container_ref": "probe_container", "path_pattern": "[Container][{self_product}][Probe]"}
_PROBE_FEE = {
    "pipeline_profile_id": P_SCHEME, "sequence_id": "scheme_fee_sequence", "fee_id": "fee_probe",
    "trigger_ids": ["Purchase-Clearing-Scheme"], "beneficiary_role": "self_agent",
    "beneficiary_product_role": "self_product", "payer_role": "ctx.instrument",
    "settlement_value_date_policy": "next_month_day_plus_x", "settlement_value_date_offset_days": 5,
    "count_cost": {"amount": 0.02, "currency": "USD"}}
_PROBE_DEMAND = {
    "pipeline_profile_id": P_SCHEME, "sequence_id": "scheme_settlement_demand_sequence",
    "settlement_demand_id": "sd_probe", "trigger_ids": ["Refund-Clearing-Scheme"],
    "creditor_role": "ctx.instrument", "debtor_role": "self_agent",
    "invoice_issue_date_policy": "same_day", "payment_due_date_policy": "same_day",
    "amount_percentage": 0.5}

# The kits on the default world: a second bank, rail, issuer and channel beside
# the shipped ones, under ids of this file.
_K_PATH_SINK = op(
    "kit_path_sink", vendor_id="v_switch", product_id="p_switch", pipeline_profile_id="switch_profile",
    forwards=[{"intent_id": "Switch-Purchase", "outgoing_intent_id": "Purchase"},
              {"intent_id": "Switch-Refund", "outgoing_intent_id": "Refund"}],
    destination_role="ctx.instrument")
_K_FOUR_PARTY = op(
    "kit_four_party_card_path",
    channel=dict(vendor_id=MARKET_V, product_id=MARKET, pipeline_profile_id=MARKET_PROFILE,
                 accepted_instrument_classes=[PREPAID], message_pattern="dual_message",
                 capture_delay_days=1, served_needs=[NEED],
                 coding_table={"default": {"mcc": "5422", "threeds_rate": 0.0}}),
    acquirer=dict(vendor_id="v_acq", product_id="p_acq", pipeline_profile_id="acq_profile"),
    # The scheme settles purchases and refunds: its container opening is a
    # money fact the author always gives (spec 97 §Settlement in the four-party kit).
    scheme=dict(vendor_id="v_net", product_id="p_net", pipeline_profile_id="net_profile",
                settlement_opening_amount=0),
    processor=dict(vendor_id="v_proc", product_id="p_proc", pipeline_profile_id="proc_profile"),
    instrument_profile_id=P_ISSUER)

CATALOG_CASES: dict[str, tuple[list[dict[str, Any]], str]] = {
    # ---- document and scenario
    "set_scenario": ([op("set_scenario", seed=7, start_date="2026-03-01")], "valid"),
    "set_simulation": ([op("set_simulation", debug_history_default_ticks=5)], "valid"),
    "set_control_defaults": ([op("set_control_defaults", accepting_onboard=False)], "valid"),
    "set_money": ([op("set_money", amount_rounding_mode="half_even")], "valid"),
    "set_currency_catalog": ([op("set_currency_catalog",
                                 path="configs/reference/currency_catalog_iso4217.yaml", format="yaml")],
                             "valid"),
    "set_fx": ([op("set_fx", source_policy="local_only",
                   local_file={"enabled": True, "path": "configs/reference/fx_rates_local_example.yaml",
                               "format": "yaml"})], "valid"),
    "set_mal": ([op("set_mal", mal_id="REST", mal_label="Rest of the market")], "valid"),
    # ---- calendars and regions
    "create_calendar": ([_CAL], "valid"),
    "update_calendar": ([_CAL, op("update_calendar", calendar_id="cal_north", weekend_profile="fri_sat")],
                        "valid"),
    "delete_calendar": ([_CAL, op("create_calendar", calendar_id="cal_spare"),
                         op("delete_calendar", calendar_id="cal_spare")], "valid"),
    "create_region": ([_CAL, _REG], "valid"),
    "update_region": ([_CAL, _REG, op("update_region", region_id="region_north", label="The north")],
                      "valid"),
    "delete_region": ([_CAL, _REG, op("delete_region", region_id="region_north")], "valid"),
    "set_vendor_region": ([_CAL, _REG, op("set_vendor_region", vendor_id=D_ALPHA_V,
                                          region_id="region_north")], "valid"),
    "set_pop_region": ([_CAL, _REG, op("set_pop_region", pop_id=D_POP, region_id="region_north")],
                       "valid"),
    # ---- vendors and products
    "create_vendor": ([op("create_vendor", vendor_id="vendor_acquirer_north", vendor_label="Acquirers (north)",
                          product={"product_id": "prod_acquiring_north", "product_label": "Acquiring north",
                                   "product_class": "SinkProduct", "pipeline_profile_id": P_ACQUIRER,
                                   "entity_roles": _sink_roles("vendor_acquirer_north", "prod_acquiring_north"),
                                   "default_product_role": "self_product"})], "valid"),
    "update_vendor": ([op("update_vendor", vendor_id=D_ALPHA_V, vendor_label="Alpha")], "valid"),
    "delete_vendor": ([op("delete_vendor", vendor_id=D_BETA_V)], "refused:references_remain"),
    "clone_vendor": ([op("clone_vendor", vendor_id=D_ACQUIRER_V, new_vendor_id="vendor_acquirer_north",
                         product_id_map={D_ACQUIRING: "prod_acquiring_north"})], "valid"),
    "create_product": ([op("create_product", vendor_id=D_ACQUIRER_V, product_id="prod_acquiring_north",
                           product_label="Acquiring north", product_class="SinkProduct",
                           pipeline_profile_id=P_ACQUIRER,
                           entity_roles=_sink_roles(D_ACQUIRER_V, "prod_acquiring_north"),
                           default_product_role="self_product")], "valid"),
    "update_product": ([op("update_product", product_id=D_ALPHA, product_label="Alpha card")], "valid"),
    # A vendor keeps a product, so the issuer gets another one in the same batch.
    "delete_product": ([_BETA_SECOND_PRODUCT,
                        op("delete_product", product_id=D_BETA, on_reference="remove_dependents")], "valid"),
    "clone_product": ([op("clone_product", product_id=D_ACQUIRING, new_product_id="prod_acquiring_spare")],
                      "valid"),
    "bind_pipeline_profile": ([op("bind_pipeline_profile", product_id=D_ACQUIRING,
                                  pipeline_profile_id=P_PROCESSOR)], "valid"),
    "set_role_binding": ([op("set_role_binding", product_id=D_ACQUIRING, role="scheme_partner",
                             selector={"agent_id": D_SCHEME_V, "product_id": D_SCHEME_ACCESS})], "valid"),
    # Applied: a draft may be invalid, and the loader names what the edit left open.
    "clear_role_binding": ([op("clear_role_binding", product_id=D_ALPHA, role="funding_rail_product")],
                           "E_FUNDING_RAIL_UNBOUND"),
    "set_default_product_role": ([op("set_default_product_role", product_id=D_ALPHA,
                                     default_product_role="self_agent")], "valid"),
    "set_container_opening": ([op("set_container_opening", product_id=D_SCHEME_ACCESS,
                                  container_ref="scheme_settlement_container", opening_amount=500.0)],
                              "valid"),
    "clear_container_opening": ([op("clear_container_opening", product_id=D_ALPHA,
                                    container_ref="customer_funds_cash_container")], "valid"),
    "set_product_claim": ([op("set_product_claim", product_id=D_ALPHA, claim_ref="reserve",
                              custodian_role=_CORRESPONDENT)], "valid"),
    "clear_product_claim": ([op("clear_product_claim", product_id=D_ALPHA, claim_ref="settlement",
                                custodian_role=_CORRESPONDENT)], "refused:references_remain"),
    "set_settlement_claim_ref": ([op("set_settlement_claim_ref", product_id=D_ALPHA,
                                     custodian_role=_CORRESPONDENT, claim_ref="no_such_claim")],
                                 "refused:missing_companion"),
    "set_fee_claim_ref": ([op("set_fee_claim_ref", product_id=D_ALPHA, custodian_role=_CORRESPONDENT,
                              claim_ref="settlement")], "valid"),
    "set_deposit_opening": ([op("set_deposit_opening", product_id=D_BANK, holder_id=D_ALPHA,
                                claim_ref="fees", opening_amount=14000.0)], "valid"),
    "clear_deposit_opening": ([op("clear_deposit_opening", product_id=D_BANK, holder_id=D_ALPHA,
                                  claim_ref="fees")], "valid"),
    # ---- Pops
    "create_pop": ([_NEW_POP], "valid"),
    "update_pop": ([op("update_pop", pop_id=D_POP, pop_label="Main segment", daily_active=0.5)], "valid"),
    # The only Pop of the world: the delete is applied and the loader says what is now missing.
    "delete_pop": ([op("delete_pop", pop_id=D_POP, on_reference="remove_dependents")],
                   "E_WORLD_MISSING_POP"),
    # A clone of a banked Pop does not copy its opening row (spec 97): alone it is refused.
    "clone_pop": ([op("clone_pop", pop_id=D_POP, new_pop_id="pop_twin")], "refused:missing_companion"),
    "set_own_funds": ([op("set_own_funds", pop_id=D_POP, daily_income=31)], "valid"),
    "bind_pop_custodian": ([_NEW_POP, op("bind_pop_custodian", pop_id="pop_north",
                                         custodian_product={"vendor_id": D_BANK_V, "product_id": D_BANK},
                                         cash_share=1)], "valid"),
    # No banked Pop is left, and the shipped rail still bills `load_payer`.
    "unbind_pop_custodian": ([op("unbind_pop_custodian", pop_id=D_POP)], "E_POP_SETTLEMENT_INVALID"),
    "create_spending_need": ([op("update_spending_need", pop_id=D_POP, **_GROCERY, share=0.3),
                              op("create_spending_need", pop_id=D_POP, geography="domestic",
                                 category="pharmacy", presence="in_person", share=0.1, avg_ticket=9)],
                             "valid"),
    "update_spending_need": ([op("update_spending_need", pop_id=D_POP, **_GROCERY, share=0.35),
                              op("update_spending_need", pop_id=D_POP, **_TRAVEL, share=0.2)], "valid"),
    "delete_spending_need": ([op("update_spending_need", pop_id=D_POP, **_GROCERY, share=0.55),
                              op("delete_spending_need", pop_id=D_POP, **_TRAVEL)], "valid"),
    "create_product_link": ([op("delete_product_link", pop_id=D_POP, product_id=D_BETA),
                             op("create_product_link", pop_id=D_POP, product_id=D_BETA,
                                load_target_amount=50, loads_per_month=1, opening_balance=0)], "valid"),
    "update_product_link": ([op("update_product_link", pop_id=D_POP, product_id=D_ALPHA,
                                loads_per_month=4, load_target_amount=150)], "valid"),
    "delete_product_link": ([op("delete_product_link", pop_id=D_POP, product_id=D_BETA)], "valid"),
    "create_channel_link": ([op("delete_channel_link", pop_id=D_POP, product_id=D_CHANNEL),
                             op("create_channel_link", pop_id=D_POP, product_id=D_CHANNEL, spend_share=0.8)],
                            "valid"),
    "update_channel_link": ([op("update_channel_link", pop_id=D_POP, product_id=D_CHANNEL, spend_share=0.7)],
                            "valid"),
    "delete_channel_link": ([op("delete_channel_link", pop_id=D_POP, product_id=D_CHANNEL)], "valid"),
    # ---- pipeline profiles
    "create_pipeline": ([op("create_pipeline")], "refused:nothing_to_change"),
    "create_profile": ([op("create_profile", pipeline_profile_id="probe_pipeline")], "valid"),
    "clone_profile": ([op("clone_profile", pipeline_profile_id=P_ISSUER,
                          new_pipeline_profile_id="issuer_copy")], "valid"),
    "delete_profile": ([op("delete_profile", pipeline_profile_id=P_ACQUIRER)], "refused:references_remain"),
    "add_intent": ([op("add_intent", pipeline_profile_id=P_SCHEME, intent_id="Probe-Intent")], "valid"),
    "update_intent": ([op("update_intent", pipeline_profile_id=P_ACCEPT, intent_id="Spend-Clearing",
                          destinations=[{"destination_role": "acquirer_product",
                                         "outgoing_intent_id": "Purchase-Presentment"}])], "valid"),
    "delete_intent": ([op("delete_intent", pipeline_profile_id=P_ISSUER, intent_id="Onboard",
                          on_reference="remove_dependents")], "valid"),
    "add_destination": ([op("add_intent", pipeline_profile_id=P_SCHEME, intent_id="Probe-Intent"),
                         op("add_destination", pipeline_profile_id=P_SCHEME, intent_id="Probe-Intent",
                            destination_role="ctx.instrument.processor_services_product",
                            outgoing_intent_id="Probe-Out")], "valid"),
    "update_destination": ([op("update_destination", pipeline_profile_id=P_ACCEPT, intent_id="Spend-Clearing",
                               destination_role="acquirer_product", outgoing_intent_id="Purchase-Presentment",
                               clear=["value_date_offset_days"])], "valid"),
    "delete_destination": ([op("delete_destination", pipeline_profile_id=P_ACCEPT, intent_id="Return-Clearing",
                               index=0)], "valid"),
    "add_ledger": ([op("add_ledger", pipeline_profile_id=P_SCHEME, ledger_ref="probe_ledger",
                       path_pattern="[Probe][{self_product}]")], "valid"),
    "update_ledger": ([op("update_ledger", pipeline_profile_id=P_SCHEME, ledger_ref="scheme_fee_receivable",
                          normal_side="debit")], "valid"),
    "delete_ledger": ([op("delete_ledger", pipeline_profile_id=P_ISSUER, ledger_ref="customer_funds")],
                      "refused:references_remain"),
    "add_posting_rule": ([op("add_posting_rule", pipeline_profile_id=P_SCHEME,
                             trigger_id="Purchase-Clearing-Scheme", source_ledger_ref="scheme_fee_receivable",
                             destination_ledger_ref="scheme_fee_receivable")], "valid"),
    "update_posting_rule": ([op("update_posting_rule", pipeline_profile_id=P_SCHEME,
                                trigger_id="fee_scheme_access", value_date_offset_days=6)], "valid"),
    "delete_posting_rule": ([op("delete_posting_rule", pipeline_profile_id=P_SCHEME,
                                trigger_id="fee_scheme_access_refund")], "valid"),
    "add_container": ([op("add_container", pipeline_profile_id=P_SCHEME, **_PROBE_CONTAINER)], "valid"),
    "update_container": ([op("update_container", pipeline_profile_id=P_SCHEME,
                             container_ref="scheme_settlement_container",
                             path_pattern="[Container][{self_product}][Settlement-2]")], "valid"),
    "delete_container": ([op("delete_container", pipeline_profile_id=P_RAIL,
                             container_ref="rail_settlement_container")], "refused:references_remain"),
    "add_asset_transfer": ([op("add_asset_transfer", pipeline_profile_id=P_ISSUER,
                               trigger_id="Refund-Clearing-Issuer",
                               source_claim={"custodian_role": _CORRESPONDENT, "claim_ref": "settlement"},
                               destination_claim={"custodian_role": _CORRESPONDENT, "claim_ref": "fees"})],
                           "valid"),
    "update_asset_transfer": ([op("update_asset_transfer", pipeline_profile_id=P_ISSUER,
                                  trigger_id="fee_issuer_cardholder_2pct", clear=["value_date_offset_days"])],
                              "valid"),
    "delete_asset_transfer": ([op("delete_asset_transfer", pipeline_profile_id=P_ISSUER,
                                  trigger_id="fee_issuer_cardholder_2pct")], "valid"),
    "add_fee_sequence": ([op("add_fee_sequence", pipeline_profile_id=P_SCHEME,
                             sequence_id="probe_fee_sequence")], "valid"),
    "delete_fee_sequence": ([op("delete_fee_sequence", pipeline_profile_id=P_PROCESSOR,
                                sequence_id="processor_fee_sequence", on_reference="cascade")], "valid"),
    "add_fee": ([op("add_fee", **_PROBE_FEE)], "valid"),
    "update_fee": ([op("update_fee", pipeline_profile_id=P_SCHEME, fee_id="fee_scheme_access",
                       amount_percentage=0.002)], "valid"),
    "delete_fee": ([op("delete_fee", pipeline_profile_id=P_SCHEME, fee_id="fee_scheme_access_refund",
                       on_reference="remove_dependents")], "valid"),
    "add_settlement_demand_sequence": ([op("add_settlement_demand_sequence", pipeline_profile_id=P_SCHEME,
                                           sequence_id="probe_demand_sequence")], "valid"),
    "delete_settlement_demand_sequence": ([op("delete_settlement_demand_sequence", pipeline_profile_id=P_SCHEME,
                                              sequence_id="scheme_settlement_demand_sequence")], "valid"),
    "add_settlement_demand": ([op("add_settlement_demand", **_PROBE_DEMAND)], "valid"),
    "update_settlement_demand": ([op("update_settlement_demand", pipeline_profile_id=P_SCHEME,
                                     settlement_demand_id="sd_scheme_refund_clearing", netting=False)],
                                 "valid"),
    "delete_settlement_demand": ([op("delete_settlement_demand", pipeline_profile_id=P_SCHEME,
                                     settlement_demand_id="sd_scheme_refund_clearing")], "valid"),
    "add_payment_policy": ([op("add_container", pipeline_profile_id=P_ACQUIRER, **_PROBE_CONTAINER),
                            op("add_payment_policy", pipeline_profile_id=P_ACQUIRER,
                               applies_to_category="fee", source_container_ref="probe_container")], "valid"),
    "update_payment_policy": ([op("update_payment_policy", pipeline_profile_id=P_SCHEME,
                                  applies_to_category="fee", grace_ticks=2)], "valid"),
    # The scheme receives its fees where this policy points (ADR-0008 decision 81).
    "delete_payment_policy": ([op("delete_payment_policy", pipeline_profile_id=P_SCHEME,
                                  applies_to_category="fee")], "E_CREDITOR_RECEIPT_MISSING"),
    "add_ledger_map": ([op("add_ledger_map", pipeline_profile_id=P_SCHEME, ledger_ref="scheme_fee_receivable",
                           container_ref="scheme_settlement_container", mapping_mode="aggregate")], "valid"),
    "update_ledger_map": ([op("update_ledger_map", pipeline_profile_id=P_ISSUER, ledger_ref="settlement_funds",
                              mapping_mode="one_to_one")], "valid"),
    "delete_ledger_map": ([op("delete_ledger_map", pipeline_profile_id=P_ISSUER,
                              ledger_ref="settlement_funds")], "valid"),
    "add_non_payment_step": ([op("add_non_payment_step", pipeline_profile_id=P_SCHEME,
                                 fee_id="fee_scheme_access_refund", event_type="warning",
                                 date_policy="same_day", text="Second notice.")], "valid"),
    "update_non_payment_step": ([op("update_non_payment_step", pipeline_profile_id=P_SCHEME,
                                    fee_id="fee_scheme_access", index=2, date_offset_days=25)], "valid"),
    "delete_non_payment_step": ([op("delete_non_payment_step", pipeline_profile_id=P_SCHEME,
                                    settlement_demand_id="sd_scheme_purchase_clearing", index=0)], "valid"),
    # ---- pricing
    "set_fee_price": ([op("set_fee_price", pipeline_profile_id=P_SCHEME, fee_id="fee_scheme_access",
                          amount_percentage=0.002)], "valid"),
    "set_demand_price": ([op("set_demand_price", pipeline_profile_id=P_SCHEME,
                             settlement_demand_id="sd_scheme_refund_clearing", amount_percentage=0.9)],
                         "valid"),
    "set_fee_parties": ([op("set_fee_parties", pipeline_profile_id=P_SCHEME, fee_id="fee_scheme_access",
                            payer_role="ctx.upstream")], "valid"),
    # The Pop of the default world is banked, so the load debtor must stay the load payer.
    "set_demand_parties": ([op("set_demand_parties", pipeline_profile_id=P_RAIL,
                               settlement_demand_id="sd_load_pop_to_rail", debtor_role="ctx.pop")],
                           "E_POP_SETTLEMENT_INVALID"),
    "set_demand_netting": ([op("set_demand_netting", pipeline_profile_id=P_SCHEME,
                               settlement_demand_id="sd_scheme_purchase_clearing", netting=False)], "valid"),
    "set_payment_terms": ([op("set_payment_terms", pipeline_profile_id=P_SCHEME, fee_id="fee_scheme_access",
                              payment_due_date_offset_days=7)], "valid"),
    "set_non_payment_sequence": ([op("set_non_payment_sequence", pipeline_profile_id=P_PROCESSOR,
                                     fee_id="fee_processor_services", remove=True)], "valid"),
    # ---- rename
    "rename_vendor": ([op("rename_vendor", vendor_id=D_ALPHA_V, new_vendor_id="vendor_one")], "valid"),
    "rename_product": ([op("rename_product", product_id=D_ALPHA, new_product_id="prod_one")], "valid"),
    "rename_pop": ([op("rename_pop", pop_id=D_POP, new_pop_id="pop_one")], "valid"),
    "rename_profile": ([op("rename_profile", pipeline_profile_id=P_ISSUER,
                           new_pipeline_profile_id="issuer_pipeline")], "valid"),
    "rename_fee": ([op("rename_fee", pipeline_profile_id=P_SCHEME, fee_id="fee_scheme_access",
                       new_fee_id="fee_scheme")], "valid"),
    "rename_demand": ([op("rename_demand", pipeline_profile_id=P_SCHEME,
                          settlement_demand_id="sd_scheme_purchase_clearing",
                          new_settlement_demand_id="sd_scheme_purchases")], "valid"),
    "rename_ledger": ([op("rename_ledger", pipeline_profile_id=P_SCHEME, ledger_ref="scheme_fee_receivable",
                          new_ledger_ref="scheme_receivable")], "valid"),
    "rename_container": ([op("rename_container", pipeline_profile_id=P_SCHEME,
                             container_ref="scheme_settlement_container", new_container_ref="scheme_vault")],
                         "valid"),
    # ---- kits
    "kit_custodian_bank": ([KIT_CUSTODIAN], "valid"),
    "kit_funding_rail": ([KIT_RAIL], "valid"),
    "kit_prepaid_issuer": ([{"op": "kit_prepaid_issuer", "args": {
        **KIT_ISSUER["args"], "funding_rail_product": {"product_id": D_RAIL},
        "correspondent_product": {"product_id": D_BANK}, "top_up_backing_cash": True}}], "valid"),
    "kit_path_sink": ([_K_PATH_SINK], "valid"),
    "kit_channel": ([KIT_CHANNEL], "valid"),
    "kit_four_party_card_path": ([_K_FOUR_PARTY], "valid"),
    # The Pop of the default world is banked already: the kit says so and changes nothing.
    "kit_bank_pop": ([op("kit_bank_pop", pop_id=D_POP, custodian_product={"product_id": D_BANK},
                         cash_share=0.5)], "refused:id_in_use"),
    "kit_attach_instrument": ([_NEW_POP, op("kit_attach_instrument", pop_id="pop_north", product_id=D_ALPHA,
                                            load_target_amount=30, opening_balance=0, loads_per_month=2)],
                              "valid"),
    "kit_attach_channel": ([_NEW_POP, op("kit_attach_channel", pop_id="pop_north", product_id=D_CHANNEL,
                                         spend_share=0.5)], "valid"),
}


def _catalog(client: TestClient, session_id: str) -> dict[str, Any]:
    response = client.get(f"/session/{session_id}/operations")
    assert response.status_code == 200, response.text
    return response.json()


def _catalog_names(catalog: dict[str, Any]) -> list[str]:
    return [entry["name"] for entry in catalog["operations"] + catalog["kits"]]


def test_c02_the_table_covers_exactly_the_catalog(client: TestClient) -> None:
    """A new operation without an entry below fails here."""
    state = open_session(client, template=DEFAULT)
    names = _catalog_names(_catalog(client, state["session_id"]))
    assert len(names) == len(set(names))
    assert sorted(CATALOG_CASES) == sorted(names)
    # The REST catalog is the registry: there is one catalog.
    assert sorted(names) == sorted(spec.name for spec in registry.all_specs())
    for name, (batch, outcome) in CATALOG_CASES.items():
        assert batch[-1]["op"] == name, f"the entry of {name} must end with {name}"
        assert outcome == "valid" or outcome.startswith("E_") or outcome.startswith("refused:")


def test_c02_the_catalog_names_what_the_spec_requires(client: TestClient) -> None:
    """Spec 97 §Session API: name, arguments, required companions, and the
    validation codes the operation is written to satisfy; every mandatory
    operation of §Operation catalog and every kit of §Kits is in it."""
    state = open_session(client, template=DEFAULT)
    catalog = _catalog(client, state["session_id"])
    for entry in catalog["operations"] + catalog["kits"]:
        assert entry["name"] and entry["summary"]
        assert entry["arguments"]["type"] == "object"
        assert set(entry["arguments"]["required"]) <= set(entry["arguments"]["properties"])
        assert isinstance(entry["required_companions"], list)
        assert isinstance(entry["validation_codes"], list)
        assert all(code.startswith(("E_", "W_")) for code in entry["validation_codes"])
    names = set(_catalog_names(catalog))
    missing = sorted(SPEC_OPERATIONS - names)
    assert not missing, f"spec 97 operations missing from the catalog: {missing}"
    assert {entry["name"] for entry in catalog["kits"]} == set(SPEC_KITS)
    assert not any(entry["kit"] for entry in catalog["operations"])
    # The delete operations take on_reference, default refuse (spec 97 §Delete).
    by_name = {entry["name"]: entry for entry in catalog["operations"]}
    for name in SPEC_GUIDED_DELETES:
        on_reference = by_name[name]["arguments"]["properties"]["on_reference"]
        # `delete_pop` does not offer rebind (spec 97 §Delete).
        paths = ["remove_dependents", "cascade"] if name == "delete_pop" else [
            "rebind", "remove_dependents", "cascade"]
        assert on_reference["enum"] == ["refuse", *paths]
        assert on_reference["default"] == "refuse"
        assert "on_reference" not in by_name[name]["arguments"]["required"]
    # A suggested id is a helper of the catalog and is unused in the document.
    suggested = catalog["helpers"]["suggested_ids"]
    parsed = state["document"]["parsed"]
    assert vendor_of(parsed, suggested["vendor_id"]) is None
    assert product_of(parsed, suggested["product_id"]) is None
    assert pop_of(parsed, suggested["pop_id"]) is None
    assert profile_of(parsed, suggested["pipeline_profile_id"]) is None
    # The retired fields are not offered anywhere (spec 97 §Pops).
    text = json.dumps(catalog["operations"] + catalog["kits"])
    for retired in ("daily_load", "daily_withdraw", "daily_transact_count"):
        assert retired not in text


def _spec_operations() -> set[str]:
    """The operation names of the tables of spec 97 §Operation catalog."""
    families = {
        "calendar": "create update delete", "region": "create update delete",
        "intent": "add update delete", "destination": "add update delete",
        "ledger": "add update delete", "posting_rule": "add update delete",
        "container": "add update delete", "asset_transfer": "add update delete",
        "fee_sequence": "add delete", "fee": "add update delete",
        "settlement_demand_sequence": "add delete", "settlement_demand": "add update delete",
        "payment_policy": "add update delete", "ledger_map": "add update delete",
        "non_payment_step": "add update delete", "profile": "create clone delete rename",
        "spending_need": "create update delete", "product_link": "create update delete",
        "channel_link": "create update delete", "vendor": "create update delete clone rename",
        "product": "create update delete clone rename", "pop": "create update delete clone rename",
    }
    names = {f"{verb}_{noun}" for noun, verbs in families.items() for verb in verbs.split()}
    names |= set("""
        set_scenario set_simulation set_control_defaults set_money set_currency_catalog set_fx set_mal
        set_vendor_region set_pop_region bind_pipeline_profile set_role_binding clear_role_binding
        set_default_product_role set_container_opening clear_container_opening set_product_claim
        set_settlement_claim_ref set_fee_claim_ref set_deposit_opening clear_deposit_opening
        set_own_funds bind_pop_custodian unbind_pop_custodian create_pipeline
        set_fee_price set_demand_price set_fee_parties set_demand_parties set_demand_netting
        set_payment_terms set_non_payment_sequence
        rename_fee rename_demand rename_ledger rename_container
    """.split())
    return names


SPEC_OPERATIONS = _spec_operations()
#: The deletes spec 97 says follow §Delete.
SPEC_GUIDED_DELETES = ("delete_calendar", "delete_region", "delete_vendor", "delete_product",
                       "delete_pop", "delete_profile")


@pytest.fixture(scope="module")
def default_session() -> Iterator[tuple[TestClient, dict[str, Any]]]:
    """One session on the default world for the whole table: a preview never
    changes it, which the last test of the group checks."""
    client = TestClient(app)
    response = client.post("/session/open", json={"template": DEFAULT})
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["valid"] is True
    _KEPT_OPEN.add(state["session_id"])
    yield client, state
    _KEPT_OPEN.discard(state["session_id"])
    store.close(state["session_id"], on_dirty="discard")


@pytest.mark.parametrize("name", sorted(CATALOG_CASES))
def test_c02_every_operation_previews_or_is_refused_on_the_default_world(
        default_session: tuple[TestClient, dict[str, Any]], name: str) -> None:
    client, opened = default_session
    session_id = opened["session_id"]
    batch, outcome = CATALOG_CASES[name]

    response = post_preview(client, session_id, *batch)
    body = response.json()
    # The criterion: previewed, or refused with a named reason. Nothing else.
    assert response.status_code in (200, 422), response.text
    if response.status_code == 422:
        assert body["ok"] is False and body["reason"] == "operation_refused"
        refused = body["refusal"]
        assert isinstance(refused["reason"], str) and refused["reason"].strip()
        assert refused["message"].strip()
        assert refused["operation"] == name or refused["from_kit"] == name
        assert "preview_id" not in body
        assert outcome == f"refused:{refused['reason']}", refused
    else:
        assert body["preview_id"] and body["base_revision"] == opened["revision"]
        assert body["document"]["parses"] is True
        # The proposed text is the proposed object, serialized.
        assert yaml.safe_load(body["document"]["yaml_text"]) == body["document"]["parsed"]
        # The preview shows the batch as submitted and as expanded to primitives.
        assert body["operations"] == batch
        expanded = body["expanded_operations"]
        assert expanded and all(not registry.get_spec(entry["op"]).kit for entry in expanded)
        if registry.get_spec(name).kit:
            assert any(entry["from_kit"] for entry in expanded)
        else:
            assert name in [entry["op"] for entry in expanded]
        assert body["document"]["parsed"] != opened["document"]["parsed"], f"{name} changed nothing"
        assert body["diff"], f"{name}: a preview names the fields the batch changes"
        # The recorded shapes (handoff 105 item 9, ADR-0012 decisions 34 and 38):
        # every note says which operation wrote it, every companion entry
        # says its kind, and the list of withheld fixes is always there.
        for note in body["notes"]:
            for key in ("kind", "message", "operation"):
                assert isinstance(note[key], str) and note[key].strip(), (name, note)
            assert registry.get_spec(note["operation"]) is not None, (name, note)
            # The kit the operation ran in: this kit, or a kit this kit applies.
            assert "from_kit" in note, (name, note)
            assert note["from_kit"] is None or registry.get_spec(note["from_kit"]).kit, (name, note)
            if not any(registry.get_spec(entry["op"]).kit for entry in batch):
                assert note["from_kit"] is None, (name, note)
                assert note["operation"] in [entry["op"] for entry in batch], (name, note)
        for entry in body["companion_fixes"]:
            assert set(entry) == {"fix_id", "kind", "code", "text", "operations"}, (name, entry)
            assert entry["kind"] in ("fix", "offer"), (name, entry)
        assert isinstance(body["withheld_fixes"], list)
        for entry in body["withheld_fixes"]:
            assert set(entry) == {"code", "reason", "text"}, (name, entry)
        codes = error_codes(body["validation"])
        assert body["valid"] is (not codes)
        if outcome == "valid":
            assert codes == [], body["validation"]["errors"]
        else:
            assert outcome.startswith("E_"), f"{name} previewed; the table expected {outcome}"
            assert outcome in codes, codes

    # The session document is unchanged by the preview, applied or refused.
    after = get_state(client, session_id)
    assert after["document"]["yaml_text"] == opened["document"]["yaml_text"]
    assert after["revision"] == opened["revision"] and after["undo_depth"] == 0
    assert after["dirty"] is False


@pytest.mark.parametrize("name", sorted(CATALOG_CASES))
def test_c02_an_operation_without_its_required_arguments_is_refused_by_name(
        default_session: tuple[TestClient, dict[str, Any]], name: str) -> None:
    client, opened = default_session
    spec = registry.get_spec(name)
    response = post_preview(client, opened["session_id"], {"op": name, "args": {}})
    assert response.status_code == 422, response.text
    refused = response.json()["refusal"]
    assert refused["operation"] == name and refused["index"] == 0
    assert refused["reason"].strip() and refused["message"].strip()
    if spec.required:
        assert refused["reason"] == "missing_argument"
        assert refused["details"]["missing"] == list(spec.required)
    # An argument the operation does not declare is refused too, not dropped.
    response = post_preview(client, opened["session_id"], {"op": name, "args": {"no_such_argument": 1}})
    assert response.status_code == 422
    assert response.json()["refusal"]["reason"] == "unknown_argument"


def test_c02_the_session_document_is_unchanged_after_the_whole_table(
        default_session: tuple[TestClient, dict[str, Any]]) -> None:
    client, opened = default_session
    after = get_state(client, opened["session_id"])
    assert after["document"]["yaml_text"] == opened["document"]["yaml_text"]
    assert after["document"]["yaml_text"] == DEFAULT_WORLD.read_text(encoding="utf-8")
    assert after["document"]["parsed"] == opened["document"]["parsed"]
    assert after["revision"] == 0 and after["undo_depth"] == 0 and after["redo_depth"] == 0
    assert after["dirty"] is False and after["valid"] is True
    assert after["validation"] == opened["validation"]
    assert after["analysis"] == opened["analysis"]


# ====================================================================== 3
# kit_prepaid_issuer, kit_custodian_bank, kit_funding_rail, kit_channel and
# kit_bank_pop, applied to a skeleton that already has the parties those kits
# depend on, produce a document the loader accepts after the matching links
# and openings are set.


def test_c03_the_kits_build_a_world_the_loader_accepts_and_it_exports(client: TestClient) -> None:
    state = open_session(client, template=BLANK)
    session_id = state["session_id"]
    assert state["valid"] is False
    applied_kits: list[str] = []

    for batch in KIT_WORLD_BATCHES:
        before = get_state(client, session_id)
        body = preview(client, session_id, *batch)
        # A kit is previewed as the primitives it expands to (spec 97 §Kits).
        for operation in batch:
            if operation["op"].startswith("kit_"):
                expanded = [e for e in body["expanded_operations"] if e["from_kit"] == operation["op"]]
                assert expanded, f"{operation['op']} previews its expanded batch"
                assert all(registry.get_spec(e["op"]) is not None and not registry.get_spec(e["op"]).kit
                           for e in expanded)
                applied_kits.append(operation["op"])
        assert_unchanged_but_for_previews(client, before)
        state = confirm(client, session_id, body["preview_id"])
        assert state["document"]["yaml_text"] == body["document"]["yaml_text"]

    assert applied_kits == ["kit_custodian_bank", "kit_funding_rail", "kit_prepaid_issuer",
                            "kit_channel", "kit_bank_pop"]
    assert state["valid"] is True and state["validation"]["valid"] is True, state["validation"]["errors"]
    assert state["validation"]["errors"] == []
    assert state["undo_depth"] == len(KIT_WORLD_BATCHES)

    # The parties are the ones the kits were asked for, under the ids given.
    parsed = state["document"]["parsed"]
    assert product_of(parsed, BANK)["product_class"] == "CustodianProduct"
    assert product_of(parsed, CARD)["product_class"] == PREPAID
    assert product_of(parsed, MARKET)["product_class"] == "SinkChannelProduct"
    assert product_of(parsed, RAIL)["product_class"] == "SinkProduct"
    rowers = pop_of(parsed, ROWERS)
    assert rowers["own_funds"]["custodian_product"]["product_id"] == BANK
    assert rowers["own_funds"]["cash_share"] == 0.5
    # The opening the banked Pop needs: (1 - cash_share) x opening_amount x pop_count.
    rows = [row for row in product_of(parsed, BANK)["deposit_opening_balances"] if row["holder_id"] == ROWERS]
    assert len(rows) == 1 and rows[0]["opening_amount"] == pytest.approx(0.5 * 80 * 400)
    assert [link["product_id"] for link in rowers["product_links"]] == [CARD]
    assert [link["product_id"] for link in rowers["channel_links"]] == [MARKET]

    # POST /validate says the same, and the export loads in the simulation loader.
    assert validate_text(client, state["document"]["yaml_text"])["valid"] is True
    exported = client.post(f"/session/{session_id}/export")
    assert exported.status_code == 200, exported.text
    config, warnings = load_config_from_string(exported.json()["normalized_yaml"])
    assert sorted(vendor.vendor_id for vendor in config.world.vendor_agents) == sorted(
        [BANK_V, RAIL_V, ISSUER_V, MARKET_V])
    assert [pop.pop_id for pop in config.world.pops] == [ROWERS]
    # The row is the claim the loaded Pop holds at its custodian.
    assert rows[0]["claim_ref"] == config.world.pops[0].own_funds.claim_ref
    assert [w for w in warnings if "ROUTE_MISSES_INSTRUMENT" in str(w)] == []


def assert_unchanged_but_for_previews(client: TestClient, before: dict[str, Any]) -> None:
    after = get_state(client, before["session_id"])
    assert after["document"]["yaml_text"] == before["document"]["yaml_text"]
    assert after["revision"] == before["revision"] and after["undo_depth"] == before["undo_depth"]


def test_c03_a_kit_names_the_money_it_opens(client: TestClient) -> None:
    """Spec 97 §Kits: a kit that opens money names, in the preview, the
    profile and field, the holder, the opening amount, the payment source and
    the runtime resolution."""
    state = build_kit_world(client, upto=2)
    body = preview(client, state["session_id"], KIT_ISSUER)
    facts = body["money_facts"]
    assert facts
    for fact in facts:
        for key in ("amount", "profile_and_field", "holder", "payment_source", "runtime_resolution"):
            assert isinstance(fact[key], str) and fact[key].strip(), (key, fact)
        assert "opening_amount" in fact
    named = {fact["amount"] for fact in facts}
    assert {"Issuer settlement claim", "Issuer fee claim", "Issuer customer-funds cash"} <= named
    claim = next(f for f in facts if f["amount"] == "Issuer settlement claim")
    assert CARD in claim["holder"]


def test_c03_a_kit_without_a_party_it_depends_on_is_refused(client: TestClient) -> None:
    """The issuer kit on the bare skeleton: there is no rail and no bank yet."""
    state = open_session(client, template=BLANK)
    refused = refusal(client, state["session_id"], KIT_ISSUER)
    assert refused["operation"] == "kit_prepaid_issuer" or refused["from_kit"] == "kit_prepaid_issuer"
    assert RAIL in refused["message"] or BANK in refused["message"]
    assert_unchanged(client, state)


# ====================================================================== 4
# Preview of a batch that omits a Pop claim opening row returns
# E_POP_CLAIM_OPENING_INVALID or the kit's missing-fact refusal, and the
# session document is unchanged.


def _assert_names_the_missing_claim_opening(response: httpx.Response) -> str:
    """Either answer of the criterion. Returns which one it was."""
    body = response.json()
    if response.status_code == 200:
        assert "E_POP_CLAIM_OPENING_INVALID" in error_codes(body["validation"]), body["validation"]
        assert body["valid"] is False
        return "loader_code"
    assert response.status_code == 422, response.text
    refused = body["refusal"]
    assert refused["reason"] in ("missing_companion", "missing_money_fact"), refused
    told = json.dumps(refused)
    assert "E_POP_CLAIM_OPENING_INVALID" in told or "set_deposit_opening" in told \
        or "cash_share" in told, refused
    return "refusal"


def test_c04_banking_a_pop_without_its_claim_opening_row(client: TestClient) -> None:
    state = build_kit_world(client, upto=5)  # bank, rail, issuer, channel and the Pop, unbanked
    session_id = state["session_id"]
    assert pop_of(state["document"]["parsed"], ROWERS)["own_funds"].get("custodian_product") is None

    # The primitive without the opening row its cash_share requires.
    bind = op("bind_pop_custodian", pop_id=ROWERS, custodian_product={"product_id": BANK}, cash_share=0.5)
    response = post_preview(client, session_id, bind)
    _assert_names_the_missing_claim_opening(response)
    assert_document_unchanged(client, state)

    # The same batch with the row is previewed and the code is gone.
    whole = preview(client, session_id, bind, op(
        "set_deposit_opening", product_id=BANK, holder_id=ROWERS, claim_ref="own_funds",
        opening_amount=0.5 * 80 * 400, currency="USD"))
    assert "E_POP_CLAIM_OPENING_INVALID" not in error_codes(whole["validation"])
    # A wrong amount in that row is the loader's to name.
    wrong = post_preview(client, session_id, bind, op(
        "set_deposit_opening", product_id=BANK, holder_id=ROWERS, claim_ref="own_funds",
        opening_amount=1.0, currency="USD"))
    _assert_names_the_missing_claim_opening(wrong)
    assert_document_unchanged(client, state)


def test_c04_the_kit_refuses_a_missing_fact_by_name(client: TestClient) -> None:
    state = build_kit_world(client, upto=5)
    session_id = state["session_id"]
    refused = refusal(client, session_id, op("kit_bank_pop", pop_id=ROWERS,
                                             custodian_product={"product_id": BANK}))
    assert refused["reason"] == "missing_money_fact"
    assert refused["operation"] == "kit_bank_pop"
    assert "cash_share" in refused["details"]["missing"]
    assert "cash_share" in refused["message"]
    assert_unchanged(client, state)

    refused = refusal(client, session_id, op("kit_bank_pop", pop_id=ROWERS, cash_share=0.5))
    assert refused["reason"] == "missing_money_fact"
    assert "custodian_product" in refused["details"]["missing"]
    assert_unchanged(client, state)


def test_c04_removing_the_claim_opening_row_of_a_banked_pop(client: TestClient) -> None:
    """On the default world, whose Pop is banked with a claim: the batch that
    leaves that Pop without its opening row."""
    state = open_session(client, template=DEFAULT)
    response = post_preview(client, state["session_id"], op(
        "clear_deposit_opening", product_id=D_BANK, holder_id=D_POP, claim_ref="own_funds"))
    _assert_names_the_missing_claim_opening(response)
    assert_document_unchanged(client, state)
    assert get_state(client, state["session_id"])["valid"] is True


def assert_document_unchanged(client: TestClient, before: dict[str, Any]) -> None:
    after = get_state(client, before["session_id"])
    assert after["document"]["yaml_text"] == before["document"]["yaml_text"]
    assert after["document"]["parsed"] == before["document"]["parsed"]
    assert after["revision"] == before["revision"] and after["undo_depth"] == before["undo_depth"]
    assert after["validation"] == before["validation"]


# ====================================================================== 5
# Confirming a preview updates the graph. Undo restores the previous graph and
# YAML.

NEW_VENDOR = op(
    "create_vendor", vendor_id="vendor_acquirer_north", vendor_label="Acquirers (north)",
    product={"product_id": "prod_acquiring_north", "product_label": "Acquiring north",
             "product_class": "SinkProduct", "pipeline_profile_id": P_ACQUIRER,
             "entity_roles": _sink_roles("vendor_acquirer_north", "prod_acquiring_north"),
             "default_product_role": "self_product"})


def test_c05_confirm_updates_the_graph_and_undo_and_redo_restore_it(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    vendor_node, product_node = "vendor:vendor_acquirer_north", "product:vendor_acquirer_north/prod_acquiring_north"
    assert vendor_node not in node_ids(opened["analysis"])

    body = preview(client, session_id, NEW_VENDOR)
    assert {vendor_node, product_node} <= set(body["graph_diff"]["nodes_added"])
    assert body["graph_diff"]["nodes_removed"] == []
    # The preview shows the proposed graph; the session still shows the old one.
    assert vendor_node in node_ids(body["analysis"])
    assert get_state(client, session_id)["analysis"] == opened["analysis"]

    applied = confirm(client, session_id, body["preview_id"])
    assert {vendor_node, product_node} <= node_ids(applied["analysis"])
    assert applied["analysis"] == body["analysis"]
    assert applied["document"]["yaml_text"] == body["document"]["yaml_text"]
    assert applied["document"]["yaml_text"] != opened["document"]["yaml_text"]
    assert applied["revision"] == opened["revision"] + 1
    assert applied["undo_depth"] == 1 and applied["redo_depth"] == 0 and applied["dirty"] is True
    assert get_state(client, session_id)["analysis"] == applied["analysis"]

    undone = client.post(f"/session/{session_id}/undo")
    assert undone.status_code == 200, undone.text
    undone = undone.json()
    assert undone["document"]["yaml_text"] == opened["document"]["yaml_text"]  # byte-equal
    assert undone["document"]["parsed"] == opened["document"]["parsed"]
    assert undone["analysis"] == opened["analysis"]
    assert undone["validation"] == opened["validation"]
    assert vendor_node not in node_ids(undone["analysis"])
    assert undone["undo_depth"] == 0 and undone["redo_depth"] == 1 and undone["dirty"] is False

    redone = client.post(f"/session/{session_id}/redo")
    assert redone.status_code == 200, redone.text
    redone = redone.json()
    assert redone["document"]["yaml_text"] == applied["document"]["yaml_text"]
    assert redone["analysis"] == applied["analysis"]
    assert {vendor_node, product_node} <= node_ids(redone["analysis"])
    assert redone["undo_depth"] == 1 and redone["redo_depth"] == 0

    # Nothing left to redo; and after an undo, nothing left to undo.
    again = client.post(f"/session/{session_id}/redo")
    assert again.status_code == 409 and again.json()["reason"] == "nothing_to_redo"
    assert client.post(f"/session/{session_id}/undo").status_code == 200
    again = client.post(f"/session/{session_id}/undo")
    assert again.status_code == 409 and again.json()["reason"] == "nothing_to_undo"


def test_c05_undo_walks_back_several_batches_and_a_new_batch_clears_redo(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    texts = [opened["document"]["yaml_text"]]
    graphs = [opened["analysis"]]
    for batch in ([NEW_VENDOR], [_NEW_POP], [op("delete_channel_link", pop_id=D_POP, product_id=D_CHANNEL)]):
        state = edit(client, session_id, *batch)
        texts.append(state["document"]["yaml_text"])
        graphs.append(state["analysis"])
    assert len(set(texts)) == 4
    for expected_text, expected_graph in zip(reversed(texts[:-1]), reversed(graphs[:-1])):
        state = client.post(f"/session/{session_id}/undo").json()
        assert state["document"]["yaml_text"] == expected_text
        assert state["analysis"] == expected_graph
    assert state["redo_depth"] == 3
    state = edit(client, session_id, op("set_scenario", seed=99))
    assert state["redo_depth"] == 0 and state["undo_depth"] == 1


# ====================================================================== 6
# rename_product on an instrument updates Pop links, role bindings, and
# custodian opening holder_id rows that named it.


def _occurrences(value: Any, needle: str) -> int:
    """How many string values anywhere in the document equal `needle`."""
    if isinstance(value, dict):
        return sum(_occurrences(v, needle) for v in value.values())
    if isinstance(value, list):
        return sum(_occurrences(v, needle) for v in value)
    return 1 if value == needle else 0


def _names_of_product(doc: dict[str, Any], product_id: str) -> dict[str, list[str]]:
    """Where a product is named: Pop links, role bindings, custodian opening rows."""
    links = [pop["pop_id"] for pop in doc["world"]["pops"]
             for link in pop.get("product_links", []) if link["product_id"] == product_id]
    bindings, openings = [], []
    for vendor in doc["world"]["vendor_agents"]:
        for product in vendor["products"]:
            roles = (product.get("pipeline_role_bindings") or {}).get("entity_roles") or {}
            bindings += [f"{product['product_id']}.{role}" for role, selector in roles.items()
                         if selector.get("product_id") == product_id]
            openings += [f"{product['product_id']}:{row['claim_ref']}"
                         for row in product.get("deposit_opening_balances") or []
                         if row["holder_id"] == product_id]
    return {"links": links, "bindings": bindings, "openings": openings}


@pytest.mark.parametrize("template", [DEFAULT, FIXTURE])
def test_c06_rename_product_rewrites_links_bindings_and_opening_rows(client: TestClient, template: str) -> None:
    opened = open_session(client, template=template)
    session_id = opened["session_id"]
    before = opened["document"]["parsed"]
    assert opened["valid"] is True
    # The instrument of the template: a prepaid product a Pop holds.
    old = next(link["product_id"] for pop in before["world"]["pops"] for link in pop["product_links"])
    assert product_of(before, old)["product_class"] == PREPAID
    new = "prod_renamed_card"
    named = _names_of_product(before, old)
    assert named["links"] and named["bindings"] and named["openings"], named
    assert f"{old}.product_role" in named["bindings"]  # the product's own role binding names it too

    body = preview(client, session_id, op("rename_product", product_id=old, new_product_id=new))
    after = confirm(client, session_id, body["preview_id"])["document"]["parsed"]

    assert product_of(after, old) is None
    renamed = product_of(after, new)
    assert renamed is not None and renamed["product_label"] == product_of(before, old)["product_label"]
    # Every Pop link, every role binding and every opening row that named it names the new id.
    now = _names_of_product(after, new)
    assert now["links"] == named["links"]
    assert now["bindings"] == [b.replace(f"{old}.", f"{new}.") for b in named["bindings"]]
    assert now["openings"] == named["openings"]
    assert _names_of_product(after, old) == {"links": [], "bindings": [], "openings": []}
    assert _occurrences(after, old) == 0
    assert _occurrences(after, new) == _occurrences(before, old)
    # Nothing else moved: the rename is the only difference.
    assert json.loads(json.dumps(before).replace(f'"{old}"', f'"{new}"')) == after
    # The loader would have reported a missed reference.
    state = get_state(client, session_id)
    assert state["valid"] is True, state["validation"]["errors"]
    assert f"product:{product_vendor(after, new)}/{new}" in node_ids(state["analysis"])

    # A rename that would collide with an existing id is refused.
    other = next(p["product_id"] for v in after["world"]["vendor_agents"] for p in v["products"]
                 if p["product_id"] != new)
    refused = refusal(client, session_id, op("rename_product", product_id=new, new_product_id=other))
    assert refused["reason"] == "id_in_use"


def product_vendor(doc: dict[str, Any], product_id: str) -> str:
    return next(v["vendor_id"] for v in doc["world"]["vendor_agents"]
                for p in v["products"] if p["product_id"] == product_id)


def test_c06_rename_product_rewrites_a_pops_custodian_binding(client: TestClient) -> None:
    """Spec 97 §Rename: also `custodian_product.product_id`."""
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    state = edit(client, session_id, op("rename_product", product_id=D_BANK, new_product_id="prod_vault"))
    parsed = state["document"]["parsed"]
    assert pop_of(parsed, D_POP)["own_funds"]["custodian_product"]["product_id"] == "prod_vault"
    assert product_of(parsed, D_ALPHA)["pipeline_role_bindings"]["entity_roles"][_CORRESPONDENT] == {
        "product_id": "prod_vault"}
    assert _occurrences(parsed, D_BANK) == 0
    assert state["valid"] is True, state["validation"]["errors"]


# ====================================================================== 7
# On a vendor with two products, delete_product with default on_reference is
# refused while a Pop link names the product, and the refusal lists that link.
# The same delete previewed with remove_dependents lists the link it will
# remove. Confirm applies that batch. Undo restores the product and the link.

_LINK_PATH = f"world.pops[{D_POP}].product_links[{D_BETA_V}/{D_BETA}]"


def test_c07_guided_delete_of_a_product_a_pop_link_names(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    # A vendor keeps at least one product, so the issuer gets a second one first.
    ready = edit(client, session_id, _BETA_SECOND_PRODUCT)
    before = ready["document"]["parsed"]
    assert [l["product_id"] for l in pop_of(before, D_POP)["product_links"]] == [D_ALPHA, D_BETA]

    # Default on_reference: refused, and the refusal lists the link.
    refused = refusal(client, session_id, op("delete_product", product_id=D_BETA))
    assert refused["reason"] == "references_remain" and refused["operation"] == "delete_product"
    references = refused["details"]["references"]
    link = [r for r in references if r["kind"] == "product_link"]
    assert len(link) == 1
    assert link[0]["path"] == _LINK_PATH
    assert link[0]["owner"] == {"kind": "pop", "id": D_POP}
    assert link[0]["target"] == {"vendor_id": D_BETA_V, "product_id": D_BETA}
    assert _LINK_PATH in refused["message"]
    # The vendor keeps its other product, so the dependents can be removed.
    assert {"cancel", "remove_dependents", "cascade"} <= set(refused["details"]["choices"])
    assert "remove_dependents" not in refused["details"]["unavailable"]
    assert refused["details"]["also_deletes"] == []
    # Explicit `refuse` is the default.
    assert refusal(client, session_id, op("delete_product", product_id=D_BETA, on_reference="refuse")
                   )["details"]["references"] == references
    assert_document_unchanged(client, ready)

    # remove_dependents: the preview lists the link it will remove, and removes nothing yet.
    body = preview(client, session_id, op("delete_product", product_id=D_BETA, on_reference="remove_dependents"))
    removed = {row["path"]: row for row in body["removed"]}
    assert _LINK_PATH in removed
    assert removed[_LINK_PATH]["kind"] == "product_link"
    target = next(row for row in body["removed"] if row["kind"] == "product")
    assert D_BETA in target["id"] and target["operation"] == "delete_product"
    # Everything the refusal listed is either removed or was rebound: nothing is silent.
    assert {r["path"] for r in references} <= set(removed)
    assert_document_unchanged(client, ready)

    # Confirm applies that batch.
    applied = confirm(client, session_id, body["preview_id"])
    after = applied["document"]["parsed"]
    assert product_of(after, D_BETA) is None
    assert [l["product_id"] for l in pop_of(after, D_POP)["product_links"]] == [D_ALPHA]
    assert _occurrences(after, D_BETA) == 0
    assert [p["product_id"] for p in vendor_of(after, D_BETA_V)["products"]] == ["prod_beta_second"]
    assert f"product:{D_BETA_V}/{D_BETA}" not in node_ids(applied["analysis"])
    # The parties that can stand without the dependents stay.
    assert pop_of(after, D_POP) is not None and product_of(after, D_BANK) is not None

    # Undo restores the product and the link.
    undone = client.post(f"/session/{session_id}/undo").json()
    assert undone["document"]["yaml_text"] == ready["document"]["yaml_text"]
    restored = undone["document"]["parsed"]
    assert product_of(restored, D_BETA) == product_of(before, D_BETA)
    assert pop_of(restored, D_POP)["product_links"] == pop_of(before, D_POP)["product_links"]
    assert f"product:{D_BETA_V}/{D_BETA}" in node_ids(undone["analysis"])


# ===================================================================== 28
# On configs/prototype_v3_runtime_example.yaml unchanged, deleting a linked
# product offers cascade and shows rebind and remove_dependents as unavailable
# with the reason. The cascade preview lists the vendor. Confirm removes both
# and undo restores both.


def test_c28_cascade_on_a_last_product_also_deletes_the_vendor(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    before = opened["document"]["parsed"]
    assert opened["document"]["yaml_text"] == DEFAULT_WORLD.read_text(encoding="utf-8")
    assert [p["product_id"] for p in vendor_of(before, D_BETA_V)["products"]] == [D_BETA]

    # The default delete is refused, lists the link, and says which paths can be used.
    refused = refusal(client, session_id, op("delete_product", product_id=D_BETA))
    assert refused["reason"] == "references_remain" and refused["operation"] == "delete_product"
    details = refused["details"]
    assert _LINK_PATH in {r["path"] for r in details["references"]}
    assert details["choices"] == ["cancel", "cascade"]
    assert set(details["unavailable"]) == {"rebind", "remove_dependents"}
    for path in ("rebind", "remove_dependents"):
        why = details["unavailable"][path]
        assert f"'{D_BETA}' is the last product of vendor '{D_BETA_V}'" in why
        assert "a vendor keeps at least one product" in why
        assert "adds another product to the vendor or deletes the vendor" in why
    assert details["also_deletes"] == [{"kind": "vendor", "vendor_id": D_BETA_V}]
    assert_unchanged(client, opened)

    # A path that cannot be used is refused when asked for, and offers cascade.
    # A rebind is refused the same way whatever its map: none can stand.
    asked_for = (
        {"on_reference": "remove_dependents"},
        {"on_reference": "rebind"},
        {"on_reference": "rebind", "rebind_map": {"*": {"product_id": D_ALPHA}}},
        {"on_reference": "rebind", "rebind_map": {"*": {"product_id": "no_such_product"}}},
    )
    for extra in asked_for:
        again = refusal(client, session_id, op("delete_product", product_id=D_BETA, **extra))
        assert again["operation"] == "delete_product"
        assert again["reason"] == "would_leave_vendor_without_product", (extra, again)
        assert again["details"]["choices"] == ["cancel", "cascade"]
        assert set(again["details"]["unavailable"]) == {"rebind", "remove_dependents"}
        for why in again["details"]["unavailable"].values():
            assert f"'{D_BETA}' is the last product of vendor '{D_BETA_V}'" in why
        assert again["details"]["also_deletes"] == [{"kind": "vendor", "vendor_id": D_BETA_V}]
        assert again["details"]["references"] == details["references"]
    assert_unchanged(client, opened)

    # The cascade preview lists the vendor, and removes nothing yet.
    body = preview(client, session_id, op("delete_product", product_id=D_BETA, on_reference="cascade"))
    listed = [(row["kind"], row["id"]) for row in body["removed"]]
    assert listed[0] == ("product", f"{D_BETA_V}/{D_BETA}")
    assert ("vendor", D_BETA_V) in listed
    vendor_row = next(row for row in body["removed"] if row["kind"] == "vendor")
    assert vendor_row["path"] == f"world.vendor_agents[{D_BETA_V}]"
    assert vendor_row["why"] and vendor_row["operation"] == "delete_product"
    assert _LINK_PATH in {row["path"] for row in body["removed"]}
    assert {r["path"] for r in details["references"]} <= {row["path"] for row in body["removed"]}
    assert f"vendor:{D_BETA_V}" in body["graph_diff"]["nodes_removed"]
    assert f"product:{D_BETA_V}/{D_BETA}" in body["graph_diff"]["nodes_removed"]
    assert_unchanged_but_for_previews(client, opened)

    # Confirm removes both.
    applied = confirm(client, session_id, body["preview_id"])
    after = applied["document"]["parsed"]
    assert vendor_of(after, D_BETA_V) is None and product_of(after, D_BETA) is None
    assert _occurrences(after, D_BETA) == 0 and _occurrences(after, D_BETA_V) == 0
    assert [l["product_id"] for l in pop_of(after, D_POP)["product_links"]] == [D_ALPHA]
    assert f"vendor:{D_BETA_V}" not in node_ids(applied["analysis"])
    assert applied["valid"] is True, applied["validation"]["errors"]

    # Undo restores both.
    undone = client.post(f"/session/{session_id}/undo").json()
    assert undone["document"]["yaml_text"] == opened["document"]["yaml_text"]
    restored = undone["document"]["parsed"]
    assert vendor_of(restored, D_BETA_V) == vendor_of(before, D_BETA_V)
    assert pop_of(restored, D_POP)["product_links"] == pop_of(before, D_POP)["product_links"]
    assert {f"vendor:{D_BETA_V}", f"product:{D_BETA_V}/{D_BETA}"} <= node_ids(undone["analysis"])


def test_c28_a_last_product_stays_deletable_on_the_other_paths_inside_a_batch(client: TestClient) -> None:
    """Spec 97 §Delete: the other paths are refused unless the same batch adds
    another product to the vendor or deletes the vendor."""
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    remove = op("delete_product", product_id=D_BETA, on_reference="remove_dependents")
    body = preview(client, session_id, _BETA_SECOND_PRODUCT, remove)
    parsed = body["document"]["parsed"]
    assert product_of(parsed, D_BETA) is None
    assert [p["product_id"] for p in vendor_of(parsed, D_BETA_V)["products"]] == ["prod_beta_second"]
    assert ("vendor", D_BETA_V) not in [(row["kind"], row["id"]) for row in body["removed"]]
    body = preview(client, session_id, remove, op("delete_vendor", vendor_id=D_BETA_V))
    assert vendor_of(body["document"]["parsed"], D_BETA_V) is None
    assert_unchanged_but_for_previews(client, opened)


# ===================================================================== 30
# delete_pop on a banked Pop does not offer rebind.


def test_c30_delete_pop_on_a_banked_pop_does_not_offer_rebind(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    own = pop_of(opened["document"]["parsed"], D_POP)["own_funds"]
    assert own["custodian_product"]["product_id"] == D_BANK and own["cash_share"] < 1  # a banked Pop
    row_path = (f"world.vendor_agents[{D_BANK_V}].products[{D_BANK}]"
                f".deposit_opening_balances[{D_POP}/own_funds]")

    refused = refusal(client, session_id, op("delete_pop", pop_id=D_POP))
    assert refused["reason"] == "references_remain"
    assert [r["path"] for r in refused["details"]["references"]] == [row_path]
    assert refused["details"]["choices"] == ["cancel", "remove_dependents", "cascade"]
    assert "rebind" not in refused["details"]["unavailable"]

    # The catalog entry of delete_pop does not offer it; the other deletes do.
    entries = {e["name"]: e for e in client.get(f"/session/{session_id}/operations").json()["operations"]}
    arguments = entries["delete_pop"]["arguments"]["properties"]
    assert arguments["on_reference"]["enum"] == ["refuse", "remove_dependents", "cascade"]
    assert "rebind_map" not in arguments
    assert "rebind" in entries["delete_product"]["arguments"]["properties"]["on_reference"]["enum"]

    # A call that asks for it is refused with a named reason.
    for extra in ({}, {"rebind_map": {"*": {"pop_id": "pop_nobody"}}}):
        asked = refusal(client, session_id, op("delete_pop", pop_id=D_POP, on_reference="rebind", **extra))
        assert asked["reason"] == "rebind_not_offered" and asked["operation"] == "delete_pop"
        assert "remove_dependents removes the Pop's opening row" in asked["message"]
    assert_unchanged(client, opened)

    # remove_dependents removes the row.
    body = preview(client, session_id, op("delete_pop", pop_id=D_POP, on_reference="remove_dependents"))
    assert {(row["kind"], row["path"]) for row in body["removed"]} == {
        ("pop", f"world.pops[{D_POP}]"), ("deposit_opening", row_path)}
    bank = product_of(body["document"]["parsed"], D_BANK)
    assert D_POP not in [row["holder_id"] for row in bank["deposit_opening_balances"]]
    assert body["rebound"] == []
    assert_unchanged_but_for_previews(client, opened)


def test_c07_cascade_lists_every_entity_it_removes(client: TestClient) -> None:
    """Spec 97 §Delete: a vendor's products go with the vendor, and the
    preview lists every entity the cascade will remove."""
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    refused = refusal(client, session_id, op("delete_vendor", vendor_id=D_BETA_V))
    assert refused["reason"] == "references_remain"
    assert _LINK_PATH in {r["path"] for r in refused["details"]["references"]}
    body = preview(client, session_id, op("delete_vendor", vendor_id=D_BETA_V, on_reference="cascade"))
    kinds = [(row["kind"], row["id"]) for row in body["removed"]]
    assert ("vendor", D_BETA_V) in kinds
    assert any(kind == "product" and D_BETA in entity_id for kind, entity_id in kinds)
    assert _LINK_PATH in {row["path"] for row in body["removed"]}
    assert all(row["why"] for row in body["removed"])
    after = body["document"]["parsed"]
    assert vendor_of(after, D_BETA_V) is None and _occurrences(after, D_BETA) == 0
    assert f"vendor:{D_BETA_V}" in body["graph_diff"]["nodes_removed"]
    assert_unchanged_but_for_previews(client, opened)


# ====================================================================== 8
# Export is refused while any hard error remains, and succeeds after the
# author closes those errors. The exported YAML loads in the simulation loader.


def _export(client: TestClient, session_id: str) -> httpx.Response:
    return client.post(f"/session/{session_id}/export")


def _assert_export_refused(response: httpx.Response, *codes: str) -> None:
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["ok"] is False and body["reason"] == "export_refused"
    assert "normalized_yaml" not in body
    assert body["errors"], "the refusal carries the hard errors"
    for code in codes:
        assert code in [e["code"] for e in body["errors"]]


def test_c08_export_is_refused_until_the_blank_world_is_complete(client: TestClient) -> None:
    state = open_session(client, template=BLANK)
    session_id = state["session_id"]
    _assert_export_refused(_export(client, session_id), "E_WORLD_MISSING_VENDOR")

    for index, batch in enumerate(KIT_WORLD_BATCHES):
        state = edit(client, session_id, *batch)
        response = _export(client, session_id)
        if state["valid"]:
            assert response.status_code == 200, response.text
        else:
            # While any hard error remains: refused, with the same errors the session shows.
            _assert_export_refused(response)
            assert [e["code"] for e in response.json()["errors"]] == error_codes(state["validation"])
        assert state["exportable"] is state["valid"]
    assert state["valid"] is True, f"the world is complete after batch {index}"

    exported = _export(client, session_id)
    assert exported.status_code == 200, exported.text
    body = exported.json()
    assert body["ok"] is True and body["exported"] is True
    config, _ = load_config_from_string(body["normalized_yaml"])
    assert config.scenario.id == "prototype_vendor_pop_v1"
    assert [pop.pop_id for pop in config.world.pops] == [ROWERS]
    # The export is the document of the session, normalized: nothing was added or lost.
    assert yaml.safe_load(body["normalized_yaml"])["world"]["pops"][0]["pop_id"] == ROWERS
    assert client.post("/normalize", json={"yaml_text": state["document"]["yaml_text"]}).json()[
        "normalized_yaml"] == body["normalized_yaml"]


def test_c08_export_closes_and_reopens_with_one_hard_error(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    assert _export(client, session_id).status_code == 200

    broken = edit(client, session_id, op("clear_role_binding", product_id=D_ALPHA, role="funding_rail_product"))
    assert broken["valid"] is False and broken["exportable"] is False
    _assert_export_refused(_export(client, session_id), "E_FUNDING_RAIL_UNBOUND")
    # The refused export changed nothing.
    assert get_state(client, session_id)["document"]["yaml_text"] == broken["document"]["yaml_text"]

    fixed = edit(client, session_id, op("set_role_binding", product_id=D_ALPHA, role="funding_rail_product",
                                        selector={"product_id": D_RAIL}))
    assert fixed["valid"] is True and fixed["validation"]["errors"] == []
    exported = _export(client, session_id)
    assert exported.status_code == 200, exported.text
    config, _ = load_config_from_string(exported.json()["normalized_yaml"])
    assert len(config.world.vendor_agents) == 8


def test_c08_a_draft_that_does_not_parse_cannot_be_exported(client: TestClient) -> None:
    state = open_session(client, yaml_text="world: [unclosed")
    assert state["document"]["parses"] is False and state["valid"] is False
    _assert_export_refused(_export(client, state["session_id"]))
    response = post_preview(client, state["session_id"], op("set_scenario", seed=1))
    assert response.status_code == 409 and response.json()["reason"] == "document_unparsed"


# ====================================================================== 9
# The UI never reports a world valid when POST /validate does not.
#
# The UI reports what the session API returns, so every validity flag the
# service returns is compared with POST /validate on the same text.


def _assert_agrees_with_validate(client: TestClient, body: dict[str, Any]) -> bool:
    """`body` is a session state or a preview. Returns the validity it reports."""
    report = validate_text(client, body["document"]["yaml_text"])
    assert body["valid"] is report["valid"]
    assert body["validation"]["valid"] is report["valid"]
    assert error_codes(body["validation"]) == error_codes(report)
    assert [w["code"] for w in body["validation"]["warnings"]] == [w["code"] for w in report["warnings"]]
    assert body["validation"] == report
    if "preview_id" not in body:
        # A session state: every other route that reports on the draft says the same.
        assert body["exportable"] is report["valid"]
        session_id = body["session_id"]
        assert (client.post(f"/session/{session_id}/export").status_code == 200) is report["valid"]
        summary = client.get(f"/session/{session_id}/summary")
        if summary.status_code == 200:
            assert summary.json()["valid"] is report["valid"]
            assert [e["code"] for e in summary.json()["diagnostics"]["errors"]] == error_codes(report)
        explained = client.get(f"/session/{session_id}/diagnostic/E_WORLD_MISSING_POP")
        if explained.status_code == 200 and "valid" in explained.json():
            assert explained.json()["valid"] is report["valid"]
    return report["valid"]


def test_c09_the_service_reports_valid_only_when_post_validate_does(client: TestClient) -> None:
    seen: list[bool] = []

    # Blank skeleton, and the empty session: invalid.
    blank = open_session(client, template=BLANK)
    seen.append(_assert_agrees_with_validate(client, blank))
    seen.append(_assert_agrees_with_validate(client, open_session(client)))
    # A text that does not parse.
    seen.append(_assert_agrees_with_validate(client, open_session(client, yaml_text="world: [unclosed")))
    assert seen == [False, False, False]

    # Both shipped worlds: valid.
    for template in (DEFAULT, FIXTURE):
        assert _assert_agrees_with_validate(client, open_session(client, template=template)) is True

    # The default world through an invalid edit and back: previews and states.
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    breaking = preview(client, session_id, op("clear_role_binding", product_id=D_ALPHA,
                                              role="funding_rail_product"))
    assert _assert_agrees_with_validate(client, breaking) is False
    assert _assert_agrees_with_validate(client, get_state(client, session_id)) is True  # not applied yet
    assert _assert_agrees_with_validate(client, confirm(client, session_id, breaking["preview_id"])) is False
    assert _assert_agrees_with_validate(client, get_state(client, session_id)) is False
    listed = get_state(client, session_id)["pending_previews"]
    assert all(isinstance(p["valid"], bool) for p in listed)

    mending = preview(client, session_id, op("set_role_binding", product_id=D_ALPHA,
                                             role="funding_rail_product", selector={"product_id": D_RAIL}))
    assert _assert_agrees_with_validate(client, mending) is True
    assert _assert_agrees_with_validate(client, get_state(client, session_id)) is False  # still the draft
    assert get_state(client, session_id)["pending_previews"][-1]["valid"] is True
    assert _assert_agrees_with_validate(client, confirm(client, session_id, mending["preview_id"])) is True
    # Undo and redo re-evaluate: back to invalid, then valid again.
    assert _assert_agrees_with_validate(client, client.post(f"/session/{session_id}/undo").json()) is False
    assert _assert_agrees_with_validate(client, client.post(f"/session/{session_id}/redo").json()) is True


def test_c09_every_step_of_the_kit_world_agrees_with_post_validate(client: TestClient) -> None:
    state = open_session(client, template=BLANK)
    session_id = state["session_id"]
    reported: list[bool] = []
    for batch in KIT_WORLD_BATCHES:
        body = preview(client, session_id, *batch)
        _assert_agrees_with_validate(client, body)
        state = confirm(client, session_id, body["preview_id"])
        reported.append(_assert_agrees_with_validate(client, state))
    assert reported[0] is False and reported[-1] is True


# ===================================================================== 10
# The MCP tools can read the open session, preview a batch, and apply it only
# after confirmation. An unconfirmed apply is refused.
# (The stdio path and both SDK hosts: tests/test_world_builder_mcp.py.)


def test_c10_mcp_tools_read_preview_and_apply_only_after_confirmation(client: TestClient) -> None:
    # The draft the editor UI has open, read by the tools of the same process.
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    seed = opened["document"]["parsed"]["scenario"]["seed"]
    host = ToolHost()  # the process-wide store the REST routes use

    attached, is_error = host.call("open_session", {})
    assert not is_error and attached["session_id"] == session_id
    summary, is_error = host.call("get_world_summary", {"session_id": session_id})
    assert not is_error
    assert D_ALPHA in json.dumps(summary) and D_POP in json.dumps(summary)
    diagnostics, is_error = host.call("list_diagnostics", {"session_id": session_id})
    assert not is_error and diagnostics["valid"] is True
    catalog, is_error = host.call("list_operations", {"session_id": session_id})
    assert not is_error and "set_scenario" in json.dumps(catalog)

    proposed, is_error = host.call("preview_operations", {
        "session_id": session_id, "operations": [op("set_scenario", seed=seed + 1)]})
    assert not is_error and proposed["applied"] is False
    preview_id = proposed["preview_id"]
    assert get_state(client, session_id)["document"]["yaml_text"] == opened["document"]["yaml_text"]
    assert preview_id in [p["preview_id"] for p in get_state(client, session_id)["pending_previews"]]

    # An unconfirmed apply is refused, whatever stands in for the confirmation.
    for arguments in ({}, {"confirm": False}, {"confirm": "true"}, {"confirm": 1},
                      {"confirm_token": "not-the-token"}):
        refused, is_error = host.call("apply_preview", {
            "session_id": session_id, "preview_id": preview_id, **arguments})
        assert is_error, arguments
        assert refused["reason"] == "confirmation_required" and refused["applied"] is False, refused
        after = get_state(client, session_id)
        assert after["revision"] == opened["revision"] and after["undo_depth"] == 0
        assert after["document"]["yaml_text"] == opened["document"]["yaml_text"]

    applied, is_error = host.call("apply_preview", {
        "session_id": session_id, "preview_id": preview_id, "confirm": True})
    assert not is_error and applied["applied"] is True
    after = get_state(client, session_id)
    assert after["document"]["parsed"]["scenario"]["seed"] == seed + 1
    # The editor records the batch for undo, whoever applied it.
    assert after["undo_depth"] == 1 and after["revision"] == opened["revision"] + 1

    # The confirmation the editor UI issues for one preview is accepted in place of confirm.
    second, _ = host.call("preview_operations", {
        "session_id": session_id, "operations": [op("set_scenario", seed=seed + 2)]})
    token = client.post(f"/session/{session_id}/confirm-token", json={"preview_id": second["preview_id"]})
    assert token.status_code == 200, token.text
    applied, is_error = host.call("apply_preview", {
        "session_id": session_id, "preview_id": second["preview_id"],
        "confirm_token": token.json()["confirm_token"]})
    assert not is_error and applied["applied"] is True
    assert get_state(client, session_id)["document"]["parsed"]["scenario"]["seed"] == seed + 2


# ===================================================================== 11
# The in-app assistant, given a configured key, can propose set_fee_price on
# an existing fee. The proposal appears as a preview. The key does not appear
# in the exported YAML or in the service log.
# (In depth: tests/test_world_builder_assistant.py,
# test_criterion_11_assistant_proposes_set_fee_price_as_a_preview and
# test_key_is_in_no_response_export_draft_repr_or_log.)

ASSISTANT_KEY = "sk-editor-test-NEVER-SHOWN-91c2"


def _completion(message: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={
        "id": "chatcmpl-editor-test", "object": "chat.completion", "model": "fake-model",
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}]})


@pytest.fixture()
def model_endpoint(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[httpx.Request]]:
    """A fake OpenAI-compatible endpoint: answers the scripted messages in
    order, repeats the last one, and keeps every request. No request leaves
    the machine."""

    def install(*messages: dict[str, Any]) -> list[httpx.Request]:
        requests: list[httpx.Request] = []

        def answer(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return _completion(messages[min(len(requests), len(messages)) - 1])

        monkeypatch.setattr(assistant_adapter, "transport_factory", lambda: httpx.MockTransport(answer))
        return requests

    return install


def _connect_assistant(client: TestClient, session_id: str) -> httpx.Response:
    return client.post(f"/session/{session_id}/assistant/connect", json={
        "provider_kind": "openai_compatible", "base_url": "https://models.example.test/v1",
        "api_key": ASSISTANT_KEY, "model": "fake-model"})


def test_c11_the_assistant_proposes_set_fee_price_as_a_preview_and_the_key_stays_out(
        client: TestClient, model_endpoint: Callable[..., list[httpx.Request]],
        caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.DEBUG)
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    proposal = op("set_fee_price", pipeline_profile_id=P_SCHEME, fee_id="fee_scheme_access",
                  amount_percentage=0.0031)
    requests = model_endpoint(
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call_0", "type": "function",
            "function": {"name": "preview_operations", "arguments": json.dumps({"operations": [proposal]})}}]},
        {"role": "assistant", "content": "I previewed the new scheme fee. Confirm it in World Builder."})

    connected = _connect_assistant(client, session_id)
    assert connected.status_code == 200, connected.text
    assert ASSISTANT_KEY not in connected.text
    answer = client.post(f"/session/{session_id}/assistant/message",
                         json={"text": "Raise the scheme access fee to 0.31%."})
    assert answer.status_code == 200, answer.text
    assert ASSISTANT_KEY not in answer.text
    assert requests and requests[0].headers["authorization"] == f"Bearer {ASSISTANT_KEY}"

    # The proposal is a pending preview of the session; the draft is unchanged.
    body = answer.json()
    assert len(body["proposals"]) == 1
    preview_id = body["proposals"][0]["preview_id"]
    assert body["proposals"][0]["operations"] == ["set_fee_price"]
    state = get_state(client, session_id)
    assert ASSISTANT_KEY not in json.dumps(state)
    pending = {p["preview_id"]: p for p in state["pending_previews"]}
    assert pending[preview_id]["origin"] == "assistant"
    assert state["document"]["yaml_text"] == opened["document"]["yaml_text"]
    assert state["revision"] == opened["revision"] and state["undo_depth"] == 0
    shown = client.get(f"/session/{session_id}/preview/{preview_id}")
    assert shown.status_code == 200 and shown.json()["operations"] == [proposal]
    assert any("fee_scheme_access" in row["path"] for row in shown.json()["diff"])

    # The user confirms in World Builder; then the fee carries the new price.
    applied = confirm(client, session_id, preview_id)
    fees = [fee for sequence in profile_of(applied["document"]["parsed"], P_SCHEME)["fee_sequences"]
            for fee in sequence["fees"]]
    assert next(f for f in fees if f["fee_id"] == "fee_scheme_access")["amount_percentage"] == 0.0031

    # The key is in neither the export, the draft text, a saved draft, nor the log.
    exported = _export(client, session_id)
    assert exported.status_code == 200 and ASSISTANT_KEY not in exported.text
    assert ASSISTANT_KEY not in applied["document"]["yaml_text"]
    saved = client.post(f"/session/{session_id}/save", json={"label": "with assistant"}).json()
    assert ASSISTANT_KEY not in Path(saved["path"]).read_text(encoding="utf-8")
    assert ASSISTANT_KEY not in caplog.text
    assert all(ASSISTANT_KEY not in str(record.__dict__) for record in caplog.records)
    captured = capsys.readouterr()
    assert ASSISTANT_KEY not in captured.out and ASSISTANT_KEY not in captured.err


# ===================================================================== 12
# Disconnecting the assistant drops the key from the process.
# (In depth: tests/test_world_builder_assistant.py,
# test_criterion_12_disconnect_drops_the_key.)


def test_c12_disconnect_drops_the_key_from_the_process(
        client: TestClient, model_endpoint: Callable[..., list[httpx.Request]]) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    requests = model_endpoint({"role": "assistant", "content": "Hello."})
    assert _connect_assistant(client, session_id).status_code == 200
    assert client.post(f"/session/{session_id}/assistant/message", json={"text": "Hello."}).status_code == 200
    session = store.get(session_id)
    connection = session.assistant
    assert connection is not None
    assert get_state(client, session_id)["assistant"]["connected"] is True

    response = client.post(f"/session/{session_id}/assistant/disconnect")
    assert response.status_code == 200 and response.json()["connected"] is False

    # No object of the session still holds the key.
    assert session.assistant is None
    assert ASSISTANT_KEY not in _deep_repr(connection)
    assert ASSISTANT_KEY.encode() not in _deep_repr(connection).encode()
    assert ASSISTANT_KEY not in _deep_repr(session)
    assert get_state(client, session_id)["assistant"] == {"connected": False}
    # A further message is refused and nothing is sent to the endpoint.
    sent = len(requests)
    refused = client.post(f"/session/{session_id}/assistant/message", json={"text": "Still there?"})
    assert refused.status_code == 409 and refused.json()["reason"] == "assistant_not_connected"
    assert len(requests) == sent


def _deep_repr(obj: Any, depth: int = 4) -> str:
    """What an object and the objects it holds show of themselves."""
    if depth == 0 or isinstance(obj, (str, int, float, bool, type(None))):
        return repr(obj)
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return repr(bytes(obj)) + bytes(obj).decode("utf-8", "replace")
    if isinstance(obj, dict):
        return " ".join(_deep_repr(k, depth - 1) + _deep_repr(v, depth - 1) for k, v in obj.items())
    if isinstance(obj, (list, tuple, set)):
        return " ".join(_deep_repr(v, depth - 1) for v in obj)
    held = getattr(obj, "__dict__", None)
    return repr(obj) + (_deep_repr(held, depth - 1) if isinstance(held, dict) else "")


# ===================================================================== 13
# v0_viewer load, validate, visualize, and export still work on a document the
# editor did not change.


@pytest.mark.parametrize("template", [DEFAULT, FIXTURE])
def test_c13_the_viewer_answers_the_same_before_and_after_an_editor_session(
        client: TestClient, template: str) -> None:
    text = SHIPPED[template].read_text(encoding="utf-8")

    def viewer() -> dict[str, Any]:
        answers = {}
        for route in ("/validate", "/normalize", "/analyze"):
            response = client.post(route, json={"yaml_text": text})
            assert response.status_code == 200, response.text
            answers[route] = response.json()
        return answers

    before = viewer()
    assert before["/validate"]["valid"] is True and before["/validate"]["errors"] == []
    assert before["/normalize"]["valid"] is True and before["/normalize"]["normalized_yaml"]
    assert before["/normalize"]["revalidates"] is True
    assert before["/analyze"]["graph"]["nodes"] and before["/analyze"]["graph"]["edges"]
    # The raw-body form of spec 74 still works too.
    raw = client.post("/validate", content=text.encode("utf-8"), headers={"content-type": "text/yaml"})
    assert raw.status_code == 200 and raw.json() == before["/validate"]

    # An editor session on the same text: opened, edited, closed.
    opened = open_session(client, yaml_text=text)
    session_id = opened["session_id"]
    # Opened and not changed, the session shows what the viewer shows.
    assert opened["validation"] == before["/validate"]
    assert opened["analysis"] == before["/analyze"]
    unchanged_export = _export(client, session_id)
    assert unchanged_export.status_code == 200
    assert unchanged_export.json()["normalized_yaml"] == before["/normalize"]["normalized_yaml"]
    pop_id = opened["document"]["parsed"]["world"]["pops"][0]["pop_id"]
    edited = edit(client, session_id, op("set_scenario", seed=31337),
                  op("update_pop", pop_id=pop_id, pop_label="Edited in a session"))
    assert edited["document"]["yaml_text"] != text
    closed = client.post(f"/session/{session_id}/close", json={"on_dirty": "discard"})
    assert closed.status_code == 200 and closed.json()["closed"] is True

    assert viewer() == before
    # The files the templates are read from were not written.
    assert SHIPPED[template].read_text(encoding="utf-8") == text
    assert open_session(client, template=template)["document"]["yaml_text"] == text


def test_c13_the_viewer_page_and_health_still_answer(client: TestClient) -> None:
    index = client.get("/")
    assert index.status_code == 200
    if "text/html" in index.headers["content-type"]:
        assert "<html" in index.text.lower()
    else:
        assert index.json()["service"] == "payments-mogul-world-builder"
    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok" and body["service"] == "world_builder"
    assert body["binding_level"] == "v0_viewer"
    assert body["supported_config_versions"] == ["v0"]
    assert body["supported_pipeline_schema_versions"] == ["v2_foundations", "v3_runtime"]
    # A broken document is still a diagnostic of the viewer, not a failure.
    broken = client.post("/validate", json={"yaml_text": "world: [unclosed"})
    assert broken.status_code == 200 and broken.json()["valid"] is False
    assert client.post("/analyze", json={"yaml_text": "world: [unclosed"}).status_code == 200


# ===================================================================== 14
# No simulation outcome changes. The editor writes config the current loader
# already accepts.


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=str(REPO), capture_output=True, text=True, timeout=60)


def test_c14_the_export_of_an_edited_valid_world_loads(client: TestClient) -> None:
    """A batch from every group of the catalog on the default world; the
    loader accepts what the editor wrote, and reads what was written."""
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    batches = (
        [op("set_scenario", seed=20260101), op("set_mal", mal_label="Everyone else")],
        [_CAL, _REG, op("set_pop_region", pop_id=D_POP, region_id="region_north")],
        [NEW_VENDOR],
        [_NEW_POP, op("kit_attach_instrument", pop_id="pop_north", product_id=D_ALPHA,
                      load_target_amount=30, opening_balance=0, loads_per_month=2)],
        [op("add_fee", **_PROBE_FEE)],
        [op("set_fee_price", pipeline_profile_id=P_SCHEME, fee_id="fee_scheme_access", amount_percentage=0.002)],
        [op("rename_product", product_id=D_ALPHA, new_product_id="prod_one")],
        [KIT_CHANNEL],
    )
    for batch in batches:
        state = edit(client, session_id, *batch)
        assert state["valid"] is True, (batch[-1]["op"], state["validation"]["errors"])
    exported = _export(client, session_id)
    assert exported.status_code == 200, exported.text
    config, _ = load_config_from_string(exported.json()["normalized_yaml"])
    assert config.scenario.seed == 20260101
    assert {pop.pop_id for pop in config.world.pops} == {D_POP, "pop_north"}
    vendor_ids = [vendor.vendor_id for vendor in config.world.vendor_agents]
    assert "vendor_acquirer_north" in vendor_ids and MARKET_V in vendor_ids
    products = {p.product_id for vendor in config.world.vendor_agents for p in vendor.products}
    assert "prod_one" in products and D_ALPHA not in products
    # The draft text itself loads too: the editor never needs normalization to be accepted.
    load_config_from_string(state["document"]["yaml_text"])
    # Every key the editor wrote is a key the loader's schema accepts: an unknown key is a hard error.
    assert "E_CONFIG_INVALID" not in error_codes(state["validation"])


# ===================================================================== 15
# An invalid draft can be saved and reopened. The reopened session shows the
# same hard errors. Export of that draft is still refused.


def test_c15_an_invalid_draft_is_saved_reopened_and_still_not_exportable(
        client: TestClient, drafts_dir: Path) -> None:
    opened = open_session(client, template=BLANK)
    session_id = opened["session_id"]
    assert client.get("/drafts").json()["drafts"] == []
    # Two batches into an unfinished world: a bank and a rail, no issuer and no Pop yet.
    edit(client, session_id, KIT_CUSTODIAN)
    state = edit(client, session_id, KIT_RAIL)
    assert state["valid"] is False and state["dirty"] is True
    errors = state["validation"]["errors"]
    assert errors

    saved = client.post(f"/session/{session_id}/save", json={"label": "unfinished world"})
    assert saved.status_code == 200, saved.text
    saved = saved.json()
    draft_id = saved["draft_id"]
    assert draft_id and saved["valid"] is False and saved["dirty"] is False
    path = Path(saved["path"])
    assert path.is_file() and path.parent == drafts_dir
    assert REPO not in path.parents, "a draft is saved outside the repository"
    assert get_state(client, session_id)["dirty"] is False
    assert get_state(client, session_id)["draft_id"] == draft_id

    listed = client.get("/drafts").json()
    assert listed["directory"] == str(drafts_dir)
    assert len(listed["drafts"]) == 1
    entry = listed["drafts"][0]
    assert entry["draft_id"] == draft_id and entry["label"] == "unfinished world"
    assert entry["valid"] is False and entry["saved_at"]

    # A saved draft is not an export, and saving does not make it exportable.
    _assert_export_refused(_export(client, session_id))
    closed = client.post(f"/session/{session_id}/close")
    assert closed.status_code == 200 and closed.json()["closed"] is True
    assert client.get(f"/session/{session_id}").status_code == 404

    reopened = open_session(client, draft_id=draft_id)
    assert reopened["session_id"] != session_id
    assert reopened["source"] == {"kind": "draft", "draft_id": draft_id}
    assert reopened["draft_id"] == draft_id and reopened["label"] == "unfinished world"
    assert reopened["document"]["yaml_text"] == state["document"]["yaml_text"]
    assert reopened["document"]["parsed"] == state["document"]["parsed"]
    # The same hard errors, and the same graph.
    assert reopened["valid"] is False
    assert reopened["validation"]["errors"] == errors
    assert error_codes(reopened["validation"]) == error_codes(state["validation"])
    assert reopened["analysis"] == state["analysis"]
    assert reopened["dirty"] is False
    _assert_export_refused(_export(client, reopened["session_id"]), *error_codes(state["validation"]))

    # Undo history survives the reopen: the save included it.
    assert reopened["undo_depth"] == 2
    undone = client.post(f"/session/{reopened['session_id']}/undo").json()
    assert product_of(undone["document"]["parsed"], RAIL) is None
    assert product_of(undone["document"]["parsed"], BANK) is not None
    undone = client.post(f"/session/{reopened['session_id']}/undo").json()
    assert undone["document"]["yaml_text"] == opened["document"]["yaml_text"]
    redone = client.post(f"/session/{reopened['session_id']}/redo").json()
    assert product_of(redone["document"]["parsed"], BANK) is not None
    assert product_of(redone["document"]["parsed"], RAIL) is None

    # The author keeps editing the reopened draft, and saving again rewrites the same draft.
    later = edit(client, reopened["session_id"], op("update_vendor", vendor_id=BANK_V, vendor_label="Quay Bank"))
    assert later["dirty"] is True and later["valid"] is False
    again = client.post(f"/session/{reopened['session_id']}/save").json()
    assert again["draft_id"] == draft_id and again["dirty"] is False
    listed = client.get("/drafts").json()["drafts"]
    assert [entry["draft_id"] for entry in listed] == [draft_id] and listed[0]["valid"] is False


def test_c15_a_draft_saved_without_history_reopens_without_it(client: TestClient) -> None:
    opened = open_session(client, template=BLANK)
    session_id = opened["session_id"]
    state = edit(client, session_id, CREATE_ROWERS)
    saved = client.post(f"/session/{session_id}/save", json={"include_history": False}).json()
    reopened = open_session(client, draft_id=saved["draft_id"])
    assert reopened["document"]["yaml_text"] == state["document"]["yaml_text"]
    assert error_codes(reopened["validation"]) == error_codes(state["validation"])
    assert reopened["undo_depth"] == 0
    response = client.post(f"/session/{reopened['session_id']}/undo")
    assert response.status_code == 409 and response.json()["reason"] == "nothing_to_undo"
    assert client.post("/session/open", json={"draft_id": "draft_missing"}).status_code == 404


def test_c15_a_valid_draft_is_listed_valid_and_stays_exportable(client: TestClient) -> None:
    state = build_kit_world(client)
    saved = client.post(f"/session/{state['session_id']}/save", json={"label": "finished"}).json()
    assert saved["valid"] is True
    entry = next(d for d in client.get("/drafts").json()["drafts"] if d["draft_id"] == saved["draft_id"])
    assert entry["valid"] is True
    reopened = open_session(client, draft_id=saved["draft_id"])
    assert reopened["valid"] is True
    assert _export(client, reopened["session_id"]).status_code == 200


# ===================================================================== 16
# Closing a dirty session asks to save, discard, or cancel.


def _dirty_session(client: TestClient) -> dict[str, Any]:
    opened = open_session(client, template=DEFAULT)
    state = edit(client, opened["session_id"], op("set_scenario", seed=4711))
    assert state["dirty"] is True
    return state


def test_c16_closing_a_dirty_session_asks_save_discard_or_cancel(client: TestClient, drafts_dir: Path) -> None:
    state = _dirty_session(client)
    session_id = state["session_id"]

    for body in (None, {}, {"on_dirty": "ask"}):
        asked = client.post(f"/session/{session_id}/close", json=body) if body is not None \
            else client.post(f"/session/{session_id}/close")
        assert asked.status_code == 409, asked.text
        answer = asked.json()
        assert answer["ok"] is False and answer["reason"] == "unsaved_changes"
        assert answer["choices"] == ["save", "discard", "cancel"]
        assert answer["dirty"] is True
        # Asking closed nothing and discarded nothing.
        assert get_state(client, session_id)["document"]["yaml_text"] == state["document"]["yaml_text"]

    # Cancel keeps it open, with its changes and its history.
    cancelled = client.post(f"/session/{session_id}/close", json={"on_dirty": "cancel"})
    assert cancelled.status_code == 200 and cancelled.json()["closed"] is False
    kept = get_state(client, session_id)
    assert kept["dirty"] is True and kept["undo_depth"] == 1
    assert kept["document"]["yaml_text"] == state["document"]["yaml_text"]

    # A choice that is none of the three is refused and closes nothing.
    wrong = client.post(f"/session/{session_id}/close", json={"on_dirty": "whatever"})
    assert wrong.status_code == 400 and wrong.json()["choices"] == ["save", "discard", "cancel"]
    assert client.get(f"/session/{session_id}").status_code == 200

    # Discard closes it and writes no draft.
    discarded = client.post(f"/session/{session_id}/close", json={"on_dirty": "discard"})
    assert discarded.status_code == 200
    assert discarded.json()["closed"] is True and discarded.json()["saved"] is None
    assert client.get(f"/session/{session_id}").status_code == 404
    assert client.get("/drafts").json()["drafts"] == []
    assert not drafts_dir.exists() or list(drafts_dir.iterdir()) == []


def test_c16_save_on_close_writes_the_draft_and_closes(client: TestClient, drafts_dir: Path) -> None:
    state = _dirty_session(client)
    session_id = state["session_id"]
    closed = client.post(f"/session/{session_id}/close", json={"on_dirty": "save", "label": "kept on close"})
    assert closed.status_code == 200, closed.text
    body = closed.json()
    assert body["closed"] is True
    draft_id = body["saved"]["draft_id"]
    assert Path(body["saved"]["path"]).parent == drafts_dir
    assert client.get(f"/session/{session_id}").status_code == 404
    listed = client.get("/drafts").json()["drafts"]
    assert [(d["draft_id"], d["label"], d["valid"]) for d in listed] == [(draft_id, "kept on close", True)]
    reopened = open_session(client, draft_id=draft_id)
    assert reopened["document"]["yaml_text"] == state["document"]["yaml_text"]
    assert reopened["document"]["parsed"]["scenario"]["seed"] == 4711
    assert reopened["undo_depth"] == 1 and reopened["dirty"] is False


def test_c16_a_clean_session_closes_without_asking(client: TestClient, drafts_dir: Path) -> None:
    opened = open_session(client, template=DEFAULT)
    closed = client.post(f"/session/{opened['session_id']}/close")
    assert closed.status_code == 200 and closed.json()["closed"] is True
    # Saved work is not unsaved work.
    state = _dirty_session(client)
    assert client.post(f"/session/{state['session_id']}/save").json()["dirty"] is False
    assert client.post(f"/session/{state['session_id']}/close").json()["closed"] is True
    # An undo back to the opened text leaves no change to lose.
    state = _dirty_session(client)
    assert client.post(f"/session/{state['session_id']}/undo").json()["dirty"] is False
    assert client.post(f"/session/{state['session_id']}/close").json()["closed"] is True


def test_c16_closing_the_process_does_not_discard_an_unsaved_draft(drafts_dir: Path) -> None:
    """ADR-0012 decision 20. On shutdown nothing can ask the author, so the
    service writes every dirty draft as an autosave draft."""
    with TestClient(app) as running:  # the context runs the service's startup and shutdown
        clean = open_session(running, template=BLANK)
        dirty = _dirty_session(running)
        invalid = open_session(running, template=BLANK)
        invalid = edit(running, invalid["session_id"], CREATE_ROWERS)
        assert running.get("/drafts").json()["drafts"] == []
        # Every unsaved draft of the process, whoever opened it.
        unsaved = {session.session_id for session in store.sessions() if session.dirty}
        assert {dirty["session_id"], invalid["session_id"]} <= unsaved
        assert clean["session_id"] not in unsaved
    # The process has shut down; the dirty drafts are on disk, the clean one is not.
    after = TestClient(app)
    listed = after.get("/drafts").json()["drafts"]
    assert len(listed) == len(unsaved) and all(entry["autosave"] is True for entry in listed)
    by_text: dict[str, list[dict[str, Any]]] = {}
    for entry in listed:
        reopened = open_session(after, draft_id=entry["draft_id"])
        assert reopened["valid"] is entry["valid"]
        by_text.setdefault(reopened["document"]["yaml_text"], []).append(reopened)
    for state in (dirty, invalid):
        saved = by_text[state["document"]["yaml_text"]]
        assert len(saved) == 1
        assert saved[0]["valid"] is state["valid"]
        assert saved[0]["validation"]["errors"] == state["validation"]["errors"]
        assert saved[0]["undo_depth"] == 1  # the history is saved with it
    assert clean["document"]["yaml_text"] not in by_text


def test_c16_autosave_of_the_store_writes_only_dirty_drafts(drafts_dir: Path) -> None:
    own = SessionStore()
    clean = own.open(template=DEFAULT)
    dirty = own.open(template=DEFAULT)
    dirty.apply(dirty.preview([op("set_scenario", seed=12)])["preview_id"])
    saved = own.autosave_dirty()
    assert len(saved) == 1 and saved[0]["autosave"] is True
    record = drafts_store.read_draft(saved[0]["draft_id"])
    assert record["yaml_text"] == dirty.yaml_text and record["yaml_text"] != clean.yaml_text
    # An autosave is not the author's save: the session is still dirty and still asks.
    assert dirty.dirty is True
    with pytest.raises(Exception) as caught:
        own.close(dirty.session_id)
    assert getattr(caught.value, "reason", None) == "unsaved_changes"


# ===================================================================== 17
# Selecting a product, Pop, fee, or profile in Inspect shows labeled fields.
# The raw attrs JSON is not the main content of the pane.
# (The pane itself: world-builder-frontend tests. Here: what the service gives it.)


def _inspect(client: TestClient, session_id: str, node_id: str) -> httpx.Response:
    return client.get(f"/session/{session_id}/inspect", params={"node_id": node_id})


def _labeled_fields(body: dict[str, Any]) -> list[dict[str, Any]]:
    fields = [field for section in body["sections"] for field in section["fields"]]
    assert all(section["title"].strip() for section in body["sections"])
    return fields


@pytest.mark.parametrize("kind", ["product", "pop", "pipeline_profile", "vendor"])
def test_c17_inspect_returns_labeled_fields_and_keeps_raw_attrs_apart(client: TestClient, kind: str) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    nodes = [node for node in opened["analysis"]["graph"]["nodes"] if node["kind"] == kind]
    assert nodes, f"the default world has a {kind} node"
    for node in nodes:
        response = _inspect(client, session_id, node["id"])
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["node_id"] == node["id"] and body["kind"] == kind
        fields = _labeled_fields(body)
        assert fields, f"{node['id']} shows no field"
        for field in fields:
            assert isinstance(field["label"], str) and field["label"].strip(), field
            assert field["label"] != field["key"], f"a label is words, not the key: {field}"
            assert "value" in field
        # The raw analysis payload is a secondary view of its own, not the fields.
        assert body["raw"] == node["attrs"]
        assert "attrs" not in body and all("attrs" not in section for section in body["sections"])
    # Reading the pane changes nothing.
    assert_unchanged(client, opened)


def test_c17_inspect_shows_the_authored_values_of_a_product_and_a_pop(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    parsed = opened["document"]["parsed"]

    product = _inspect(client, session_id, f"product:{D_ALPHA_V}/{D_ALPHA}").json()
    values = {field["key"]: field["value"] for field in _labeled_fields(product)}
    authored = product_of(parsed, D_ALPHA)
    assert values["product_id"] == D_ALPHA
    assert values["product_label"] == authored["product_label"]
    assert values["product_class"] == PREPAID
    assert product["title"] == authored["product_label"]

    pop = _inspect(client, session_id, f"pop:{D_POP}").json()
    values = {field["key"]: field["value"] for field in _labeled_fields(pop)}
    assert values["pop_id"] == D_POP
    assert values["pop_count"] == pop_of(parsed, D_POP)["pop_count"]
    assert values["pop_label"] == pop_of(parsed, D_POP)["pop_label"]

    # A fee is shown with labeled fields too, as a row of the profile that authors it.
    profile = _inspect(client, session_id, f"pipeline_profile:{P_SCHEME}").json()
    rows = [row for section in profile["sections"] for row in section.get("rows") or []]
    fee_row = next(row for row in rows
                   if any(f["key"] == "fee_id" and f["value"] == "fee_scheme_access" for f in row["fields"]))
    assert fee_row["title"].strip()
    values = {field["key"]: field["value"] for field in fee_row["fields"]}
    authored = next(fee for sequence in profile_of(parsed, P_SCHEME)["fee_sequences"]
                    for fee in sequence["fees"] if fee["fee_id"] == "fee_scheme_access")
    assert values["amount_percentage"] == authored["amount_percentage"]
    assert values["count_cost"] == authored["count_cost"]
    assert values["payer_role"] == authored["payer_role"]
    for field in fee_row["fields"]:
        assert field["label"].strip() and field["label"] != field["key"], field
    assert "fee_scheme_access" not in json.dumps(profile["raw"])
    # Selecting the fee itself answers with labeled fields as well.
    if fee_row.get("node_id"):
        selected = _inspect(client, session_id, fee_row["node_id"])
        assert selected.status_code == 200, selected.text
        shown = selected.json()
        every = _labeled_fields(shown) + [f for section in shown["sections"]
                                          for row in section.get("rows") or [] for f in row["fields"]]
        assert any(f["value"] == "fee_scheme_access" for f in every)
        assert all(f["label"].strip() for f in every)

    missing = _inspect(client, session_id, "product:no_vendor/no_product")
    assert missing.status_code == 404 and missing.json()["ok"] is False


def test_c17_inspect_follows_the_draft(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    edit(client, session_id, op("update_product", product_id=D_ALPHA, product_label="Alpha card, renamed"))
    body = _inspect(client, session_id, f"product:{D_ALPHA_V}/{D_ALPHA}").json()
    values = {field["key"]: field["value"] for field in _labeled_fields(body)}
    assert values["product_label"] == "Alpha card, renamed"


# ===================================================================== 18
# Inspect shows the kit catalogue. Applying a kit remains an Edit action.
# (Service side: the catalogue is readable without an edit, and a kit changes
# the draft only through preview and confirm.)


def test_c18_the_kit_catalogue_names_every_kit_with_its_shape_and_what_it_authors(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    catalog = _catalog(client, session_id)
    kits = {entry["name"]: entry for entry in catalog["kits"]}
    assert set(kits) == set(SPEC_KITS)
    for name, entry in kits.items():
        assert entry["kit"] is True and entry["group"] == "kits"
        assert isinstance(entry["shape"], str) and entry["shape"].strip(), name
        assert isinstance(entry["authors"], str) and entry["authors"].strip(), name
        assert entry["summary"].strip()
        assert entry["arguments"]["properties"]
    # A shape names one kind of party: no two kits share one.
    shapes = [entry["shape"] for entry in kits.values()]
    assert len(set(shapes)) == len(shapes)
    # The same catalogue without a session, and for a blank draft.
    assert {e["name"] for e in client.get("/operations").json()["kits"]} == set(SPEC_KITS)
    blank = open_session(client, template=BLANK)
    assert _catalog(client, blank["session_id"])["kits"] == catalog["kits"]
    # Reading the catalogue is not an edit.
    assert_unchanged(client, opened)
    assert_unchanged(client, blank)


def test_c18_a_party_on_the_graph_is_recognisable_as_the_shape_of_a_kit(client: TestClient) -> None:
    """The parties the kits built are shown in Inspect under the shape of the
    kit that creates them."""
    state = build_kit_world(client)
    session_id = state["session_id"]
    shapes = {entry["name"]: entry["shape"] for entry in _catalog(client, session_id)["kits"]}
    expected = {
        f"product:{BANK_V}/{BANK}": "kit_custodian_bank",
        f"product:{ISSUER_V}/{CARD}": "kit_prepaid_issuer",
        f"product:{RAIL_V}/{RAIL}": "kit_funding_rail",
        f"product:{MARKET_V}/{MARKET}": "kit_channel",
        f"pop:{ROWERS}": "kit_bank_pop",
    }
    for node_id, kit in expected.items():
        body = _inspect(client, session_id, node_id).json()
        assert body["shape"]["kit"] == kit, (node_id, body["shape"])
        assert body["shape"]["label"] == shapes[kit]


def test_c18_a_kit_changes_the_draft_only_through_preview_and_confirm(client: TestClient) -> None:
    opened = open_session(client, template=BLANK)
    session_id = opened["session_id"]
    body = preview(client, session_id, KIT_CUSTODIAN)
    assert product_of(body["document"]["parsed"], BANK) is not None
    state = get_state(client, session_id)
    assert state["document"]["yaml_text"] == opened["document"]["yaml_text"]
    assert state["revision"] == 0 and state["undo_depth"] == 0 and state["dirty"] is False
    applied = confirm(client, session_id, body["preview_id"])
    assert product_of(applied["document"]["parsed"], BANK) is not None
    assert applied["undo_depth"] == 1


# ===================================================================== 19
# A delete with rebind that names a missing target fails preview and leaves
# the session unchanged.

_PROFILE_BINDING = f"world.vendor_agents[{D_ACQUIRER_V}].products[{D_ACQUIRING}].pipeline_profile_id"


def test_c19_rebind_to_a_missing_target_fails_preview_and_changes_nothing(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]

    # Each case is a batch whose last operation is the delete. A product of
    # the default world is its vendor's last one, and a rebind on a last
    # product is refused for that whatever its map; so the product deletes
    # come after an operation that gives the vendor a second product.
    cases = (
        # One target for every reference, and it does not exist.
        (op("delete_profile", pipeline_profile_id=P_ACQUIRER, on_reference="rebind",
            rebind_map={"*": {"pipeline_profile_id": "no_such_profile"}}),),
        (op("delete_profile", pipeline_profile_id=P_ACQUIRER, on_reference="rebind",
            rebind_map={_PROFILE_BINDING: {"pipeline_profile_id": "no_such_profile"}}),),
        (_BETA_SECOND_PRODUCT,
         op("delete_product", product_id=D_BETA, on_reference="rebind",
            rebind_map={"*": {"product_id": "no_such_product"}})),
        # A target that exists and is the thing being deleted.
        (op("delete_profile", pipeline_profile_id=P_ACQUIRER, on_reference="rebind",
            rebind_map={"*": {"pipeline_profile_id": P_ACQUIRER}}),),
        # A map that leaves a remaining reference without a target.
        (_BETA_SECOND_PRODUCT,
         op("delete_product", product_id=D_BETA, on_reference="rebind",
            rebind_map={_LINK_PATH: {"product_id": D_ALPHA}})),
        # A map that names something that is not a remaining reference.
        (op("delete_profile", pipeline_profile_id=P_ACQUIRER, on_reference="rebind",
            rebind_map={"world.pops[nobody]": {"pipeline_profile_id": P_PROCESSOR}}),),
    )
    for case in cases:
        response = post_preview(client, session_id, *case)
        assert response.status_code == 422, (case, response.text)
        body = response.json()
        assert "preview_id" not in body
        refused = body["refusal"]
        assert refused["reason"] == "rebind_target_invalid", (case, refused)
        assert refused["operation"] == case[-1]["op"] and refused["index"] == len(case) - 1
        assert refused["details"]["references"], "the refusal still lists the references"
        assert_unchanged(client, opened)

    # On a vendor's last product the same map is refused for the product, not for the map.
    refused = refusal(client, session_id, op("delete_product", product_id=D_BETA, on_reference="rebind",
                                             rebind_map={"*": {"product_id": "no_such_product"}}))
    assert refused["reason"] == "would_leave_vendor_without_product"
    assert refused["details"]["references"]
    assert_unchanged(client, opened)

    # A target is the group the catalog declares: a bare id is not one.
    refused = refusal(client, session_id, op("delete_profile", pipeline_profile_id=P_ACQUIRER,
                                             on_reference="rebind", rebind_map={"*": "no_such_profile"}))
    assert refused["reason"] == "invalid_argument" and refused["details"]["argument"] == "rebind_map"
    assert_unchanged(client, opened)

    # rebind without any map names the missing argument.
    refused = refusal(client, session_id, op("delete_profile", pipeline_profile_id=P_ACQUIRER,
                                             on_reference="rebind"))
    assert refused["reason"] in ("missing_argument", "rebind_target_invalid")
    assert "rebind_map" in refused["message"]
    assert_unchanged(client, opened)

    final = get_state(client, session_id)
    assert final["revision"] == opened["revision"]
    assert final["document"]["yaml_text"] == opened["document"]["yaml_text"]
    assert final["pending_previews"] == []


def test_c19_rebind_to_a_valid_target_is_previewed_and_lists_what_it_rewrites(client: TestClient) -> None:
    """The control of the test above: the same delete with a target that exists."""
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    body = preview(client, session_id, op("delete_profile", pipeline_profile_id=P_ACQUIRER,
                                          on_reference="rebind",
                                          rebind_map={"*": {"pipeline_profile_id": P_PROCESSOR}}))
    assert body["rebound"] == [{"path": _PROFILE_BINDING, "from": P_ACQUIRER, "to": P_PROCESSOR,
                                "operation": "delete_profile"}]
    parsed = body["document"]["parsed"]
    assert profile_of(parsed, P_ACQUIRER) is None
    assert product_of(parsed, D_ACQUIRING)["pipeline_profile_id"] == P_PROCESSOR
    assert_unchanged_but_for_previews(client, opened)
    # A product the references cannot name is not a valid target (the vendor
    # gets a second product first, so the delete is not of its last one).
    refused = refusal(client, session_id, _BETA_SECOND_PRODUCT,
                      op("delete_product", product_id=D_BETA, on_reference="rebind",
                         rebind_map={"*": {"product_id": D_CHANNEL}}))
    assert refused["reason"] == "rebind_target_invalid" and refused["index"] == 1


# ===================================================================== 20
# MCP resources/list includes payments-mogul://brief, and that resource is the
# text of 102. (Over stdio: tests/test_world_builder_mcp.py.)


def _rpc(server: McpServer, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        message["params"] = params
    answer = server.handle_message(message)
    assert "error" not in answer, answer
    return answer["result"]


def test_c20_mcp_lists_the_brief_and_it_is_the_text_of_102() -> None:
    server = McpServer(ToolHost(SessionStore()))
    _rpc(server, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "editor-test", "version": "0"}})
    resources = _rpc(server, "resources/list")["resources"]
    brief = [r for r in resources if r["uri"] == "payments-mogul://brief"]
    assert len(brief) == 1
    assert brief[0]["name"].strip()
    contents = _rpc(server, "resources/read", {"uri": "payments-mogul://brief"})["contents"]
    assert len(contents) == 1 and contents[0]["uri"] == "payments-mogul://brief"
    text = BRIEF_FILE.read_text(encoding="utf-8")
    assert text.strip(), "docs/spec/102-world-builder-learning-path.md is the brief"
    assert contents[0]["text"] == text
    # Still listed, and still the same text, once a session is open.
    server.host.call("open_session", {"template": DEFAULT})
    assert "payments-mogul://brief" in [r["uri"] for r in _rpc(server, "resources/list")["resources"]]
    assert _rpc(server, "resources/read", {"uri": "payments-mogul://brief"})["contents"][0]["text"] == text


# ======================================================= §Session API rules


def test_a_batch_is_atomic(client: TestClient) -> None:
    """If any operation in the batch cannot be applied to the object, the
    preview fails and the draft is unchanged."""
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    good = op("set_scenario", seed=5)
    # The first operation alone is fine.
    alone = preview(client, session_id, good)
    listed = get_state(client, session_id)["pending_previews"]
    assert [p["preview_id"] for p in listed] == [alone["preview_id"]]

    for bad, reason in (
        (op("rename_pop", pop_id="pop_nobody", new_pop_id="pop_x"), "not_found"),
        (op("create_pop", **{**_NEW_POP["args"], "pop_id": D_POP}), "id_in_use"),
        (op("set_scenario", sed=5), "unknown_argument"),
        (op("no_such_operation"), "unknown_operation"),
    ):
        response = post_preview(client, session_id, good, NEW_VENDOR, bad)
        assert response.status_code == 422, response.text
        body = response.json()
        assert "preview_id" not in body and "document" not in body
        assert body["refusal"]["reason"] == reason
        assert body["refusal"]["index"] == 2 and body["refusal"]["operation"] == bad["op"]
        state = get_state(client, session_id)
        # No part of the batch was kept, and no preview was produced.
        assert state["document"]["yaml_text"] == opened["document"]["yaml_text"]
        assert state["document"]["parsed"]["scenario"]["seed"] == opened["document"]["parsed"]["scenario"]["seed"]
        assert vendor_of(state["document"]["parsed"], "vendor_acquirer_north") is None
        assert state["revision"] == opened["revision"] and state["undo_depth"] == 0
        assert state["pending_previews"] == listed

    # A batch that is not a list of {op, args}, or is empty, is refused the same way.
    for operations in ([], [{"op": "set_scenario", "args": {"seed": 1}, "extra": True}], ["set_scenario"]):
        response = client.post(f"/session/{session_id}/preview", json={"operations": operations})
        assert response.status_code == 422
    assert get_state(client, session_id)["pending_previews"] == listed

    # A companion another operation of the same batch supplies is not a failure:
    # the whole batch is judged, not each operation on its own.
    shares = preview(client, session_id,
                     op("update_spending_need", pop_id=D_POP, **_GROCERY, share=0.35),
                     op("update_spending_need", pop_id=D_POP, **_TRAVEL, share=0.2))
    assert shares["valid"] is True
    half = refusal(client, session_id, op("update_spending_need", pop_id=D_POP, **_GROCERY, share=0.35))
    assert half["operation"] == "update_spending_need"


def test_an_operation_the_catalog_does_not_name_is_rejected(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    names = set(_catalog_names(_catalog(client, session_id)))
    for name in ("write_yaml", "replace_document", "set_yaml_text", "delete_mal", "create_mal",
                 "SET_SCENARIO", "set_scenario ", ""):
        assert name not in names
        response = post_preview(client, session_id, {"op": name, "args": {"yaml_text": "world: {}"}})
        assert response.status_code == 422, (name, response.text)
        refused = response.json()["refusal"]
        assert refused["reason"] in ("unknown_operation", "invalid_operation"), (name, refused)
    assert_unchanged(client, opened)
    # There is no route that takes a replacement document for an open session.
    assert client.put(f"/session/{session_id}", json={"yaml_text": "world: {}"}).status_code == 405
    assert client.post(f"/session/{session_id}", json={"yaml_text": "world: {}"}).status_code == 405
    assert_unchanged(client, opened)


def test_a_stale_preview_is_rejected(client: TestClient) -> None:
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    first = preview(client, session_id, op("set_scenario", seed=11))
    second = preview(client, session_id, op("set_scenario", seed=22))
    third = preview(client, session_id, op("set_mal", mal_label="Elsewhere"))
    assert first["base_revision"] == second["base_revision"] == opened["revision"]

    applied = confirm(client, session_id, first["preview_id"])
    assert applied["document"]["parsed"]["scenario"]["seed"] == 11

    # Previews made before that batch are stale now, whatever they would change.
    for stale in (second, third):
        response = client.post(f"/session/{session_id}/apply", json={"preview_id": stale["preview_id"]})
        assert response.status_code == 409, response.text
        assert response.json()["reason"] == "stale_preview"
    # So is the preview that was just applied: a batch is applied once.
    response = client.post(f"/session/{session_id}/apply", json={"preview_id": first["preview_id"]})
    assert response.status_code == 409 and response.json()["reason"] == "stale_preview"
    state = get_state(client, session_id)
    assert state["document"]["yaml_text"] == applied["document"]["yaml_text"]
    assert state["revision"] == applied["revision"] and state["undo_depth"] == 1

    # A preview made before an undo is stale after it.
    fresh = preview(client, session_id, op("set_scenario", seed=33))
    client.post(f"/session/{session_id}/undo")
    response = client.post(f"/session/{session_id}/apply", json={"preview_id": fresh["preview_id"]})
    assert response.status_code == 409 and response.json()["reason"] == "stale_preview"
    assert get_state(client, session_id)["document"]["yaml_text"] == opened["document"]["yaml_text"]

    # Previewing again on the current draft works.
    again = preview(client, session_id, op("set_scenario", seed=22))
    assert confirm(client, session_id, again["preview_id"])["document"]["parsed"]["scenario"]["seed"] == 22
    # A preview id nobody issued, and a preview of another session.
    response = client.post(f"/session/{session_id}/apply", json={"preview_id": "prev_nobody"})
    assert response.status_code == 404 and response.json()["reason"] == "preview_not_found"
    other = open_session(client, template=BLANK)
    foreign = preview(client, other["session_id"], CREATE_ROWERS)
    response = client.post(f"/session/{session_id}/apply", json={"preview_id": foreign["preview_id"]})
    assert response.status_code == 404
    assert client.post("/session/sess_missing/apply", json={"preview_id": "prev_nobody"}).status_code == 404


def test_confirming_a_preview_that_leaves_hard_errors_is_allowed(client: TestClient) -> None:
    """A draft may be invalid. Validation errors after a successful object
    edit do not roll the preview back; exporting it is what is refused."""
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    body = preview(client, session_id, op("clear_role_binding", product_id=D_ALPHA, role="funding_rail_product"))
    # The preview is returned whole, with the errors the batch leaves open.
    assert body["valid"] is False and body["preview_id"]
    assert "E_FUNDING_RAIL_UNBOUND" in error_codes(body["validation"])
    assert body["document"]["yaml_text"] and body["analysis"]["graph"]["nodes"]
    assert any("funding_rail_product" in row["path"] for row in body["diff"])

    applied = confirm(client, session_id, body["preview_id"])
    assert applied["valid"] is False and applied["revision"] == opened["revision"] + 1
    assert error_codes(applied["validation"]) == error_codes(body["validation"])
    roles = product_of(applied["document"]["parsed"], D_ALPHA)["pipeline_role_bindings"]["entity_roles"]
    assert "funding_rail_product" not in roles
    # The graph still shows the parseable structure of the invalid draft.
    assert f"product:{D_ALPHA_V}/{D_ALPHA}" in node_ids(applied["analysis"])
    # It can be edited further and saved; it cannot be exported.
    _assert_export_refused(_export(client, session_id), "E_FUNDING_RAIL_UNBOUND")
    further = edit(client, session_id, op("update_product", product_id=D_ALPHA, product_label="Alpha, unfunded"))
    assert further["valid"] is False and further["undo_depth"] == 2
    saved = client.post(f"/session/{session_id}/save", json={"label": "unfunded"})
    assert saved.status_code == 200 and saved.json()["valid"] is False


def test_money_fields_are_written_in_the_form_the_document_uses(client: TestClient) -> None:
    """Spec 97 §Operation catalog: a money field accepts a scalar in
    money.default_currency or a {amount, currency} object, and the editor
    writes the form the current document already uses."""
    opened = open_session(client, template=DEFAULT)
    session_id = opened["session_id"]
    before = pop_of(opened["document"]["parsed"], D_POP)
    assert isinstance(before["daily_transact_amount"], dict)          # authored as money objects
    assert isinstance(before["product_links"][0]["opening_balance"], float)  # authored as a scalar

    scalar = preview(
        client, session_id,
        op("update_pop", pop_id=D_POP, daily_transact_amount=30),
        op("set_own_funds", pop_id=D_POP, daily_income=31),
        op("update_product_link", pop_id=D_POP, product_id=D_ALPHA, load_target_amount=150),
        op("update_spending_need", pop_id=D_POP, **_GROCERY, avg_ticket=20))
    pop = pop_of(scalar["document"]["parsed"], D_POP)
    assert pop["daily_transact_amount"] == {"amount": 30, "currency": "USD"}
    assert pop["own_funds"]["daily_income"] == {"amount": 31, "currency": "USD"}
    assert pop["product_links"][0]["load_target_amount"] == {"amount": 150, "currency": "USD"}
    assert pop["spending_needs"][0]["avg_ticket"] == {"amount": 20, "currency": "USD"}
    assert scalar["valid"] is True

    as_object = preview(
        client, session_id,
        op("update_pop", pop_id=D_POP, daily_transact_amount={"amount": 30, "currency": "USD"}),
        op("update_product_link", pop_id=D_POP, product_id=D_ALPHA,
           opening_balance={"amount": 0, "currency": "USD"}))
    pop = pop_of(as_object["document"]["parsed"], D_POP)
    assert pop["daily_transact_amount"] == {"amount": 30, "currency": "USD"}
    assert pop["product_links"][0]["opening_balance"] == 0  # the link authored it as a scalar
    assert as_object["valid"] is True

    # A money object in another currency is the loader's to name, not silently rewritten.
    other = post_preview(client, session_id, op(
        "update_pop", pop_id=D_POP, daily_transact_amount={"amount": 30, "currency": "EUR"}))
    if other.status_code == 200:
        assert "E_AMOUNT_CURRENCY_MISMATCH" in error_codes(other.json()["validation"])
    else:
        assert other.status_code == 422 and "EUR" in other.json()["refusal"]["message"]


def test_document_model_git_ignores_a_drafts_directory_inside_the_tree() -> None:
    """Spec 97 §Document model: "Git ignores a drafts directory if one is
    created inside the tree by mistake." ADR-0012 decision 16: "Git ignores
    that directory." The default directory is `.payments-mogul/world-builder/
    drafts/` under the home directory; the same layout inside the checkout
    must be ignored."""
    if shutil.which("git") is None or _git("rev-parse", "--git-dir").returncode != 0:
        pytest.skip("git is not available here")
    draft = f".payments-mogul/world-builder/drafts/{drafts_store.new_draft_id()}.draft.json"
    ignored = _git("check-ignore", "-q", draft)
    assert ignored.returncode == 0, (
        f"{draft} inside the checkout is not ignored by git: .gitignore has no rule for "
        "World Builder drafts")
