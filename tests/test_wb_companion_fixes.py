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
- a vendor or a product the batch renames is the same vendor and the same
  product: the fix is offered under the ids the batch leaves;
- a side written as `ctx.instrument.<role>` is pointed at a role of the
  instruments that names the product, and the text names a side that gets
  no fix;
- a new role is never bound on an instrument to name a product that
  instrument does not name yet: the simulation settles an instrument's paid
  demands at every product it names by `product_id`, so that side gets no
  fix;
- the limits of the table: no fix when the vendor already owned several
  products, none for a side whose product cannot be told on every product
  that binds the profile, none on an unrelated edit, none for another cause
  of the same code;
- a fix is never applied unasked, its operations are catalog calls that run
  as they stand, and a malformed draft gives an empty list.

Handoff 105 (ADR-0012 decisions 34 and 38, criteria 33 and 38):

- every entry of `companion_fixes[]` carries `kind`: `fix` for a repair of a
  loader code, `offer` for an optional change;
- criterion 33: on a world whose rail has a load fee under another id than
  the one the loader requires the trigger on, banking the first Pop (with
  `bind_pop_custodian` and the debtor fix, or with `kit_bank_pop`) names
  that fee and offers `update_fee` with `Load-Funding` added; the fee is
  unchanged unless the author accepts; run in the unchanged simulation, the
  fee left alone does not accrue on a banked load and the accepted one does;
- the offer is not made again by an edit elsewhere, and is made again when
  the batch changes that rail profile;
- criterion 38: a preview whose fix is withheld because the new role would
  add a product to the settlement chain of an instrument says so in
  `withheld_fixes[]` (`code`, the stable `reason`, `text`), whether or not
  a fix repairs other sides; the list is on every successful preview.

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
#: The rename record of a batch that renamed nothing.
NO_RENAMES = registry.NO_RENAMES

# The default world: two issuers on one card profile, one rail, one bank.
ISSUER_V, ISSUER_P = "vendor_alpha", "prod_prepaid_alpha"
OTHER_ISSUER_V, OTHER_ISSUER_P = "vendor_beta", "prod_prepaid_beta"
CARD_PROFILE = "prepaid_card_pipeline"
RAIL_P, RAIL_PROFILE = "prod_bank_transfer", "funding_rail_pipeline"
BANK_V, BANK_P = "vendor_proto_bank", "prod_proto_bank_deposits"
POP = "pop_main"
SECOND_P = "prod_alpha_second"
ACQUIRER_V, ACQUIRER_P = "vendor_acquirer_row", "prod_acquiring"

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
    assert set(fix) == {"fix_id", "kind", "code", "text", "operations"}
    assert fix["kind"] == "fix"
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


def acquirer_pays_the_cardholder_fee(*, issuers_name_its_product: bool) -> list[dict[str, Any]]:
    """Both issuers bind `acquirer_agent` to the acquirer's vendor alone and
    the cardholder fee of the card profile is paid through it. With
    `issuers_name_its_product` each issuer also names the acquirer's product
    by `product_id`, under a role name of its own."""
    setup = []
    for issuer_v, issuer_p, own in ((ISSUER_V, ISSUER_P, "acquirer_of_a"),
                                    (OTHER_ISSUER_V, OTHER_ISSUER_P, "acquirer_of_b")):
        setup.append(op("set_role_binding", vendor_id=issuer_v, product_id=issuer_p,
                        role="acquirer_agent", selector={"agent_id": ACQUIRER_V}))
        if issuers_name_its_product:
            setup.append(op("set_role_binding", vendor_id=issuer_v, product_id=issuer_p, role=own,
                            selector={"product_id": ACQUIRER_P}))
    setup.append(op("set_fee_parties", pipeline_profile_id=CARD_PROFILE,
                    fee_id="fee_issuer_cardholder_2pct", payer_role="acquirer_agent"))
    return setup


async def same_money_events(before_yaml: str, after_yaml: str, ticks: int = 20) -> list[dict]:
    """Both worlds for `ticks` ticks: every invoice, settlement and transfer
    event is the same. Returns the events of the second world."""
    plain = await run_ticks(before_yaml, ticks)
    edited = await run_ticks(after_yaml, ticks)
    for name in ("invoice_transaction_event", "settlement_resolution_event", "value_transfer_event"):
        assert of(edited, name) == of(plain, name), name
    return edited


async def test_a_role_is_added_on_every_binding_product_when_none_names_the_product(sessions):
    """The scheme fee is paid through a role the scheme product binds to the
    first issuer's vendor alone. No role of the scheme product names that
    issuer's product, so the fix binds a new one on the scheme product. The
    scheme product is no instrument, so the role adds nothing to a chain:
    the money events of twenty ticks are those of the world before the batch."""
    scheme_v, scheme_p = "vendor_scheme", "prod_scheme_access"
    session = started(
        sessions, op("set_scenario", start_date="2026-01-20"),
        op("set_role_binding", vendor_id=scheme_v, product_id=scheme_p, role="client",
           selector={"agent_id": ISSUER_V}),
        scheme_fee_parties(payer_role="client"))
    batch = second_product(ISSUER_V)
    fix = offered(session.preview(batch), PARTY_MISSING)
    assert fix["fix_id"] == f"{PARTY_MISSING}:{ISSUER_V}"
    new_role = fix["operations"][0]["args"]["role"]
    assert new_role not in roles(session.doc, scheme_p)
    assert fix["operations"] == [
        op("set_role_binding", vendor_id=scheme_v, product_id=scheme_p, role=new_role,
           selector={"product_id": ISSUER_P}),
        scheme_fee_parties(payer_role=new_role),
        *issuer_sides(),
    ]
    assert "a role that is new is bound with set_role_binding" in fix["text"]
    assert "no fix is offered" not in fix["text"]
    fixed = accept(session, batch, fix)
    doc = fixed["document"]["parsed"]
    assert roles(doc, scheme_p)["client"] == {"agent_id": ISSUER_V}     # the original role stays
    assert resolved_product(fixed["document"]["yaml_text"], scheme_p, new_role) == ISSUER_P

    edited = await same_money_events(session.yaml_text, fixed["document"]["yaml_text"])
    owed = [i for i in of(edited, "invoice_transaction_event") if i.get("fee_id") == SCHEME_FEE]
    assert owed and {(i["debtor_agent_id"], i["debtor_product_id"]) for i in owed} == {(ISSUER_V, ISSUER_P)}


async def test_a_new_role_on_an_instrument_may_name_a_product_the_instrument_already_names(sessions):
    """Each issuer already names the acquirer's product by `product_id`,
    under a role name of its own, so no one role names it on both. The new
    role names a product both instruments name already: nothing joins their
    chains, and the money events of twenty ticks are those of the world
    before the batch."""
    session = started(sessions, *acquirer_pays_the_cardholder_fee(issuers_name_its_product=True))
    batch = second_product(ACQUIRER_V)
    fix = offered(session.preview(batch), PARTY_MISSING)
    assert fix["fix_id"] == f"{PARTY_MISSING}:{ACQUIRER_V}"
    new_role = fix["operations"][-1]["args"]["payer_role"]
    assert new_role not in roles(session.doc, ISSUER_P)
    assert fix["operations"] == [
        op("set_role_binding", vendor_id=ISSUER_V, product_id=ISSUER_P, role=new_role,
           selector={"product_id": ACQUIRER_P}),
        op("set_role_binding", vendor_id=OTHER_ISSUER_V, product_id=OTHER_ISSUER_P, role=new_role,
           selector={"product_id": ACQUIRER_P}),
        op("set_fee_parties", pipeline_profile_id=CARD_PROFILE, fee_id="fee_issuer_cardholder_2pct",
           payer_role=new_role),
    ]
    assert "no fix is offered" not in fix["text"]
    fixed = accept(session, batch, fix)
    doc = fixed["document"]["parsed"]
    for issuer_p in (ISSUER_P, OTHER_ISSUER_P):
        assert roles(doc, issuer_p)["acquirer_agent"] == {"agent_id": ACQUIRER_V}
        assert resolved_product(fixed["document"]["yaml_text"], issuer_p, new_role) == ACQUIRER_P
    await same_money_events(session.yaml_text, fixed["document"]["yaml_text"])


def test_no_new_role_on_an_instrument_names_a_product_it_does_not_name_yet(sessions):
    """Neither issuer names the acquirer's product. A new role would add it
    to the chain of both instruments, so the side gets no fix; it is the
    only such side, so nothing is offered and the loader's error stands."""
    session = started(sessions, *acquirer_pays_the_cardholder_fee(issuers_name_its_product=False))
    body = session.preview(second_product(ACQUIRER_V))
    assert codes(body) == [PARTY_MISSING]
    assert "fee_issuer_cardholder_2pct" in body["validation"]["errors"][0]["message"]
    assert body["companion_fixes"] == []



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
    assert cf.companion_fixes(before, after, report, NO_RENAMES) == []
    assert cf.companion_fixes(None, after, report, NO_RENAMES) == []
    assert cf.companion_fixes(doc, after, report, NO_RENAMES) != []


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


# ------------------------------------- a rename in the same batch (row 1)

SCHEME_PROFILE, SCHEME_FEE = "scheme_access_pipeline", "fee_scheme_access"
ISSUER_SIDES = [
    ("set_fee_parties", "fee_id", "fee_issuer_cardholder_2pct", "payer_role"),
    ("set_demand_parties", "settlement_demand_id", "sd_load_rail_to_issuer", "creditor_role"),
    ("set_demand_parties", "settlement_demand_id", "sd_withdraw_issuer_to_rail", "debtor_role"),
]


def issuer_sides(role: str = "product_role") -> list[dict[str, Any]]:
    """The three sides of the issuer profile that name the issuer alone, set
    to a role."""
    return [op(name, pipeline_profile_id=CARD_PROFILE, **{id_field: contract_id, side: role})
            for name, id_field, contract_id, side in ISSUER_SIDES]


def rename_vendor(new_id: str, vendor_id: str = ISSUER_V) -> dict[str, Any]:
    return op("rename_vendor", vendor_id=vendor_id, new_vendor_id=new_id)


def rename_product(new_id: str, product_id: str = ISSUER_P) -> dict[str, Any]:
    return op("rename_product", product_id=product_id, new_product_id=new_id)


RENAMED = {
    "vendor_then_product_added": (
        [rename_vendor("vendor_a2"), *second_product("vendor_a2")], "vendor_a2", ISSUER_P),
    "product_added_then_vendor": (
        [*second_product(ISSUER_V), rename_vendor("vendor_a2")], "vendor_a2", ISSUER_P),
    "original_product": (
        [rename_product("prod_pa"), *second_product(ISSUER_V)], ISSUER_V, "prod_pa"),
    "original_product_twice": (
        [rename_product("prod_pa"), *second_product(ISSUER_V), rename_product("prod_pb", "prod_pa")],
        ISSUER_V, "prod_pb"),
    "product_and_vendor": (
        [*second_product(ISSUER_V), rename_product("prod_pa"), rename_vendor("vendor_a2")],
        "vendor_a2", "prod_pa"),
    "the_added_product": (
        [*second_product(ISSUER_V), rename_product("prod_second_renamed", SECOND_P)], ISSUER_V, ISSUER_P),
}


@pytest.mark.parametrize("name", sorted(RENAMED))
def test_a_vendor_or_product_renamed_in_the_same_batch_still_gets_the_party_fix(sessions, name):
    batch, vendor_now, product_now = RENAMED[name]
    session = sessions.open(template=DEFAULT)
    body = session.preview(batch)
    assert codes(body) == [PARTY_MISSING]
    fix = offered(body, PARTY_MISSING)
    # The fix names the vendor and its original product by the ids the batch leaves.
    assert fix["fix_id"] == f"{PARTY_MISSING}:{vendor_now}"
    assert f"product '{product_now}' of vendor '{vendor_now}'" in fix["text"]
    assert fix["operations"] == issuer_sides()

    fixed = accept(session, batch, fix)
    text = fixed["document"]["yaml_text"]
    for role in ("product_role",):
        assert resolved_product(text, product_now, role) == product_now
        assert resolved_product(text, OTHER_ISSUER_P, role) == OTHER_ISSUER_P
    assert roles(fixed["document"]["parsed"], product_now)["self_agent"] == {"agent_id": vendor_now}


def test_the_rename_record_of_the_batch_is_what_matches_the_vendor_before(sessions):
    """The finder knows a vendor of the session document by the id it has
    after the batch only through the record the session hands it."""
    session = sessions.open(template=DEFAULT)
    batch = [rename_vendor("vendor_a2"), rename_product("prod_pa"), *second_product("vendor_a2")]
    ctx = registry.run_batch(session.doc, batch)
    report = validate_yaml_string(d.dump_yaml(ctx.doc)).to_dict()
    assert [e["code"] for e in report["errors"]] == [PARTY_MISSING]

    renames = ctx.renames
    assert renames.product(ISSUER_P, ISSUER_V) == ("vendor_a2", "prod_pa")
    assert renames.product(OTHER_ISSUER_P, OTHER_ISSUER_V) == (OTHER_ISSUER_V, OTHER_ISSUER_P)
    assert cf.companion_fixes(session.doc, ctx.doc, report, NO_RENAMES) == []
    (fix,) = cf.companion_fixes(session.doc, ctx.doc, report, renames)
    assert fix["fix_id"] == f"{PARTY_MISSING}:vendor_a2" and fix["operations"] == issuer_sides()
    assert session.preview(batch)["companion_fixes"] == [fix]

    # A batch that renames nothing hands over an empty record: every id is its own.
    for plain in (registry.run_batch(session.doc, second_product(ISSUER_V)),
                  registry.run_batch(session.doc, [op("set_scenario", seed=7)])):
        for empty in (plain.renames, NO_RENAMES):
            assert empty.product(ISSUER_P, ISSUER_V) == (ISSUER_V, ISSUER_P)
            assert empty.of("vendor", ISSUER_V) == ISSUER_V
    plain = registry.run_batch(session.doc, second_product(ISSUER_V))
    report = validate_yaml_string(d.dump_yaml(plain.doc)).to_dict()
    assert (cf.companion_fixes(session.doc, plain.doc, report, plain.renames)
            == cf.companion_fixes(session.doc, plain.doc, report, NO_RENAMES) != [])


def test_a_rename_of_another_vendor_in_the_batch_changes_nothing_of_the_fix(sessions):
    session = sessions.open(template=DEFAULT)
    plain = offered(session.preview(second_product(ISSUER_V)), PARTY_MISSING)
    batch = [rename_vendor("vendor_b2", OTHER_ISSUER_V), rename_product("prod_pb", OTHER_ISSUER_P),
             *second_product(ISSUER_V)]
    fix = offered(session.preview(batch), PARTY_MISSING)
    assert fix == plain
    text = accept(session, batch, fix)["document"]["yaml_text"]
    assert resolved_product(text, ISSUER_P, "product_role") == ISSUER_P
    assert resolved_product(text, "prod_pb", "product_role") == "prod_pb"


def test_no_fix_for_a_renamed_vendor_that_already_owned_several_products(sessions):
    session = sessions.open(template=DEFAULT)
    grown = session.preview(second_product(ISSUER_V))
    session.apply(grown["preview_id"])       # a draft may be invalid
    third = session.preview([rename_vendor("vendor_a2"), *second_product("vendor_a2", "prod_alpha_third")])
    assert codes(third) == [PARTY_MISSING]
    assert third["companion_fixes"] == []
    # A rename alone adds no product: nothing is offered.
    session = sessions.open(template=DEFAULT)
    body = session.preview([rename_vendor("vendor_a2"), rename_product("prod_pa")])
    assert body["valid"] is True and body["companion_fixes"] == []


async def test_after_the_fix_the_renamed_original_product_pays_and_receives_as_before(sessions):
    """The world with the rename, the second product and the fix, beside the
    world with the rename alone, in the unchanged simulation."""
    session = sessions.open(template=DEFAULT)
    renames = [rename_vendor("vendor_a2"), rename_product("prod_pa")]
    base = session.preview(renames)
    assert base["valid"] is True
    batch = [*second_product(ISSUER_V), *renames]
    fixed = accept(session, batch, offered(session.preview(batch), PARTY_MISSING))

    ticks = 20
    plain = await run_ticks(base["document"]["yaml_text"], ticks)
    edited = await run_ticks(fixed["document"]["yaml_text"], ticks)
    for name in ("invoice_transaction_event", "settlement_resolution_event", "value_transfer_event"):
        assert of(edited, name) == of(plain, name), name
    invoices = of(edited, "invoice_transaction_event")
    paid = {r["invoice_id"] for r in of(edited, "settlement_resolution_event")
            if r["final_status"] == "paid"}
    received = [i for i in invoices if i.get("settlement_demand_id") == "sd_load_rail_to_issuer"
                and i["creditor_agent_id"] == "vendor_a2"]
    assert received and all(i["creditor_product_id"] == "prod_pa" and i["invoice_id"] in paid
                            for i in received)
    assert not [i for i in invoices if SECOND_P in (i["creditor_product_id"], i["debtor_product_id"])]


def test_a_rename_record_that_cannot_be_read_gives_no_fix_and_does_not_raise(sessions):
    session = sessions.open(template=DEFAULT)
    after = registry.run_batch(session.doc, second_product(ISSUER_V)).doc
    report = {"valid": False, "errors": [{"code": PARTY_MISSING}]}

    class Broken:
        def product(self, product_id, vendor_id=None):
            raise RuntimeError("no record")

    class Junk:
        def product(self, product_id, vendor_id=None):
            return ["not", "an id"], {"nor": "this"}

    for renames in (Broken(), Junk(), object(), "text", 7):
        assert cf.companion_fixes(session.doc, after, report, renames) == []


def test_the_session_calls_the_finder_one_way_whatever_the_batch(sessions, monkeypatch):
    """The finder takes (before, after, validation, renames) for every
    preview. A batch that renamed nothing hands over an empty record."""
    session = sessions.open(template=DEFAULT)
    calls: list[tuple] = []

    def finder(before, after, validation, renames):
        calls.append((before, after, validation, renames))
        return []

    monkeypatch.setattr(cf, "companion_fixes", finder)
    plain = session.preview(second_product(ISSUER_V))
    renamed = session.preview([rename_vendor("vendor_a2"), *second_product("vendor_a2")])
    assert plain["companion_fixes"] == renamed["companion_fixes"] == [] and len(calls) == 2
    for body, (before, after, validation, renames) in zip((plain, renamed), calls):
        assert before is session.doc and after is body["document"]["parsed"]
        assert validation is body["validation"]
        assert isinstance(renames, registry.FinalIds)
    assert calls[0][3].product(ISSUER_P, ISSUER_V) == (ISSUER_V, ISSUER_P)
    assert calls[1][3].product(ISSUER_P, ISSUER_V) == ("vendor_a2", ISSUER_P)
    # A finder of another call form is a finder that fails: the preview stands and reports none.
    monkeypatch.setattr(cf, "companion_fixes", lambda before, after, validation: [{"fix_id": "x"}])
    assert session.preview(second_product(ISSUER_V))["companion_fixes"] == []


# ------------------------------ a side read through the instrument (row 1)


def through_instrument(role: str) -> str:
    return f"ctx.instrument.{role}"


def scheme_fee_parties(**sides: Any) -> dict[str, Any]:
    return op("set_fee_parties", pipeline_profile_id=SCHEME_PROFILE, fee_id=SCHEME_FEE, **sides)


def started(sessions, *setup: dict[str, Any]) -> EditorSession:
    """The default world with a valid setup batch applied."""
    session = sessions.open(template=DEFAULT)
    body = session.preview(list(setup))
    assert body["valid"] is True and body["companion_fixes"] == [], codes(body)
    session.apply(body["preview_id"])
    return session


def test_a_side_read_through_the_instrument_is_pointed_at_a_role_of_the_instruments(sessions):
    """The scheme fee is paid by `ctx.instrument.self_agent`, which both
    issuers bind to their vendor alone. Both already bind `product_role` to
    their own product, so the side is read through that role instead."""
    session = started(sessions, scheme_fee_parties(payer_role=through_instrument("self_agent")))
    before = copy.deepcopy(session.doc)
    batch = second_product(ISSUER_V)

    body = session.preview(batch)
    assert codes(body) == [PARTY_MISSING]
    fix = offered(body, PARTY_MISSING)
    assert fix["fix_id"] == f"{PARTY_MISSING}:{ISSUER_V}"
    assert fix["operations"] == [
        scheme_fee_parties(payer_role=through_instrument("product_role")), *issuer_sides()]
    assert "'ctx.instrument.product_role'" in fix["text"]
    assert f"fee '{SCHEME_FEE}' payer_role of profile '{SCHEME_PROFILE}'" in fix["text"]
    assert "no fix is offered" not in fix["text"]

    fixed = accept(session, batch, fix)
    doc = fixed["document"]["parsed"]
    assert contract(doc, SCHEME_PROFILE, SCHEME_FEE)["payer_role"] == "ctx.instrument.product_role"
    # No binding changed: the role the side read before stays as it was.
    for issuer_p in (ISSUER_P, OTHER_ISSUER_P):
        assert roles(doc, issuer_p) == roles(before, issuer_p)


async def test_after_the_fix_the_fee_read_through_the_instrument_is_paid_by_the_original_product(sessions):
    """Twenty ticks of the fixed world beside the world without the second
    product: the scheme fee is invoiced to and paid by the original product
    of the issuer that grew, and by the other issuer's own product. The fee
    is invoiced on the first day of the next month and due five days later,
    so the world starts late in a month and the run goes past both days."""
    session = started(sessions, op("set_scenario", start_date="2026-01-20"),
                      scheme_fee_parties(payer_role=through_instrument("self_agent")))
    batch = second_product(ISSUER_V)
    fixed = accept(session, batch, offered(session.preview(batch), PARTY_MISSING))

    ticks = 20
    plain = await run_ticks(session.yaml_text, ticks)
    edited = await run_ticks(fixed["document"]["yaml_text"], ticks)
    for name in ("invoice_transaction_event", "settlement_resolution_event", "value_transfer_event"):
        assert of(edited, name) == of(plain, name), name
    assert of(edited, "operator_message_event") == []

    accrued = [f for f in of(edited, "fee_accrual_event") if f["fee_id"] == SCHEME_FEE]
    assert {f["payer_role"] for f in accrued} == {"ctx.instrument.product_role"}
    assert {(f["payer_agent_id"], f["payer_product_id"]) for f in accrued} == {
        (ISSUER_V, ISSUER_P), (OTHER_ISSUER_V, OTHER_ISSUER_P)}

    invoices = [i for i in of(edited, "invoice_transaction_event") if i.get("fee_id") == SCHEME_FEE]
    paid = {r["invoice_id"] for r in of(edited, "settlement_resolution_event")
            if r["final_status"] == "paid"}
    for issuer_v, issuer_p in ((ISSUER_V, ISSUER_P), (OTHER_ISSUER_V, OTHER_ISSUER_P)):
        owed = [i for i in invoices if i["debtor_agent_id"] == issuer_v]
        assert owed, issuer_v
        assert all(i["debtor_product_id"] == issuer_p and i["invoice_id"] in paid for i in owed)
    assert not [i for i in invoices if i["debtor_product_id"] == SECOND_P]


KEPT_OFF = "no fix is offered where a new role on an instrument would name a product"


def first_issuer_pays_for_both_cards(*more: dict[str, Any]) -> list[dict[str, Any]]:
    """Both issuers bind `scheme_payer` to the first issuer's vendor alone,
    and the scheme fee is paid through the instrument's `scheme_payer`: the
    first issuer pays the scheme fee of either card."""
    payer = {"agent_id": ISSUER_V}
    return [
        op("set_role_binding", vendor_id=ISSUER_V, product_id=ISSUER_P, role="scheme_payer", selector=payer),
        op("set_role_binding", vendor_id=OTHER_ISSUER_V, product_id=OTHER_ISSUER_P, role="scheme_payer",
           selector=payer),
        scheme_fee_parties(payer_role=through_instrument("scheme_payer")),
        *more,
    ]


def test_no_role_is_added_on_another_instrument_to_name_the_product_that_grew(sessions):
    """No role names the first issuer's product on both instruments. A new
    one would name it on the other issuer's instrument, which does not name
    it yet, and so add it to the chain of that instrument. The scheme fee
    gets no fix and is named; the sides of the issuer profile are repaired."""
    session = started(sessions, *first_issuer_pays_for_both_cards())
    before = copy.deepcopy(session.doc)
    batch = second_product(ISSUER_V)
    fix = offered(session.preview(batch), PARTY_MISSING)
    assert fix["operations"] == issuer_sides()
    not_fixed = fix["text"].split(KEPT_OFF)[1]
    assert f"fee '{SCHEME_FEE}' payer_role of profile '{SCHEME_PROFILE}'" in not_fixed
    assert "a role that is new is bound" not in fix["text"]

    body = session.preview(batch + fix["operations"])
    assert codes(body) == [PARTY_MISSING]
    assert SCHEME_FEE in body["validation"]["errors"][0]["message"]
    assert body["companion_fixes"] == []
    doc = body["document"]["parsed"]
    assert contract(doc, SCHEME_PROFILE, SCHEME_FEE)["payer_role"] == "ctx.instrument.scheme_payer"
    for issuer_p in (ISSUER_P, OTHER_ISSUER_P):
        assert roles(doc, issuer_p) == roles(before, issuer_p)


def test_a_bound_side_and_a_side_read_through_the_instrument_are_kept_off_alike(sessions):
    """The same role read on the same two instruments, once as a bound role
    of the card profile and once through the instrument: neither side gets a
    new role, both are named, and no role binding is offered."""
    session = started(sessions, *first_issuer_pays_for_both_cards(
        op("set_fee_parties", pipeline_profile_id=CARD_PROFILE, fee_id="fee_issuer_cardholder_2pct",
           payer_role="scheme_payer")))
    batch = second_product(ISSUER_V)
    fix = offered(session.preview(batch), PARTY_MISSING)
    assert fix["operations"] == issuer_sides()[1:]
    not_fixed = fix["text"].split(KEPT_OFF)[1]
    assert f"fee '{SCHEME_FEE}' payer_role of profile '{SCHEME_PROFILE}'" in not_fixed
    assert f"fee 'fee_issuer_cardholder_2pct' payer_role of profile '{CARD_PROFILE}'" in not_fixed
    body = session.preview(batch + fix["operations"])
    assert codes(body) == [PARTY_MISSING] and body["companion_fixes"] == []


async def test_a_role_that_names_another_product_on_an_instrument_settles_its_loads_there_too(sessions):
    """What the rule above rests on, in the unchanged simulation. One role
    binding that names the first issuer's product on the other issuer's
    instrument, and nothing else: the first issuer's profile then also
    accrues `sd_load_rail_to_issuer` for the other card's loads, so the rail
    is invoiced for more than the Pop paid it."""
    session = started(sessions, *first_issuer_pays_for_both_cards())
    body = session.preview([op("set_role_binding", vendor_id=OTHER_ISSUER_V, product_id=OTHER_ISSUER_P,
                               role="scheme_payer_product", selector={"product_id": ISSUER_P})])
    assert body["valid"] is True

    def load_invoices(events: list[dict]) -> dict[str, tuple[int, float]]:
        out: dict[str, list[float]] = {}
        for i in of(events, "invoice_transaction_event"):
            if i.get("settlement_demand_id") in ("sd_load_pop_to_rail", "sd_load_rail_to_issuer"):
                out.setdefault(i["creditor_product_id"], []).append(float(i["amount"]["amount"]))
        return {creditor: (len(amounts), round(sum(amounts), 2)) for creditor, amounts in out.items()}

    ticks = 20
    plain = load_invoices(await run_ticks(session.yaml_text, ticks))
    bound = load_invoices(await run_ticks(body["document"]["yaml_text"], ticks))
    # Before: one issuer invoice per load, and the rail passes on what it received.
    assert plain[ISSUER_P][0] == plain[OTHER_ISSUER_P][0] == ticks
    assert round(plain[ISSUER_P][1] + plain[OTHER_ISSUER_P][1], 2) == plain[RAIL_P][1]
    # With the role: the first issuer is paid for the other card's loads as well.
    assert bound[ISSUER_P][0] == 2 * ticks and bound[OTHER_ISSUER_P][0] == ticks
    assert round(bound[ISSUER_P][1] + bound[OTHER_ISSUER_P][1], 2) > bound[RAIL_P][1]


def test_a_side_read_through_the_instrument_that_cannot_be_told_is_named_as_not_fixed(sessions):
    """On the other issuer the role names the Pop, which owns no product: no
    role name can name the right product on both instruments."""
    session = started(
        sessions,
        op("set_role_binding", vendor_id=ISSUER_V, product_id=ISSUER_P, role="fee_party",
           selector={"agent_id": ISSUER_V}),
        op("set_role_binding", vendor_id=OTHER_ISSUER_V, product_id=OTHER_ISSUER_P, role="fee_party",
           selector={"agent_id": POP}),
        scheme_fee_parties(payer_role=through_instrument("fee_party")))
    batch = second_product(ISSUER_V)
    fix = offered(session.preview(batch), PARTY_MISSING)
    # The sides of the issuer profile are repaired; the scheme fee is not touched.
    assert fix["operations"] == issuer_sides()
    not_fixed = fix["text"].split("no fix is offered")[1]
    assert f"fee '{SCHEME_FEE}' payer_role of profile '{SCHEME_PROFILE}'" in not_fixed
    assert "every instrument that binds the role" in not_fixed

    body = session.preview(batch + fix["operations"])
    assert codes(body) == [PARTY_MISSING]
    assert SCHEME_FEE in body["validation"]["errors"][0]["message"]
    assert body["companion_fixes"] == []
    assert contract(body["document"]["parsed"], SCHEME_PROFILE, SCHEME_FEE)["payer_role"] == \
        "ctx.instrument.fee_party"


def test_a_beneficiary_and_demand_sides_read_through_the_instrument(sessions):
    """A fee beneficiary read through the instrument keeps its role and is
    given `beneficiary_product_role`; a demand side is set itself."""
    session = started(
        sessions,
        scheme_fee_parties(beneficiary_role=through_instrument("self_agent"),
                           clear=["beneficiary_product_role"], payer_role="self_product"),
        op("set_demand_parties", pipeline_profile_id=SCHEME_PROFILE,
           settlement_demand_id="sd_scheme_purchase_clearing", debtor_role=through_instrument("self_agent")),
        op("set_demand_parties", pipeline_profile_id=SCHEME_PROFILE,
           settlement_demand_id="sd_scheme_refund_clearing", creditor_role=through_instrument("self_agent")))
    batch = second_product(ISSUER_V)
    fix = offered(session.preview(batch), PARTY_MISSING)
    named = through_instrument("product_role")
    assert fix["operations"] == [
        scheme_fee_parties(beneficiary_product_role=named),
        op("set_demand_parties", pipeline_profile_id=SCHEME_PROFILE,
           settlement_demand_id="sd_scheme_purchase_clearing", debtor_role=named),
        op("set_demand_parties", pipeline_profile_id=SCHEME_PROFILE,
           settlement_demand_id="sd_scheme_refund_clearing", creditor_role=named),
        *issuer_sides(),
    ]
    fee = contract(accept(session, batch, fix)["document"]["parsed"], SCHEME_PROFILE, SCHEME_FEE)
    assert fee["beneficiary_role"] == "ctx.instrument.self_agent"
    assert fee["beneficiary_product_role"] == named


def test_a_copy_of_the_instrument_is_named_by_itself_through_the_instrument(sessions):
    """A product the batch adds to the same vendor: read through the
    instrument, the reused role names the copy on the copy."""
    session = started(sessions, scheme_fee_parties(payer_role=through_instrument("self_agent")))
    copy_id = "prod_prepaid_alpha_copy"
    batch = [op("clone_product", product_id=ISSUER_P, new_product_id=copy_id)]
    fix = offered(session.preview(batch), PARTY_MISSING)
    assert fix["operations"] == [
        scheme_fee_parties(payer_role=through_instrument("product_role")), *issuer_sides()]
    text = accept(session, batch, fix)["document"]["yaml_text"]
    for target in (ISSUER_P, copy_id, OTHER_ISSUER_P):
        assert resolved_product(text, target, "product_role") == target


def test_a_beneficiary_read_partly_through_the_instrument_is_named_as_not_fixed(sessions):
    """The beneficiary role is read on the scheme product and its product
    role on the instrument: no one role names the product."""
    scheme_v = "vendor_scheme"
    session = started(sessions, scheme_fee_parties(
        beneficiary_role="self_agent", beneficiary_product_role=through_instrument("self_agent")))
    batch = second_product(scheme_v)
    fix = offered(session.preview(batch), PARTY_MISSING)
    assert fix["fix_id"] == f"{PARTY_MISSING}:{scheme_v}"
    assert [o["op"] for o in fix["operations"]] == ["set_demand_parties", "set_demand_parties"]
    assert f"fee '{SCHEME_FEE}' beneficiary_role of profile '{SCHEME_PROFILE}'" in \
        fix["text"].split("no fix is offered")[1]
    body = session.preview(batch + fix["operations"])
    assert codes(body) == [PARTY_MISSING] and body["companion_fixes"] == []


def test_another_context_reference_is_never_such_a_side(sessions):
    """`ctx.instrument` names the instrument product itself: the shipped
    scheme, processor and rail fees need no fix when an issuer grows."""
    session = sessions.open(template=DEFAULT)
    fix = offered(session.preview(second_product(ISSUER_V)), PARTY_MISSING)
    assert {o["args"]["pipeline_profile_id"] for o in fix["operations"]} == {CARD_PROFILE}
    assert "no fix is offered" not in fix["text"]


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
    assert cf.companion_fixes(session.doc, after, report, NO_RENAMES) == []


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
    assert body["withheld_fixes"] == []


def test_a_condition_the_loader_does_not_report_offers_nothing(sessions):
    """The fix repairs a code of the preview. A document the loader accepts,
    or rejects for another reason, gets none."""
    session = sessions.open(template=DEFAULT)
    after = registry.run_batch(session.doc, second_product(ISSUER_V)).doc
    assert cf.companion_fixes(session.doc, after, {"valid": True, "errors": []}, NO_RENAMES) == []
    assert cf.companion_fixes(session.doc, after, {
        "valid": False, "errors": [{"code": "E_PIPELINE_PROFILE_NOT_FOUND", "message": "x"}]}, NO_RENAMES) == []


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
                                               {"own_funds": {"custodian_product": 3}},
                                               {"product_links": "none"},
                                               {"product_links": [3, None, {"vendor_id": ["w"]},
                                                                  {"vendor_id": "w", "product_id": "r"},
                                                                  {"vendor_id": "w", "product_id": {"p": 1}}]}]},
                            "pipeline": {"pipeline_profiles": [
                                None, "x", {"pipeline_profile_id": 3}, {"pipeline_profile_id": ["q"]},
                                {"pipeline_profile_id": "prof",
                                 "fee_sequences": ["x", {"fees": "none"}, {"fees": [
                                     3, {"fee_id": None}, {"fee_id": "f", "beneficiary_role": 4,
                                                           "payer_role": ["a"]},
                                     {"fee_id": "fee_funding_rail_load", "beneficiary_role": "a",
                                      "beneficiary_product_role": 5, "trigger_ids": "Load"},
                                     {"fee_id": "g", "beneficiary_role": "c", "payer_role": "d"},
                                     {"fee_id": "h", "beneficiary_role": "ctx.instrument.c",
                                      "beneficiary_product_role": "ctx.instrument.", "payer_role": "ctx.instrument.d"},
                                     {"fee_id": "i", "beneficiary_role": "a",
                                      "beneficiary_product_role": "ctx.instrument.3", "payer_role": "ctx.instrument"},
                                     {"fee_id": "j", "beneficiary_role": "ctx.instrument.a",
                                      "beneficiary_product_role": "b", "payer_role": "ctx.instrument.a.b"}]}],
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
        assert cf.companion_fixes(before, copy.deepcopy(draft), _reports_both(), NO_RENAMES) == []
        if isinstance(draft, dict):
            # Each rule reads the draft itself; the guard around them is not
            # what keeps the preview standing.
            assert cf._party_product_fix(before, copy.deepcopy(draft), NO_RENAMES) is None
            assert cf._load_debtor_fix(before, copy.deepcopy(draft)) is None
    for report in (None, "text", {}, {"errors": "none"}, {"errors": [None, 3, {"code": 5}]}):
        assert cf.companion_fixes(None, copy.deepcopy(draft), report, NO_RENAMES) == []
        assert cf.withheld_fixes(None, copy.deepcopy(draft), report, NO_RENAMES) == []
    for before in (None, draft, {}, "text", MALFORMED["vendors_of_any_type"]):
        assert cf.withheld_fixes(before, copy.deepcopy(draft), _reports_both(), NO_RENAMES) == []
        if isinstance(draft, dict):
            # The offers read the draft themselves too, with any rename record.
            for renames in (NO_RENAMES, object(), "text"):
                assert cf._load_fee_offers(before, copy.deepcopy(draft), renames, True) == []
                assert cf._load_fee_offers(before, copy.deepcopy(draft), renames, False) == []


def test_a_shipped_world_cut_about_gives_no_fix_and_does_not_raise(sessions):
    """Each top-level part of a real document replaced by a value of another
    type, with both codes reported."""
    session = sessions.open(template=DEFAULT)
    grown = registry.run_batch(session.doc, second_product(ISSUER_V)).doc
    assert cf.companion_fixes(session.doc, grown, _reports_both(), NO_RENAMES)   # the whole document: a fix
    for path in (("world",), ("world", "vendor_agents"), ("world", "pops"), ("pipeline",),
                 ("pipeline", "pipeline_profiles")):
        for junk in (None, 3, "text", ["x"], {"x": 1}):
            cut = copy.deepcopy(grown)
            holder = cut
            for key in path[:-1]:
                holder = holder[key]
            holder[path[-1]] = junk
            assert isinstance(cf.companion_fixes(session.doc, cut, _reports_both(), NO_RENAMES), list)
            assert isinstance(cf.companion_fixes(cut, grown, _reports_both(), NO_RENAMES), list)
            for before, after in ((session.doc, cut), (cut, grown)):
                if isinstance(after, dict):
                    cf._party_product_fix(before, after, NO_RENAMES)
                    cf._load_debtor_fix(before, after)


def test_a_preview_of_a_draft_that_fails_the_schema_still_answers(sessions):
    session = sessions.open(template=DEFAULT)
    body = session.preview([op("set_scenario", seed=7)] + second_product(ISSUER_V))
    assert "companion_fixes" in body and isinstance(body["companion_fixes"], list)
    assert "withheld_fixes" in body and isinstance(body["withheld_fixes"], list)


def test_a_finder_of_withheld_fixes_that_fails_leaves_the_preview_standing(sessions, monkeypatch):
    session = sessions.open(template=DEFAULT)

    def broken(before, after, validation, renames):
        raise RuntimeError("no answer")

    monkeypatch.setattr(cf, "withheld_fixes", broken)
    body = session.preview(second_product(ISSUER_V))
    assert body["ok"] is True and body["withheld_fixes"] == []
    assert [f["kind"] for f in body["companion_fixes"]] == ["fix"]


# ================== criterion 33: the other load fees of a rail (decision 34)

EXTRA_FEE = "fee_rail_load_notice"
OFFER_ID = f"load_funding_trigger:{RAIL_PROFILE}/{EXTRA_FEE}"
LOAD_FEE = "fee_funding_rail_load"
LOAD_DEMAND = "sd_load_pop_to_rail"


def load_fee(fee_id: str = EXTRA_FEE, profile_id: str = RAIL_PROFILE,
             sequence_id: str = "funding_rail_fee_sequence", triggers: tuple[str, ...] = ("Load",),
             **more: Any) -> dict[str, Any]:
    """A second fee of the rail per load, paid by the issuer of the card
    that is loaded, as the shipped load fee is."""
    args = dict(pipeline_profile_id=profile_id, sequence_id=sequence_id, fee_id=fee_id,
                trigger_ids=list(triggers), beneficiary_role="self_agent",
                beneficiary_product_role="self_product", payer_role="ctx.instrument",
                settlement_value_date_policy="same_day", count_cost={"amount": 0.05, "currency": "USD"})
    args.update(more)
    return op("add_fee", **args)


def unbanked_with_a_second_load_fee(sessions, *more: dict[str, Any]) -> tuple[EditorSession, dict[str, Any]]:
    """The default world with its Pop unbanked, the rail's load demand and
    load fee triggered by `Load` alone, and a second load fee on the rail.
    Returns the session and the bank the Pop was at."""
    session = sessions.open(template=DEFAULT)
    bank = dict(session.doc["world"]["pops"][0]["own_funds"]["custodian_product"])
    unbank = [op("unbind_pop_custodian", pop_id=POP)]
    body = accept(session, unbank, offered(session.preview(unbank), POP_SETTLEMENT))
    session.apply(body["preview_id"])
    body = session.preview([
        load_fee(),
        op("update_settlement_demand", pipeline_profile_id=RAIL_PROFILE,
           settlement_demand_id=LOAD_DEMAND, trigger_ids=["Load"]),
        op("update_fee", pipeline_profile_id=RAIL_PROFILE, fee_id=LOAD_FEE, trigger_ids=["Load"]),
        *more,
    ])
    # No Pop is banked: nothing forwards Load-Funding, and nothing is offered.
    assert body["valid"] is True and body["companion_fixes"] == [], codes(body)
    session.apply(body["preview_id"])
    return session, bank


def bank_the_pop(session: EditorSession, bank: dict[str, Any]) -> list[dict[str, Any]]:
    """`bind_pop_custodian` of the default Pop with the opening row it needs."""
    pop = session.doc["world"]["pops"][0]
    claim = 0.8 * d.money_amount(pop["own_funds"]["opening_amount"]) * pop["pop_count"]
    return [
        op("bind_pop_custodian", pop_id=POP, custodian_product=dict(bank), cash_share=0.2),
        op("set_deposit_opening", vendor_id=BANK_V, product_id=BANK_P, holder_id=POP,
           claim_ref="own_funds", opening_amount=claim),
    ]


def entries(body: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    """The entries of one kind; every entry of the list has the one shape."""
    for entry in body["companion_fixes"]:
        assert set(entry) == {"fix_id", "kind", "code", "text", "operations"}, entry
        assert entry["kind"] in ("fix", "offer"), entry
        assert entry["operations"] and all(set(o) == {"op", "args"} for o in entry["operations"])
    kinds = [entry["kind"] for entry in body["companion_fixes"]]
    assert kinds == sorted(kinds), kinds           # fixes first, then offers
    return [entry for entry in body["companion_fixes"] if entry["kind"] == kind]


def the_offer(body: dict[str, Any], fee_id: str = EXTRA_FEE, triggers: tuple[str, ...] = ("Load",),
              profile_id: str = RAIL_PROFILE) -> dict[str, Any]:
    (offer,) = entries(body, "offer")
    assert offer["fix_id"] == f"load_funding_trigger:{profile_id}/{fee_id}"
    assert offer["code"] is None
    # One operation: the fee's own triggers with Load-Funding added.
    assert offer["operations"] == [op("update_fee", pipeline_profile_id=profile_id, fee_id=fee_id,
                                      trigger_ids=[*triggers, "Load-Funding"])]
    # The text names the rail profile, the fee and its triggers, and the consequence.
    text = offer["text"]
    assert f"fee '{fee_id}'" in text and f"rail profile '{profile_id}'" in text
    assert all(f"'{t}'" in text for t in triggers) and "'Load-Funding'" in text
    assert "does not accrue on a banked load" in text
    assert "stays as written" in text and text.startswith("Optional") and text.endswith(".")
    assert "opens no money" in text and "no payment source" in text
    return offer


def triggers_of(doc: dict[str, Any], contract_id: str, profile_id: str = RAIL_PROFILE) -> list[str]:
    return contract(doc, profile_id, contract_id)["trigger_ids"]


def accruals(events: list[dict], fee_id: str) -> list[dict]:
    return [a for a in of(events, "fee_accrual_event") if a["fee_id"] == fee_id]


async def test_c33_banking_the_first_pop_names_the_other_load_fee_and_offers_the_trigger(sessions):
    session, bank = unbanked_with_a_second_load_fee(sessions)
    batch = bank_the_pop(session, bank)

    body = session.preview(batch)
    assert body["valid"] is False and codes(body) == [POP_SETTLEMENT]
    # The debtor fix is what it was: the debtor, and the trigger on the
    # demand and on the fee the loader requires it on. Not on the other fee.
    (fix,) = entries(body, "fix")
    assert fix["fix_id"] == f"{POP_SETTLEMENT}:load_payer" and fix["code"] == POP_SETTLEMENT
    assert fix["operations"] == [
        op("set_demand_parties", pipeline_profile_id=RAIL_PROFILE,
           settlement_demand_id=LOAD_DEMAND, debtor_role="load_payer"),
        op("update_settlement_demand", pipeline_profile_id=RAIL_PROFILE,
           settlement_demand_id=LOAD_DEMAND, trigger_ids=["Load", "Load-Funding"]),
        op("update_fee", pipeline_profile_id=RAIL_PROFILE, fee_id=LOAD_FEE,
           trigger_ids=["Load", "Load-Funding"]),
    ]
    # The other load fee is named in an offer of its own.
    offer = the_offer(body)
    assert offer["fix_id"] == OFFER_ID
    # Nothing is applied unasked.
    assert triggers_of(body["document"]["parsed"], EXTRA_FEE) == ["Load"]
    assert triggers_of(body["document"]["parsed"], LOAD_FEE) == ["Load"]
    assert body["withheld_fixes"] == []

    # The fix without the offer: valid, the two required contracts take the
    # trigger as before, and the other fee stays as written. It is still offered.
    left = session.preview(batch + fix["operations"])
    assert left["valid"] is True and codes(left) == []
    doc = left["document"]["parsed"]
    assert triggers_of(doc, LOAD_DEMAND) == triggers_of(doc, LOAD_FEE) == ["Load", "Load-Funding"]
    assert triggers_of(doc, EXTRA_FEE) == ["Load"]
    assert entries(left, "fix") == [] and the_offer(left) == offer

    # The fix with the offer: the trigger is added, and nothing is left to offer.
    taken = session.preview(batch + fix["operations"] + offer["operations"])
    assert taken["valid"] is True and taken["companion_fixes"] == []
    doc = taken["document"]["parsed"]
    assert triggers_of(doc, EXTRA_FEE) == ["Load", "Load-Funding"]
    assert triggers_of(doc, LOAD_DEMAND) == triggers_of(doc, LOAD_FEE) == ["Load", "Load-Funding"]
    # Only the triggers differ: no opening amount, no holder, no payment source.
    fee_left, fee_taken = (contract(b["document"]["parsed"], RAIL_PROFILE, EXTRA_FEE) for b in (left, taken))
    assert {k: v for k, v in fee_taken.items() if k != "trigger_ids"} == {
        k: v for k, v in fee_left.items() if k != "trigger_ids"}
    assert [r for r in taken["diff"] if EXTRA_FEE in r["path"]] and not [
        r for r in taken["diff"] if EXTRA_FEE in r["path"] and "trigger_ids" not in r["path"]]

    # In the unchanged simulation every load of the banked Pop reaches the
    # rail as Load-Funding. The fee left alone never accrues; the accepted
    # one accrues once for each accrual of the required load fee.
    ticks = 5
    ran_left = await run_ticks(left["document"]["yaml_text"], ticks)
    ran_taken = await run_ticks(taken["document"]["yaml_text"], ticks)
    for events in (ran_left, ran_taken):
        required = accruals(events, LOAD_FEE)
        assert required and {a["trigger_id"] for a in required} == {"Load-Funding"}
    assert accruals(ran_left, EXTRA_FEE) == []
    accepted = accruals(ran_taken, EXTRA_FEE)
    assert len(accepted) == len(accruals(ran_taken, LOAD_FEE))
    assert {a["trigger_id"] for a in accepted} == {"Load-Funding"}
    assert all(a["pipeline_profile_id"] == RAIL_PROFILE and a["product_id"] == RAIL_P for a in accepted)
    # Paid by the issuer of the loaded card to the rail, as the fee authors it.
    assert {a["debtor_product_id"] for a in accepted} == {ISSUER_P, OTHER_ISSUER_P}
    assert {a["creditor_product_id"] for a in accepted} == {RAIL_P}


def test_c33_kit_bank_pop_makes_the_same_offer_and_leaves_the_fee(sessions):
    session, bank = unbanked_with_a_second_load_fee(sessions)
    batch = [op("kit_bank_pop", pop_id=POP, custodian_product=dict(bank), cash_share=0.2)]

    body = session.preview(batch)
    assert body["valid"] is True and codes(body) == []
    # The kit switched the debtor and added the two required triggers itself.
    doc = body["document"]["parsed"]
    assert contract(doc, RAIL_PROFILE, LOAD_DEMAND)["debtor_role"] == "load_payer"
    assert triggers_of(doc, LOAD_DEMAND) == triggers_of(doc, LOAD_FEE) == ["Load", "Load-Funding"]
    # The other load fee is as written, and is offered.
    assert triggers_of(doc, EXTRA_FEE) == ["Load"]
    assert entries(body, "fix") == []
    offer = the_offer(body)

    taken = session.preview(batch + offer["operations"])
    assert taken["valid"] is True and taken["companion_fixes"] == []
    assert triggers_of(taken["document"]["parsed"], EXTRA_FEE) == ["Load", "Load-Funding"]
    # Confirming the kit alone leaves the fee for unbanked loads.
    session.apply(body["preview_id"])
    assert triggers_of(session.doc, EXTRA_FEE) == ["Load"]


def test_c33_the_offer_is_made_once_and_again_when_the_rail_changes(sessions):
    """An author who left the fee for unbanked loads is not asked again by
    an edit elsewhere. A batch that changes the rail profile asks again."""
    session, bank = unbanked_with_a_second_load_fee(sessions)
    batch = bank_the_pop(session, bank)
    fix = entries(session.preview(batch), "fix")[0]
    left = session.preview(batch + fix["operations"])
    session.apply(left["preview_id"])
    assert triggers_of(session.doc, EXTRA_FEE) == ["Load"]

    elsewhere = (
        [op("update_vendor", vendor_id=ISSUER_V, vendor_label="Alpha Cards")],
        [op("set_simulation", debug_history_default_ticks=5)],
        [op("set_fee_price", pipeline_profile_id=CARD_PROFILE, fee_id="fee_issuer_cardholder_2pct",
            amount_percentage=0.01)],
        # A renamed profile is the same profile.
        [op("rename_profile", pipeline_profile_id=RAIL_PROFILE, new_pipeline_profile_id="rail_renamed")],
    )
    for edit in elsewhere:
        body = session.preview(edit)
        assert body["valid"] is True and body["companion_fixes"] == [], edit

    on_the_rail = (
        [op("set_fee_price", pipeline_profile_id=RAIL_PROFILE, fee_id=EXTRA_FEE,
            count_cost={"amount": 0.07, "currency": "USD"})],
        [op("set_fee_price", pipeline_profile_id=RAIL_PROFILE, fee_id=LOAD_FEE, amount_percentage=0.002)],
    )
    for edit in on_the_rail:
        body = session.preview(edit)
        assert body["valid"] is True and entries(body, "fix") == []
        the_offer(body)
    # Renamed and changed in one batch: offered under the id the batch leaves.
    body = session.preview([
        op("rename_profile", pipeline_profile_id=RAIL_PROFILE, new_pipeline_profile_id="rail_renamed"),
        op("set_fee_price", pipeline_profile_id="rail_renamed", fee_id=LOAD_FEE, amount_percentage=0.002)])
    assert body["valid"] is True
    the_offer(body, profile_id="rail_renamed")

    # A new load fee on the rail of a banked world is offered with the first.
    body = session.preview([load_fee("fee_rail_load_second", triggers=("Load", "Withdraw-Payout"))])
    assert body["valid"] is True
    assert [o["fix_id"] for o in entries(body, "offer")] == [
        OFFER_ID, f"load_funding_trigger:{RAIL_PROFILE}/fee_rail_load_second"]
    second = entries(body, "offer")[1]
    assert second["operations"][0]["args"]["trigger_ids"] == ["Load", "Withdraw-Payout", "Load-Funding"]
    assert "'Load', 'Withdraw-Payout'" in second["text"]
    # What the text says of a fee left alone is about loads only: this one
    # also accrues on every `Withdraw-Payout`, banked or not.
    for offer in entries(body, "offer"):
        assert ("Left as it is, the fee stays as written: it keeps its triggers and does not "
                "accrue on a banked load.") in offer["text"]
        assert "only" not in offer["text"]


def test_c33_only_a_fee_of_a_rail_that_misses_the_trigger_is_offered(sessions):
    """Not the fee the loader requires the trigger on, not a fee that has
    the trigger or does not trigger on Load, and not a fee of a profile that
    is no rail, though it triggers on Load."""
    session, bank = unbanked_with_a_second_load_fee(
        sessions,
        load_fee("fee_rail_both", triggers=("Load", "Load-Funding")),
        load_fee("fee_rail_payout", triggers=("Withdraw-Payout",)),
        op("add_fee_sequence", pipeline_profile_id="custodian_deposit_pipeline", sequence_id="bank_fees"),
        load_fee("fee_bank_load", profile_id="custodian_deposit_pipeline", sequence_id="bank_fees",
                 payer_role="ctx.pop", beneficiary_product_role=None, beneficiary_role="self_agent"),
    )
    body = session.preview([op("kit_bank_pop", pop_id=POP, custodian_product=dict(bank), cash_share=0.2)])
    assert body["valid"] is True, codes(body)
    assert [entry["fix_id"] for entry in body["companion_fixes"]] == [OFFER_ID]

    # The finder alone: with the required fee still on Load only, it is the
    # debtor fix that adds the trigger there, never an offer.
    after = registry.run_batch(session.doc, bank_the_pop(session, bank)).doc
    report = validate_yaml_string(d.dump_yaml(after)).to_dict()
    found = cf.companion_fixes(session.doc, after, report, NO_RENAMES)
    assert [(e["kind"], e["fix_id"]) for e in found] == [
        ("fix", f"{POP_SETTLEMENT}:load_payer"), ("offer", OFFER_ID)]
    assert LOAD_FEE not in {o["args"].get("fee_id") for e in found if e["kind"] == "offer"
                            for o in e["operations"]}


def test_c33_no_offer_while_no_pop_is_banked_nor_for_an_edit_of_an_unbanked_world(sessions):
    session, _ = unbanked_with_a_second_load_fee(sessions)
    for edit in ([op("set_fee_price", pipeline_profile_id=RAIL_PROFILE, fee_id=EXTRA_FEE,
                     count_cost={"amount": 0.07, "currency": "USD"})],
                 [load_fee("fee_rail_load_third")]):
        body = session.preview(edit)
        assert body["valid"] is True and body["companion_fixes"] == []
    # The finder: the same document before and after, banked or not, offers nothing.
    valid = {"valid": True, "errors": []}
    assert cf.companion_fixes(session.doc, session.doc, valid, NO_RENAMES) == []
    assert cf.companion_fixes(None, session.doc, valid, NO_RENAMES) == []


def test_c33_the_debtor_fix_back_to_the_pop_carries_no_offer(sessions):
    """Unbanking the last Pop: the debtor fix to `ctx.pop`, and no offer,
    because no load is banked any more."""
    session, bank = unbanked_with_a_second_load_fee(sessions)
    kit = session.preview([op("kit_bank_pop", pop_id=POP, custodian_product=dict(bank), cash_share=0.2)])
    session.apply(kit["preview_id"])
    body = session.preview([op("unbind_pop_custodian", pop_id=POP)])
    assert codes(body) == [POP_SETTLEMENT]
    assert [(e["kind"], e["fix_id"]) for e in body["companion_fixes"]] == [("fix", f"{POP_SETTLEMENT}:ctx.pop")]


# ======================================= criterion 38: a withheld fix says why

WITHHELD_REASON = "would_add_product_to_settlement_chain"


def withheld(body: dict[str, Any]) -> dict[str, Any]:
    """The one withheld fix of a preview, in the shape every reader gets."""
    (entry,) = body["withheld_fixes"]
    assert set(entry) == {"code", "reason", "text"}
    assert entry["code"] == PARTY_MISSING and entry["reason"] == WITHHELD_REASON
    text = entry["text"]
    assert text.startswith("No fix is offered for ") and text.endswith(".")
    assert "settlement chain of the instrument" in text
    assert "would name a product that instrument does not name yet" in text
    assert 1 <= text.count(". ") <= 2          # one or two sentences
    return entry


def test_c38_a_withheld_fix_is_said_beside_a_fix_that_repairs_other_sides(sessions):
    session = started(sessions, *first_issuer_pays_for_both_cards())
    batch = second_product(ISSUER_V)
    body = session.preview(batch)
    fix = offered(body, PARTY_MISSING)
    assert fix["operations"] == issuer_sides()
    entry = withheld(body)
    side = f"fee '{SCHEME_FEE}' payer_role of profile '{SCHEME_PROFILE}'"
    assert entry["text"].startswith(f"No fix is offered for {side}: ")
    assert f"{PARTY_MISSING} stands for that side" in entry["text"]
    # The sides the fix repairs are not named as withheld.
    assert CARD_PROFILE not in entry["text"]


def test_c38_a_withheld_fix_is_said_when_no_fix_is_offered_at_all(sessions):
    """With the other sides repaired, the batch leaves the error for the side
    kept off alone. No fix is offered, and the preview says so and why:
    before this rule it only reported the loader's error."""
    session = started(sessions, *first_issuer_pays_for_both_cards())
    batch = second_product(ISSUER_V)
    fix = offered(session.preview(batch), PARTY_MISSING)
    body = session.preview(batch + fix["operations"])
    assert body["ok"] is True and codes(body) == [PARTY_MISSING]
    assert body["companion_fixes"] == []
    entry = withheld(body)
    assert f"fee '{SCHEME_FEE}' payer_role of profile '{SCHEME_PROFILE}'" in entry["text"]


def test_c38_two_sides_kept_off_are_named_in_one_entry(sessions):
    session = started(sessions, *first_issuer_pays_for_both_cards(
        op("set_fee_parties", pipeline_profile_id=CARD_PROFILE, fee_id="fee_issuer_cardholder_2pct",
           payer_role="scheme_payer")))
    entry = withheld(session.preview(second_product(ISSUER_V)))
    assert f"fee '{SCHEME_FEE}' payer_role of profile '{SCHEME_PROFILE}'" in entry["text"]
    assert f"fee 'fee_issuer_cardholder_2pct' payer_role of profile '{CARD_PROFILE}'" in entry["text"]
    assert f"{PARTY_MISSING} stands for those sides" in entry["text"]


def test_c38_nothing_is_withheld_where_the_chain_rule_keeps_no_side_off(sessions):
    """A fix that repairs every side, a side whose product cannot be told
    (another reason, named in the fix), a debtor fix: none is a withheld fix."""
    session = sessions.open(template=DEFAULT)
    body = session.preview(second_product(ISSUER_V))
    offered(body, PARTY_MISSING)
    assert body["withheld_fixes"] == []
    unbank = session.preview([op("unbind_pop_custodian", pop_id=POP)])
    offered(unbank, POP_SETTLEMENT)
    assert unbank["withheld_fixes"] == []
    # The code is the one the validation reports: a valid document withholds nothing.
    kept = started(sessions, *first_issuer_pays_for_both_cards())
    after = registry.run_batch(kept.doc, second_product(ISSUER_V)).doc
    assert cf.withheld_fixes(kept.doc, after, {"valid": True, "errors": []}, NO_RENAMES) == []
    assert len(cf.withheld_fixes(kept.doc, after, {"valid": False, "errors": [{"code": PARTY_MISSING}]},
                                 NO_RENAMES)) == 1


def test_c38_the_rest_preview_route_carries_the_withheld_fix():
    client = TestClient(app)
    session_id = client.post("/session/open", json={"template": DEFAULT}).json()["session_id"]
    setup = client.post(f"/session/{session_id}/preview",
                        json={"operations": first_issuer_pays_for_both_cards()}).json()
    assert setup["valid"] is True and setup["withheld_fixes"] == []
    assert client.post(f"/session/{session_id}/apply", json={"preview_id": setup["preview_id"]}).status_code == 200
    response = client.post(f"/session/{session_id}/preview", json={"operations": second_product(ISSUER_V)})
    assert response.status_code == 200
    body = response.json()
    withheld(body)
    assert [entry["kind"] for entry in body["companion_fixes"]] == ["fix"]
    # The pending preview another caller reads is the same body.
    again = client.get(f"/session/{session_id}/preview/{body['preview_id']}").json()
    assert again["withheld_fixes"] == body["withheld_fixes"]
    client.post(f"/session/{session_id}/close", json={"on_dirty": "discard"})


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
