"""World Builder editor: the companion fixes a preview offers (spec 97
§Companion fixes, acceptance criterion 29; ADR-0012 decision 28; handoff 98
review fix 5).

A preview carries `companion_fixes[]`: for a loader code the batch leaves,
the catalog operations that repair it. These tests hold that:

- criterion 29: adding a second product to a shipped issuer offers a fix
  for `E_INVOICE_PARTY_PRODUCT_MISSING`; accepting it gives a valid document
  in which the original product still pays and receives, shown by resolving
  the contract sides and by running the world in the unchanged simulation
  beside the world without the second product;
- banking the first Pop with `bind_pop_custodian`, and unbanking the last,
  each offer the debtor fix that makes the document valid;
- the limits of the table: no fix when the vendor already owned several
  products, none for a side whose product cannot be told on every product
  that binds the profile, none on an unrelated edit, none for another cause
  of the same code;
- a fix is never applied unasked, its operations are catalog calls that run
  as they stand, and a malformed draft gives an empty list.

The ids used with a shipped world are the ids of that world.
"""

from __future__ import annotations

import asyncio
import copy
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from engine.config.loader import load_config_from_string
from engine.pipeline.role_resolver import RoleResolver
from engine.simulation.engine import SimulationEngine
from engine.world_builder.editor import companion_fixes as cf
from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
from engine.world_builder.editor.session import EditorSession, SessionStore, store
from engine.world_builder.service import app
from engine.world_builder.validation import validate_yaml_string

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "engine" / "world_builder" / "editor" / "companion_fixes.py"

DEFAULT = "prototype_v3_runtime_example"
FIXTURE = "v3_pipeline_full"

PARTY_MISSING = "E_INVOICE_PARTY_PRODUCT_MISSING"
POP_SETTLEMENT = "E_POP_SETTLEMENT_INVALID"

# The default world: two issuers on one card profile, one rail, one bank.
ISSUER_V, ISSUER_P = "vendor_alpha", "prod_prepaid_alpha"
OTHER_ISSUER_V, OTHER_ISSUER_P = "vendor_beta", "prod_prepaid_beta"
CARD_PROFILE = "prepaid_card_pipeline"
RAIL_P, RAIL_PROFILE = "prod_bank_transfer", "funding_rail_pipeline"
BANK_V, BANK_P = "vendor_proto_bank", "prod_proto_bank_deposits"
POP = "pop_main"
SECOND_P = "prod_alpha_second"

# The fixture world: one issuer, two unbanked Pops, a bank.
FIXTURE_BANK = {"vendor_id": "vendor_bank", "product_id": "prod_bank_deposits"}


# ------------------------------------------------------------------- helpers


def op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


def second_product(vendor_id: str, product_id: str = SECOND_P) -> list[dict[str, Any]]:
    """A second product of a vendor: a sink on a profile of its own."""
    profile_id = f"{product_id}_pipeline"
    return [
        op("create_profile", pipeline_profile_id=profile_id),
        op("create_product", vendor_id=vendor_id, product_id=product_id, product_label="Second",
           product_class="SinkProduct", pipeline_profile_id=profile_id),
    ]


@pytest.fixture()
def sessions() -> SessionStore:
    return SessionStore()


def codes(body: dict[str, Any]) -> list[str]:
    return [e["code"] for e in body["validation"]["errors"]]


def offered(body: dict[str, Any], code: str) -> dict[str, Any]:
    """The one fix a preview offers, in the shape every group reads."""
    fixes = body["companion_fixes"]
    assert len(fixes) == 1, fixes
    fix = fixes[0]
    assert set(fix) == {"fix_id", "code", "text", "operations"}
    assert fix["code"] == code and fix["fix_id"].startswith(code + ":")
    assert isinstance(fix["text"], str) and fix["text"].endswith(".")
    assert fix["operations"] and all(set(o) == {"op", "args"} for o in fix["operations"])
    return fix


def accept(session: EditorSession, batch: list[dict[str, Any]], fix: dict[str, Any]) -> dict[str, Any]:
    """The author accepts a fix by previewing the batch plus its operations.
    The operations are catalog calls that run as they stand, and the loader
    accepts what they leave."""
    whole = batch + fix["operations"]
    for call in fix["operations"]:
        assert call["op"] in {s["name"] for s in registry.catalog()}
    ctx = registry.run_batch(session.doc, whole)
    load_config_from_string(d.dump_yaml(ctx.doc))
    body = session.preview(whole)
    assert body["valid"] is True and codes(body) == []
    assert body["companion_fixes"] == []
    return body


def product(doc: dict[str, Any], product_id: str) -> dict[str, Any]:
    return next(p for _, p in d.iter_products(doc) if p["product_id"] == product_id)


def roles(doc: dict[str, Any], product_id: str) -> dict[str, Any]:
    return product(doc, product_id)["pipeline_role_bindings"]["entity_roles"]


def contract(doc: dict[str, Any], profile_id: str, contract_id: str) -> dict[str, Any]:
    profile = d.find_profile(doc, profile_id)
    found = d.find_fee(profile, contract_id) or d.find_demand(profile, contract_id)
    return found[1]


def resolved_product(yaml_text: str, product_id: str, role: str) -> str | None:
    """The product a bound role names on one product, as the engine resolves it."""
    cfg, _ = load_config_from_string(yaml_text)
    bound = next(p for v in cfg.world.vendor_agents for p in v.products if p.product_id == product_id)
    return RoleResolver(bound.pipeline_role_bindings).resolve(role).product_id


async def run_ticks(yaml_text: str, ticks: int) -> list[dict]:
    cfg, _ = load_config_from_string(yaml_text)
    engine = SimulationEngine(cfg)
    engine.state_from_idle()
    queue = engine.subscribe()
    for _ in range(ticks):
        await engine._run_one_tick(next_day_mode=True)
    events: list[dict] = []
    while True:
        try:
            events.append(queue.get_nowait())
        except asyncio.QueueEmpty:
            engine.unsubscribe(queue)
            return events


def of(events: list[dict], name: str) -> list[dict]:
    return [e["data"] for e in events if e["event"] == name]


# ====================================== criterion 29: a second product


def test_c29_a_second_product_on_a_shipped_issuer_offers_the_party_fix(sessions):
    session = sessions.open(template=DEFAULT)
    before = copy.deepcopy(session.doc)
    batch = second_product(ISSUER_V)

    body = session.preview(batch)
    assert body["valid"] is False and codes(body) == [PARTY_MISSING]
    fix = offered(body, PARTY_MISSING)
    assert fix["fix_id"] == f"{PARTY_MISSING}:{ISSUER_V}"
    assert ISSUER_P in fix["text"] and ISSUER_V in fix["text"]
    # The three sides of the issuer profile that named the vendor alone, each
    # pointed at the role both issuers already bind to their own product.
    assert fix["operations"] == [
        op("set_fee_parties", pipeline_profile_id=CARD_PROFILE,
           fee_id="fee_issuer_cardholder_2pct", payer_role="product_role"),
        op("set_demand_parties", pipeline_profile_id=CARD_PROFILE,
           settlement_demand_id="sd_load_rail_to_issuer", creditor_role="product_role"),
        op("set_demand_parties", pipeline_profile_id=CARD_PROFILE,
           settlement_demand_id="sd_withdraw_issuer_to_rail", debtor_role="product_role"),
    ]

    # Never applied unasked: the previewed document still names the vendor
    # alone, the session document is untouched, and the same preview offers
    # the same fix again.
    left = body["document"]["parsed"]
    assert contract(left, CARD_PROFILE, "sd_load_rail_to_issuer")["creditor_role"] == "self_agent"
    assert contract(left, CARD_PROFILE, "sd_withdraw_issuer_to_rail")["debtor_role"] == "self_agent"
    assert contract(left, CARD_PROFILE, "fee_issuer_cardholder_2pct")["payer_role"] == "cardholder_counterparty"
    assert validate_yaml_string(body["document"]["yaml_text"]).errors[0].code == PARTY_MISSING
    assert session.doc == before
    assert session.preview(batch)["companion_fixes"] == [fix]

    fixed = accept(session, batch, fix)
    doc, text = fixed["document"]["parsed"], fixed["document"]["yaml_text"]
    # The original roles stay as they were.
    for issuer_v, issuer_p in ((ISSUER_V, ISSUER_P), (OTHER_ISSUER_V, OTHER_ISSUER_P)):
        assert roles(doc, issuer_p) == roles(before, issuer_p)
        assert roles(doc, issuer_p)["self_agent"] == {"agent_id": issuer_v}
        assert roles(doc, issuer_p)["cardholder_counterparty"] == {"agent_id": issuer_v}
    # Every repaired side resolves to the original product on the issuer, and
    # to the other issuer's own product on the product that shares the profile.
    sides = [
        contract(doc, CARD_PROFILE, "fee_issuer_cardholder_2pct")["payer_role"],
        contract(doc, CARD_PROFILE, "sd_load_rail_to_issuer")["creditor_role"],
        contract(doc, CARD_PROFILE, "sd_withdraw_issuer_to_rail")["debtor_role"],
    ]
    for role in sides:
        assert resolved_product(text, ISSUER_P, role) == ISSUER_P
        assert resolved_product(text, OTHER_ISSUER_P, role) == OTHER_ISSUER_P
    # The fix opens no money and changes nothing but the three sides.
    for issuer_p in (ISSUER_P, OTHER_ISSUER_P, BANK_P):
        assert product(doc, issuer_p) == product(before, issuer_p)
    assert doc["world"]["pops"] == before["world"]["pops"]


async def test_c29_after_the_fix_the_original_product_pays_and_receives_as_before(sessions):
    """The world with the second product and the fix, beside the world
    without either, in the unchanged simulation. A withdraw cadence is set
    in both so the issuer also pays the rail."""
    session = sessions.open(template=DEFAULT)
    cadence = [op("update_product_link", pop_id=POP, vendor_id=ISSUER_V, product_id=ISSUER_P,
                  withdraws_per_month=2)]
    base = session.preview(cadence)
    assert base["valid"] is True and base["companion_fixes"] == []
    batch = cadence + second_product(ISSUER_V)
    fixed = accept(session, batch, offered(session.preview(batch), PARTY_MISSING))

    ticks = 40
    plain = await run_ticks(base["document"]["yaml_text"], ticks)
    edited = await run_ticks(fixed["document"]["yaml_text"], ticks)

    # Same invoices, same payments, same movements of value, and nothing
    # reported to the operator in either world.
    for name in ("invoice_transaction_event", "settlement_resolution_event", "value_transfer_event"):
        assert of(edited, name) == of(plain, name), name
    assert of(edited, "operator_message_event") == []

    invoices = of(edited, "invoice_transaction_event")
    paid = {r["invoice_id"] for r in of(edited, "settlement_resolution_event")
            if r["final_status"] == "paid"}

    def settled(contract_id: str, **parties: str) -> list[dict]:
        rows = [i for i in invoices
                if contract_id in (i.get("fee_id"), i.get("settlement_demand_id"))
                and all(i[k] == v for k, v in parties.items())]
        assert rows, contract_id
        assert all(i["invoice_id"] in paid for i in rows), contract_id
        return rows

    # It receives: the rail pays the issuer's load settlement to the original product.
    settled("sd_load_rail_to_issuer", creditor_agent_id=ISSUER_V, creditor_product_id=ISSUER_P,
            debtor_product_id=RAIL_P)
    # It pays: the withdraw settlement to the rail, and the fees of its counterparties.
    settled("sd_withdraw_issuer_to_rail", debtor_agent_id=ISSUER_V, debtor_product_id=ISSUER_P,
            creditor_product_id=RAIL_P)
    settled("fee_funding_rail_load", debtor_product_id=ISSUER_P)
    settled("fee_scheme_access", debtor_product_id=ISSUER_P)
    # No invoice names the second product.
    assert not [i for i in invoices
                if SECOND_P in (i["creditor_product_id"], i["debtor_product_id"])]
    # The cardholder fee still accrues at the original product, for the original product.
    accrued = [f for f in of(edited, "fee_accrual_event")
               if f["fee_id"] == "fee_issuer_cardholder_2pct" and f["product_id"] == ISSUER_P]
    assert accrued and all(
        f["payer_product_id"] == ISSUER_P and f["beneficiary_product_id"] == ISSUER_P for f in accrued)
    assert [(f["tick_id"], f["fee_amount"]) for f in accrued] == [
        (f["tick_id"], f["fee_amount"]) for f in of(plain, "fee_accrual_event")
        if f["fee_id"] == "fee_issuer_cardholder_2pct" and f["product_id"] == ISSUER_P]


def test_c29_the_rest_preview_route_carries_the_fix_and_the_fixed_batch_exports():
    client = TestClient(app)
    opened = client.post("/session/open", json={"template": DEFAULT})
    assert opened.status_code == 200, opened.text
    session_id = opened.json()["session_id"]
    try:
        batch = second_product(ISSUER_V)
        first = client.post(f"/session/{session_id}/preview", json={"operations": batch})
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["valid"] is False and codes(body) == [PARTY_MISSING]
        fix = offered(body, PARTY_MISSING)

        second = client.post(f"/session/{session_id}/preview",
                             json={"operations": batch + fix["operations"]})
        assert second.status_code == 200, second.text
        fixed = second.json()
        assert fixed["valid"] is True and fixed["companion_fixes"] == []
        applied = client.post(f"/session/{session_id}/apply", json={"preview_id": fixed["preview_id"]})
        assert applied.status_code == 200, applied.text
        exported = client.post(f"/session/{session_id}/export")
        assert exported.status_code == 200, exported.text
    finally:
        store.close(session_id, on_dirty="discard")


def test_a_copy_of_the_issuer_product_names_itself_and_the_original_names_itself(sessions):
    """A product the batch adds to the same vendor on the same profile: the
    reused role names the original product on the original and the copy on
    the copy, the product that accrues the item."""
    session = sessions.open(template=DEFAULT)
    copy_id = "prod_prepaid_alpha_copy"
    batch = [op("clone_product", product_id=ISSUER_P, new_product_id=copy_id)]
    body = session.preview(batch)
    assert codes(body) == [PARTY_MISSING]
    fix = offered(body, PARTY_MISSING)
    assert [o["op"] for o in fix["operations"]] == [
        "set_fee_parties", "set_demand_parties", "set_demand_parties"]
    text = accept(session, batch, fix)["document"]["yaml_text"]
    for target in (ISSUER_P, copy_id, OTHER_ISSUER_P):
        assert resolved_product(text, target, "product_role") == target


def test_a_fee_beneficiary_is_named_through_beneficiary_product_role(sessions):
    """The beneficiary of a fee keeps its role; its product is named by the
    field chapter 40 gives for it."""
    session = sessions.open(template=DEFAULT)
    scheme_v, scheme_p, scheme_profile = "vendor_scheme", "prod_scheme_access", "scheme_access_pipeline"
    start = session.preview([op("set_fee_parties", pipeline_profile_id=scheme_profile,
                                fee_id="fee_scheme_access", clear=["beneficiary_product_role"])])
    assert start["valid"] is True
    session.apply(start["preview_id"])

    batch = second_product(scheme_v)
    fix = offered(session.preview(batch), PARTY_MISSING)
    assert fix["operations"] == [
        op("set_fee_parties", pipeline_profile_id=scheme_profile, fee_id="fee_scheme_access",
           beneficiary_product_role="self_product"),
        op("set_demand_parties", pipeline_profile_id=scheme_profile,
           settlement_demand_id="sd_scheme_purchase_clearing", creditor_role="self_product"),
        op("set_demand_parties", pipeline_profile_id=scheme_profile,
           settlement_demand_id="sd_scheme_refund_clearing", debtor_role="self_product"),
    ]
    fixed = accept(session, batch, fix)
    fee = contract(fixed["document"]["parsed"], scheme_profile, "fee_scheme_access")
    assert fee["beneficiary_role"] == "self_agent"
    assert resolved_product(fixed["document"]["yaml_text"], scheme_p, "self_product") == scheme_p


def test_a_role_is_added_on_every_binding_product_when_none_names_the_product(sessions):
    """The acquirer pays the cardholder fee through a role both issuers bind
    to the acquirer's vendor. No role of the issuers names the acquirer's
    product, so the fix binds a new one on each product of the profile."""
    session = sessions.open(template=DEFAULT)
    acquirer_v, acquirer_p = "vendor_acquirer_row", "prod_acquiring"
    start = session.preview([
        op("set_role_binding", vendor_id=ISSUER_V, product_id=ISSUER_P, role="acquirer_agent",
           selector={"agent_id": acquirer_v}),
        op("set_role_binding", vendor_id=OTHER_ISSUER_V, product_id=OTHER_ISSUER_P,
           role="acquirer_agent", selector={"agent_id": acquirer_v}),
        op("set_fee_parties", pipeline_profile_id=CARD_PROFILE, fee_id="fee_issuer_cardholder_2pct",
           payer_role="acquirer_agent"),
    ])
    assert start["valid"] is True
    session.apply(start["preview_id"])

    batch = second_product(acquirer_v)
    fix = offered(session.preview(batch), PARTY_MISSING)
    assert fix["fix_id"] == f"{PARTY_MISSING}:{acquirer_v}"
    new_role = fix["operations"][-1]["args"]["payer_role"]
    assert new_role not in roles(session.doc, ISSUER_P)
    assert fix["operations"] == [
        op("set_role_binding", vendor_id=ISSUER_V, product_id=ISSUER_P, role=new_role,
           selector={"product_id": acquirer_p}),
        op("set_role_binding", vendor_id=OTHER_ISSUER_V, product_id=OTHER_ISSUER_P, role=new_role,
           selector={"product_id": acquirer_p}),
        op("set_fee_parties", pipeline_profile_id=CARD_PROFILE, fee_id="fee_issuer_cardholder_2pct",
           payer_role=new_role),
    ]
    fixed = accept(session, batch, fix)
    doc = fixed["document"]["parsed"]
    # The original role stays as it was.
    assert roles(doc, ISSUER_P)["acquirer_agent"] == {"agent_id": acquirer_v}
    assert roles(doc, OTHER_ISSUER_P)["acquirer_agent"] == {"agent_id": acquirer_v}
    for issuer_p in (ISSUER_P, OTHER_ISSUER_P):
        assert resolved_product(fixed["document"]["yaml_text"], issuer_p, new_role) == acquirer_p


# ------------------------------------------------------ limits of the first row


def test_no_fix_when_the_vendor_already_owned_several_products(sessions):
    session = sessions.open(template=DEFAULT)
    grown = session.preview(second_product(ISSUER_V))
    assert grown["companion_fixes"]
    session.apply(grown["preview_id"])       # a draft may be invalid

    third = session.preview(second_product(ISSUER_V, "prod_alpha_third"))
    assert codes(third) == [PARTY_MISSING]
    assert third["companion_fixes"] == []
    # An edit that adds no product to the vendor offers nothing either.
    relabel = session.preview([op("update_vendor", vendor_id=ISSUER_V, vendor_label="Alpha")])
    assert codes(relabel) == [PARTY_MISSING]
    assert relabel["companion_fixes"] == []


def test_no_fix_for_a_vendor_created_with_two_products(sessions):
    session = sessions.open(template=DEFAULT)
    doc = copy.deepcopy(session.doc)
    after = registry.run_batch(doc, second_product(ISSUER_V)).doc
    report = validate_yaml_string(d.dump_yaml(after)).to_dict()
    assert [e["code"] for e in report["errors"]] == [PARTY_MISSING]
    # The vendor owned no product in the document before.
    before = copy.deepcopy(doc)
    before["world"]["vendor_agents"] = [
        v for v in before["world"]["vendor_agents"] if v["vendor_id"] != ISSUER_V]
    assert cf.companion_fixes(before, after, report) == []
    assert cf.companion_fixes(None, after, report) == []
    assert cf.companion_fixes(doc, after, report) != []


def test_a_side_whose_product_cannot_be_told_on_every_binding_product_gets_no_fix(sessions):
    """On the other issuer the cardholder role names the Pop, which owns no
    product: no role name can name the right product on both issuers."""
    session = sessions.open(template=DEFAULT)
    start = session.preview([op("set_role_binding", vendor_id=OTHER_ISSUER_V, product_id=OTHER_ISSUER_P,
                                role="cardholder_counterparty", selector={"agent_id": POP})])
    assert start["valid"] is True
    session.apply(start["preview_id"])

    batch = second_product(ISSUER_V)
    fix = offered(session.preview(batch), PARTY_MISSING)
    # The two sides that can be told are repaired; the fee side is not touched.
    assert fix["operations"] == [
        op("set_demand_parties", pipeline_profile_id=CARD_PROFILE,
           settlement_demand_id="sd_load_rail_to_issuer", creditor_role="product_role"),
        op("set_demand_parties", pipeline_profile_id=CARD_PROFILE,
           settlement_demand_id="sd_withdraw_issuer_to_rail", debtor_role="product_role"),
    ]
    assert "fee 'fee_issuer_cardholder_2pct' payer_role" in fix["text"].split("no fix is offered")[1]

    # With the fix the loader still reports the side that got none, and the
    # preview has nothing more to offer.
    body = session.preview(batch + fix["operations"])
    assert codes(body) == [PARTY_MISSING]
    assert "fee_issuer_cardholder_2pct" in body["validation"]["errors"][0]["message"]
    assert body["companion_fixes"] == []
    assert contract(body["document"]["parsed"], CARD_PROFILE,
                    "fee_issuer_cardholder_2pct")["payer_role"] == "cardholder_counterparty"


# ============================================ criterion 29: the load debtor


def bank_first_pop() -> list[dict[str, Any]]:
    """`bind_pop_custodian` with the opening row it requires. The fixture
    Pop has no opening funds, so its claim opens at zero."""
    return [
        op("bind_pop_custodian", pop_id=POP, custodian_product=dict(FIXTURE_BANK), cash_share=0.5),
        op("set_deposit_opening", **FIXTURE_BANK, holder_id=POP, claim_ref="own_funds",
           opening_amount=0.0),
    ]


def test_c29_banking_the_first_pop_offers_the_debtor_fix(sessions):
    session = sessions.open(template=FIXTURE)
    assert not any(p["own_funds"].get("custodian_product") for p in session.doc["world"]["pops"])
    batch = bank_first_pop()

    body = session.preview(batch)
    assert body["valid"] is False and codes(body) == [POP_SETTLEMENT]
    fix = offered(body, POP_SETTLEMENT)
    assert fix["fix_id"] == f"{POP_SETTLEMENT}:load_payer"
    # The fixture rail already triggers on Load-Funding: only the debtor changes.
    assert fix["operations"] == [
        op("set_demand_parties", pipeline_profile_id=RAIL_PROFILE,
           settlement_demand_id="sd_load_pop_to_rail", debtor_role="load_payer")]
    # Not applied unasked.
    assert contract(body["document"]["parsed"], RAIL_PROFILE,
                    "sd_load_pop_to_rail")["debtor_role"] == "ctx.pop"

    fixed = accept(session, batch, fix)["document"]["parsed"]
    demand = contract(fixed, RAIL_PROFILE, "sd_load_pop_to_rail")
    assert demand["debtor_role"] == "load_payer"
    assert demand["trigger_ids"] == ["Load", "Load-Funding"]


def test_c29_the_debtor_fix_adds_the_load_funding_triggers_kit_bank_pop_adds(sessions):
    session = sessions.open(template=FIXTURE)
    start = session.preview([
        op("update_settlement_demand", pipeline_profile_id=RAIL_PROFILE,
           settlement_demand_id="sd_load_pop_to_rail", trigger_ids=["Load"]),
        op("update_fee", pipeline_profile_id=RAIL_PROFILE, fee_id="fee_funding_rail_load",
           trigger_ids=["Load"]),
    ])
    assert start["valid"] is True          # no Pop is banked: nothing forwards Load-Funding
    session.apply(start["preview_id"])

    batch = bank_first_pop()
    fix = offered(session.preview(batch), POP_SETTLEMENT)
    assert fix["operations"] == [
        op("set_demand_parties", pipeline_profile_id=RAIL_PROFILE,
           settlement_demand_id="sd_load_pop_to_rail", debtor_role="load_payer"),
        op("update_settlement_demand", pipeline_profile_id=RAIL_PROFILE,
           settlement_demand_id="sd_load_pop_to_rail", trigger_ids=["Load", "Load-Funding"]),
        op("update_fee", pipeline_profile_id=RAIL_PROFILE, fee_id="fee_funding_rail_load",
           trigger_ids=["Load", "Load-Funding"]),
    ]
    accept(session, batch, fix)

    # The same document through the kit: it makes the same three changes itself.
    kit = session.preview([op("kit_bank_pop", pop_id=POP, custodian_product=dict(FIXTURE_BANK),
                              cash_share=0.5)])
    assert kit["valid"] is True and kit["companion_fixes"] == []
    by_kit = contract(kit["document"]["parsed"], RAIL_PROFILE, "sd_load_pop_to_rail")
    by_fix = contract(session.preview(batch + fix["operations"])["document"]["parsed"],
                      RAIL_PROFILE, "sd_load_pop_to_rail")
    assert by_kit == by_fix


async def test_c29_unbanking_the_last_pop_offers_the_debtor_fix_and_banking_it_again_too(sessions):
    session = sessions.open(template=DEFAULT)
    bank = session.doc["world"]["pops"][0]["own_funds"]["custodian_product"]
    assert bank == {"vendor_id": BANK_V, "product_id": BANK_P}
    unbank = [op("unbind_pop_custodian", pop_id=POP)]

    body = session.preview(unbank)
    assert body["valid"] is False and codes(body) == [POP_SETTLEMENT]
    fix = offered(body, POP_SETTLEMENT)
    assert fix["fix_id"] == f"{POP_SETTLEMENT}:ctx.pop"
    # Only the debtor: the Load-Funding triggers stay.
    assert fix["operations"] == [
        op("set_demand_parties", pipeline_profile_id=RAIL_PROFILE,
           settlement_demand_id="sd_load_pop_to_rail", debtor_role="ctx.pop")]
    assert contract(body["document"]["parsed"], RAIL_PROFILE,
                    "sd_load_pop_to_rail")["debtor_role"] == "load_payer"

    fixed = accept(session, unbank, fix)
    demand = contract(fixed["document"]["parsed"], RAIL_PROFILE, "sd_load_pop_to_rail")
    assert demand["debtor_role"] == "ctx.pop" and demand["trigger_ids"] == ["Load", "Load-Funding"]
    fee = contract(fixed["document"]["parsed"], RAIL_PROFILE, "fee_funding_rail_load")
    assert fee["trigger_ids"] == ["Load", "Load-Funding"]
    session.apply(fixed["preview_id"])

    # The unbanked world runs: every load is owed by the Pop and paid.
    events = await run_ticks(session.yaml_text, 5)
    loads = [i for i in of(events, "invoice_transaction_event")
             if i["settlement_demand_id"] == "sd_load_pop_to_rail"]
    paid = {r["invoice_id"] for r in of(events, "settlement_resolution_event")
            if r["final_status"] == "paid"}
    assert loads and all(i["debtor_agent_id"] == POP and i["debtor_product_id"] is None for i in loads)
    assert all(i["invoice_id"] in paid for i in loads)

    # Banking the first Pop of that world again offers the switch back.
    pop = session.doc["world"]["pops"][0]
    claim = 0.8 * d.money_amount(pop["own_funds"]["opening_amount"]) * pop["pop_count"]
    rebank = [
        op("bind_pop_custodian", pop_id=POP, custodian_product=dict(bank), cash_share=0.2),
        op("set_deposit_opening", vendor_id=BANK_V, product_id=BANK_P, holder_id=POP,
           claim_ref="own_funds", opening_amount=claim),
    ]
    again = session.preview(rebank)
    assert codes(again) == [POP_SETTLEMENT]
    back = offered(again, POP_SETTLEMENT)
    assert back["fix_id"] == f"{POP_SETTLEMENT}:load_payer"
    banked = accept(session, rebank, back)

    # The banked world runs: every load is owed by the Pop's bank and paid.
    events = await run_ticks(banked["document"]["yaml_text"], 5)
    loads = [i for i in of(events, "invoice_transaction_event")
             if i["settlement_demand_id"] == "sd_load_pop_to_rail"]
    paid = {r["invoice_id"] for r in of(events, "settlement_resolution_event")
            if r["final_status"] == "paid"}
    assert loads and all(i["debtor_agent_id"] == BANK_V and i["debtor_product_id"] == BANK_P
                         for i in loads)
    assert all(i["invoice_id"] in paid for i in loads)


def test_no_debtor_fix_for_another_cause_of_the_same_code(sessions):
    """`E_POP_SETTLEMENT_INVALID` for a funding demand that is missing: the
    debtor is in step, so there is nothing to offer."""
    session = sessions.open(template=DEFAULT)
    after = copy.deepcopy(session.doc)
    profile = d.find_profile(after, RAIL_PROFILE)
    for seq in profile["settlement_demand_sequences"]:
        seq["settlement_demands"] = [x for x in seq["settlement_demands"]
                                     if x["settlement_demand_id"] != "sd_withdraw_rail_to_pop"]
    report = validate_yaml_string(d.dump_yaml(after)).to_dict()
    assert [e["code"] for e in report["errors"]] == [POP_SETTLEMENT]
    assert cf.companion_fixes(session.doc, after, report) == []


def test_a_debtor_that_is_neither_token_is_left_alone(sessions):
    session = sessions.open(template=DEFAULT)
    batch = [op("set_demand_parties", pipeline_profile_id=RAIL_PROFILE,
                settlement_demand_id="sd_load_pop_to_rail", debtor_role="self_agent")]
    body = session.preview(batch)
    assert codes(body) == [POP_SETTLEMENT]
    assert body["companion_fixes"] == []


# ------------------------------------------------------------ nothing to offer


UNRELATED = (
    [op("update_vendor", vendor_id=ISSUER_V, vendor_label="Alpha Cards")],
    [op("set_fee_price", pipeline_profile_id=RAIL_PROFILE, fee_id="fee_funding_rail_load",
        amount_percentage=0.002)],
    [op("set_simulation", debug_history_default_ticks=5)],
)


@pytest.mark.parametrize("template", [DEFAULT, FIXTURE])
@pytest.mark.parametrize("batch", UNRELATED, ids=["label", "price", "simulation"])
def test_an_unrelated_edit_on_a_shipped_world_offers_nothing(sessions, template, batch):
    session = sessions.open(template=template)
    body = session.preview(batch)
    assert body["valid"] is True
    assert body["companion_fixes"] == []


def test_a_condition_the_loader_does_not_report_offers_nothing(sessions):
    """The fix repairs a code of the preview. A document the loader accepts,
    or rejects for another reason, gets none."""
    session = sessions.open(template=DEFAULT)
    after = registry.run_batch(session.doc, second_product(ISSUER_V)).doc
    assert cf.companion_fixes(session.doc, after, {"valid": True, "errors": []}) == []
    assert cf.companion_fixes(session.doc, after, {
        "valid": False, "errors": [{"code": "E_PIPELINE_PROFILE_NOT_FOUND", "message": "x"}]}) == []


# ------------------------------------------------------------ malformed drafts


def _reports_both() -> dict[str, Any]:
    return {"valid": False, "errors": [{"code": PARTY_MISSING}, {"code": POP_SETTLEMENT}]}


MALFORMED = {
    "not_a_mapping": ["a", "list"],
    "empty": {},
    "world_is_a_list": {"world": [1, 2], "pipeline": "text"},
    "vendors_of_any_type": {"world": {"vendor_agents": ["x", 3, None, {"vendor_id": 7},
                                                        {"vendor_id": "v", "products": "none"},
                                                        {"vendor_id": "w", "products": [
                                                            5, {"product_id": None},
                                                            {"product_id": "p", "pipeline_profile_id": ["q"],
                                                             "pipeline_role_bindings": "text"},
                                                            {"product_id": "s", "pipeline_profile_id": ["q"],
                                                             "product_class": ["GenericProduct"],
                                                             "balance_container_ref": "c"},
                                                            {"product_id": "t", "pipeline_profile_id": ["q"],
                                                             "product_class": "GenericProduct",
                                                             "balance_container_ref": "c"},
                                                            {"product_id": "q", "pipeline_profile_id": "prof",
                                                             "product_class": "GenericProduct",
                                                             "balance_container_ref": "c",
                                                             "pipeline_role_bindings": {"entity_roles": [
                                                                 "funding_rail_product"]}},
                                                            {"product_id": "r", "pipeline_profile_id": "prof",
                                                             "pipeline_role_bindings": {"entity_roles": {
                                                                 "a": None, "b": 4, "c": {"agent_id": 9},
                                                                 "d": {"local": "yes"}, "e": {},
                                                                 3: {"product_id": "r"},
                                                                 "funding_rail_product": {"product_id": ["x"]}}}},
                                                        ]}],
                                      "pops": ["x", {"pop_id": "p"}, {"own_funds": "none"},
                                               {"own_funds": {"custodian_product": 3}}]},
                            "pipeline": {"pipeline_profiles": [
                                None, "x", {"pipeline_profile_id": 3}, {"pipeline_profile_id": ["q"]},
                                {"pipeline_profile_id": "prof",
                                 "fee_sequences": ["x", {"fees": "none"}, {"fees": [
                                     3, {"fee_id": None}, {"fee_id": "f", "beneficiary_role": 4,
                                                           "payer_role": ["a"]},
                                     {"fee_id": "fee_funding_rail_load", "beneficiary_role": "a",
                                      "beneficiary_product_role": 5, "trigger_ids": "Load"},
                                     {"fee_id": "g", "beneficiary_role": "c", "payer_role": "d"}]}],
                                 "settlement_demand_sequences": {"not": "a list"}},
                                {"pipeline_profile_id": "rail",
                                 "settlement_demand_sequences": [{"settlement_demands": [
                                     {"settlement_demand_id": "sd_load_pop_to_rail",
                                      "debtor_role": ["ctx.pop"], "trigger_ids": {"a": 1}},
                                     {"settlement_demand_id": 4, "creditor_role": "a"}]}]},
                            ]}},
}


@pytest.mark.parametrize("name", sorted(MALFORMED))
def test_a_malformed_draft_gives_no_fix_and_does_not_raise(name):
    draft = MALFORMED[name]
    for before in (None, draft, {}, "text", MALFORMED["vendors_of_any_type"]):
        assert cf.companion_fixes(before, copy.deepcopy(draft), _reports_both()) == []
        if isinstance(draft, dict):
            # Each rule reads the draft itself; the guard around them is not
            # what keeps the preview standing.
            assert cf._party_product_fix(before, copy.deepcopy(draft)) is None
            assert cf._load_debtor_fix(before, copy.deepcopy(draft)) is None
    for report in (None, "text", {}, {"errors": "none"}, {"errors": [None, 3, {"code": 5}]}):
        assert cf.companion_fixes(None, copy.deepcopy(draft), report) == []


def test_a_shipped_world_cut_about_gives_no_fix_and_does_not_raise(sessions):
    """Each top-level part of a real document replaced by a value of another
    type, with both codes reported."""
    session = sessions.open(template=DEFAULT)
    grown = registry.run_batch(session.doc, second_product(ISSUER_V)).doc
    assert cf.companion_fixes(session.doc, grown, _reports_both())      # the whole document: a fix
    for path in (("world",), ("world", "vendor_agents"), ("world", "pops"), ("pipeline",),
                 ("pipeline", "pipeline_profiles")):
        for junk in (None, 3, "text", ["x"], {"x": 1}):
            cut = copy.deepcopy(grown)
            holder = cut
            for key in path[:-1]:
                holder = holder[key]
            holder[path[-1]] = junk
            assert isinstance(cf.companion_fixes(session.doc, cut, _reports_both()), list)
            assert isinstance(cf.companion_fixes(cut, grown, _reports_both()), list)
            for before, after in ((session.doc, cut), (cut, grown)):
                if isinstance(after, dict):
                    cf._party_product_fix(before, after)
                    cf._load_debtor_fix(before, after)


def test_a_preview_of_a_draft_that_fails_the_schema_still_answers(sessions):
    session = sessions.open(template=DEFAULT)
    body = session.preview([op("set_scenario", seed=7)] + second_product(ISSUER_V))
    assert "companion_fixes" in body and isinstance(body["companion_fixes"], list)


# ------------------------------------------------------------------ the source


def test_the_module_names_no_id_of_a_shipped_world():
    source = MODULE.read_text(encoding="utf-8")
    shipped: set[str] = set()
    for path in (ROOT / "configs" / "prototype_v3_runtime_example.yaml",
                 ROOT / "tests" / "fixtures" / "v3_pipeline_full.yaml"):
        doc = d.parse_yaml(path.read_text(encoding="utf-8"))
        for vendor, prod in d.iter_products(doc):
            shipped |= {vendor["vendor_id"], prod["product_id"]}
            shipped |= {r for r in d.entity_roles(prod) if r != "funding_rail_product"}
        shipped |= {p["pop_id"] for p in d.pops(doc)}
        for profile in d.profiles(doc):
            shipped.add(profile["pipeline_profile_id"])
            shipped |= {f["fee_id"] for _, f in d.iter_fees(profile)
                        if f["fee_id"] != "fee_funding_rail_load"}
            shipped |= {x["settlement_demand_id"] for _, x in d.iter_demands(profile)
                        if x["settlement_demand_id"] != "sd_load_pop_to_rail"}
    assert len(shipped) > 30
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", source))
    assert sorted(shipped & words) == []
