"""Capture the payloads of the route-mismatch, companion-fix, optional-change
and withheld-fix tests of the preview dialog into
`previewFindingsPayloads.json` (read by `previewFindingsHarness.ts`).

    python world-builder-frontend/src/__tests__/fixtures/capture_preview_findings.py \\
        world-builder-frontend/src/__tests__/fixtures/previewFindingsPayloads.json .

Arguments: the fixture to write, the repository root. The script starts its
own World Builder process (`python -m engine.world_builder.mcp --with-ui`, on
a free port, with a drafts directory of its own that it removes), because it
needs the three ways a preview is made: by the page (`POST
/session/{id}/preview`), by an MCP host (`preview_operations` over stdio) and
by the assistant (`POST /session/{id}/assistant/message`). The assistant's
model is a scripted loopback endpoint in this file: it calls
`preview_operations` with a batch and then answers in words. Everything the
fixture holds was answered by the editor.

Two worlds:

`default_*`: configs/prototype_v3_runtime_example.yaml, unchanged. Previews
only (spec 97 criteria 24 and 29): a second product on a shipped issuer
(the party fix), the same batch with the fix, a prepaid issuer whose
purchase and refund ids no route delivers (two mismatches), both in one
batch, and an edit that gives neither.

`default_offer_*`: the same world with its first Pop taken out of the bank
and a second fee per load on the rail, under an id of its own and triggered
by `Load` alone (spec 97 criterion 33). Banking the Pop again is previewed
three ways: as written (the debtor fix and an entry of kind `offer`), with
the fix (valid, the offer alone), and with the fix and the offer (nothing
left to offer).

`default_withheld_*`: the same world with a fee side read through a role that
both issuers bind to the first issuer's vendor (criterion 38). A second
product on that issuer is previewed as written (a fix for the other sides and
one entry of `withheld_fixes`) and with that fix (no fix, the withheld entry
alone).

`small_*`: a world built from the kits on `blank_v3`, with one banked Pop, in
which whole flows are captured: an MCP host opens it and proposes to unbank
the Pop (the debtor fix), the page previews the batch with the fix, confirms
and undoes; the assistant proposes the same, and proposes it together with a
channel whose purchase id the card does not post on (a fix and a mismatch).

Every preview body is kept as answered but for `document` and `analysis`,
which neither the preview dialog nor the page reads from a preview; the
session states are whole. The script checks what the tests rely on, so a
capture that would not show the findings fails here.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

OUT = Path(sys.argv[1])
REPO = Path(sys.argv[2]).resolve()

PARTY_CODE = "E_INVOICE_PARTY_PRODUCT_MISSING"
DEBTOR_CODE = "E_POP_SETTLEMENT_INVALID"
PREPAID = "RetailPayment-Card-Prepaid"


def op(name, **args):
    return {"op": name, "args": args}


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ------------------------------------------------------------ the process

PORT = free_port()
BASE = f"http://127.0.0.1:{PORT}"
DRAFTS = tempfile.mkdtemp(prefix="wb-capture-drafts-")
ENV = dict(os.environ, PAYMENTS_MOGUL_WB_DRAFTS_DIR=DRAFTS,
           NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
PROC = subprocess.Popen(
    [sys.executable, "-m", "engine.world_builder.mcp", "--with-ui", "--port", str(PORT)],
    cwd=REPO, env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
_rpc_id = 0


def rpc(method, params=None, notify=False):
    """One JSON-RPC message per line on the process's stdin and stdout."""
    global _rpc_id
    message = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message["params"] = params
    if not notify:
        _rpc_id += 1
        message["id"] = _rpc_id
    PROC.stdin.write((json.dumps(message) + "\n").encode())
    PROC.stdin.flush()
    if notify:
        return None
    answer = json.loads(PROC.stdout.readline())
    assert answer.get("id") == _rpc_id and "result" in answer, json.dumps(answer)[:800]
    return answer["result"]


def tool(name, **arguments):
    result = rpc("tools/call", {"name": name, "arguments": arguments})
    assert not result.get("isError"), json.dumps(result)[:800]
    return result["structuredContent"]


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with _opener.open(req) as res:
            return {"status": res.status, "body": json.loads(res.read())}
    except urllib.error.HTTPError as exc:
        return {"status": exc.code, "body": json.loads(exc.read())}


def ok(answer, status=200):
    assert answer["status"] == status, json.dumps(answer)[:1200]
    return answer


def preview(sid, ops):
    return ok(call("POST", f"/session/{sid}/preview", {"operations": ops}))


def codes(body):
    return [e["code"] for e in body["validation"]["errors"]]


def trimmed(body):
    """A preview body without the two parts no test reads from a preview."""
    assert {"route_mismatches", "companion_fixes", "withheld_fixes", "document", "analysis"} <= set(body)
    assert all(set(n) >= {"kind", "message", "operation", "from_kit"} for n in body["notes"])
    return {k: v for k, v in body.items() if k not in ("document", "analysis")}


def kept(answer):
    return {"status": answer["status"], "body": trimmed(answer["body"])}


def entries(body, kind):
    """The entries of `companion_fixes[]` of one kind: fixes first, then offers."""
    found = body["companion_fixes"]
    for entry in found:
        assert set(entry) == {"fix_id", "kind", "code", "text", "operations"}, entry
        assert entry["operations"] and all(set(o) == {"op", "args"} for o in entry["operations"])
        assert (entry["kind"], entry["code"] is None) in (("fix", False), ("offer", True)), entry
    kinds = [entry["kind"] for entry in found]
    assert kinds == sorted(kinds), kinds
    return [entry for entry in found if entry["kind"] == kind]


def one_fix(body, code):
    """The one fix of a preview that offers nothing else."""
    fixes = entries(body, "fix")
    assert len(fixes) == 1 and fixes[0]["code"] == code, fixes
    assert entries(body, "offer") == [], body["companion_fixes"]
    return fixes[0]


def profile_of(parsed, profile_id):
    return next(p for p in parsed["pipeline"]["pipeline_profiles"]
                if p["pipeline_profile_id"] == profile_id)


def fees_of(profile):
    return [(seq, fee) for seq in profile.get("fee_sequences") or [] for fee in seq.get("fees") or []]


def demands_of(profile):
    return [demand for seq in profile.get("settlement_demand_sequences") or []
            for demand in seq.get("settlement_demands") or []]


# ------------------------------------------- the assistant's scripted model

SCRIPT = []          # the answers of the model, in order


class _Model(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        message = SCRIPT.pop(0)
        payload = json.dumps({
            "id": "chatcmpl-capture", "object": "chat.completion", "model": "scripted-model",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        return


def proposes(operations, words):
    """The model previews one batch, then answers in words."""
    SCRIPT.extend([
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call_0", "type": "function",
            "function": {"name": "preview_operations",
                         "arguments": json.dumps({"operations": operations})}}]},
        {"role": "assistant", "content": words},
    ])


MODEL = ThreadingHTTPServer(("127.0.0.1", 0), _Model)
threading.Thread(target=MODEL.serve_forever, daemon=True).start()

out = {
    "_note": (
        "Captured from the World Builder process (python -m engine.world_builder.mcp "
        "--with-ui) on 2027-01-02 by capture_preview_findings.py, for the route-mismatch, "
        "companion-fix, optional-change and withheld-fix tests of the preview dialog. Each entry is {status, body} as the "
        "service answered (an assistant message also keeps the `request` it answered), with "
        "these cuts: every preview body (also the one inside an assistant answer) is without "
        "`document` and `analysis`; `small_catalog` keeps the operations the tests open. `default_*` is configs/prototype_v3_runtime_example.yaml "
        "unchanged; `default_offer_*` and `default_withheld_*` are that world after the setup "
        "batches of the script (a second load fee on the rail with the Pop unbanked; a fee side "
        "read through a role both issuers bind to one vendor); `small_*` is a world built from the kits on blank_v3 (see the script). "
        "Regenerate with the script rather than edit by hand."
    ),
}

try:
    for _ in range(100):
        try:
            if call("GET", "/templates")["status"] == 200:
                break
        except (urllib.error.URLError, ConnectionError):
            time.sleep(0.1)
    else:
        raise SystemExit("the World Builder process did not start")
    rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "capture-preview-findings", "version": "0"}})
    rpc("notifications/initialized", notify=True)
    out["templates"] = ok(call("GET", "/templates"))

    # ============================================== the default world
    world_text = (REPO / "configs" / "prototype_v3_runtime_example.yaml").read_text()
    state = ok(call("POST", "/session/open", {"yaml_text": world_text, "label": "default-world.yaml"}))
    sid = state["body"]["session_id"]
    assert state["body"]["valid"] is True
    issuer = next(v for v in state["body"]["document"]["parsed"]["world"]["vendor_agents"]
                  if any(p["product_class"] == PREPAID for p in v["products"]))
    assert len(issuer["products"]) == 1

    # A second product on a shipped issuer: a sink on a profile of its own.
    SECOND = [
        op("create_profile", pipeline_profile_id="second_product_pipeline"),
        op("create_product", vendor_id=issuer["vendor_id"], product_id="prod_second",
           product_label="Second product", product_class="SinkProduct",
           pipeline_profile_id="second_product_pipeline"),
    ]
    pv = preview(sid, SECOND)
    assert pv["body"]["valid"] is False and codes(pv["body"]) == [PARTY_CODE]
    assert pv["body"]["route_mismatches"] == []
    party_fix = one_fix(pv["body"], PARTY_CODE)
    out["default_second_product"] = kept(pv)

    fixed = preview(sid, SECOND + party_fix["operations"])
    assert fixed["body"]["valid"] is True and fixed["body"]["companion_fixes"] == []
    assert fixed["body"]["operations"] == SECOND + party_fix["operations"]
    out["default_second_product_fixed"] = kept(fixed)

    # A prepaid issuer whose purchase and refund ids the author gives, and
    # which no shipped route delivers.
    parsed = state["body"]["document"]["parsed"]
    products = {p["product_id"]: p for v in parsed["world"]["vendor_agents"] for p in v["products"]}
    card = issuer["products"][0]
    roles = card["pipeline_role_bindings"]["entity_roles"]
    rail = roles["funding_rail_product"]
    correspondent = roles["correspondent_product"]
    assert products[correspondent["product_id"]]["product_class"] == "CustodianProduct"
    ISSUER = op(
        "kit_prepaid_issuer", vendor_id="v_lark", product_id="p_lark_card",
        pipeline_profile_id="lark_card_profile",
        funding_rail_product={"product_id": rail["product_id"]},
        correspondent_product={"product_id": correspondent["product_id"]},
        customer_funds_cash_opening_amount=0, settlement_claim_opening_amount=50000,
        fee_claim_opening_amount=1000, top_up_backing_cash=True,
        # Ids the shipped path uses between the acquirer and the scheme: the
        # loader knows them (ADR-0008 decision 102), no route delivers them to
        # an instrument.
        spend_intent_id="Purchase-Clearing-Scheme", refund_intent_id="Refund-Clearing-Scheme")
    pv = preview(sid, [ISSUER])
    found = pv["body"]["route_mismatches"]
    assert pv["body"]["valid"] is True and pv["body"]["companion_fixes"] == []
    assert sorted(m["direction"] for m in found) == ["purchase", "refund"], found
    assert all(m["instrument"]["product_id"] == "p_lark_card" for m in found)
    assert {tuple(m["posted_ids"]) for m in found} == {("Purchase-Clearing-Scheme",), ("Refund-Clearing-Scheme",)}
    out["default_issuer_author_ids"] = kept(pv)

    both = preview(sid, SECOND + [ISSUER])
    assert len(both["body"]["route_mismatches"]) == 2
    one_fix(both["body"], PARTY_CODE)
    out["default_both"] = kept(both)

    pop_id = parsed["world"]["pops"][0]["pop_id"]
    plain = preview(sid, [op("update_pop", pop_id=pop_id, pop_label="Renamed segment")])
    assert plain["body"]["route_mismatches"] == [] and plain["body"]["companion_fixes"] == []
    out["default_unrelated"] = kept(plain)
    # No fix was applied by any of these previews: the draft is as it was opened.
    assert ok(call("GET", f"/session/{sid}"))["body"]["revision"] == state["body"]["revision"]
    ok(call("POST", f"/session/{sid}/close", {"on_dirty": "discard"}))

    # ============== the default world with a second load fee (criterion 33)
    # The first Pop is taken out of its bank with the debtor fix, the rail's
    # load demand and load fee go back to `Load` alone, and the rail gets a
    # second fee per load under an id of its own. Then the Pop is banked again.
    LOAD_DEMAND, LOAD_FEE, EXTRA_FEE = "sd_load_pop_to_rail", "fee_funding_rail_load", "fee_rail_load_notice"
    state = ok(call("POST", "/session/open", {"yaml_text": world_text, "label": "default-world-offer.yaml"}))
    sid = state["body"]["session_id"]
    parsed = state["body"]["document"]["parsed"]
    pop = parsed["world"]["pops"][0]
    pop_id, bank, cash_share = pop["pop_id"], pop["own_funds"]["custodian_product"], pop["own_funds"]["cash_share"]
    opening_row = next(
        row for v in parsed["world"]["vendor_agents"] for p in v["products"]
        if p["product_id"] == bank["product_id"]
        for row in p["deposit_opening_balances"] if row["holder_id"] == pop_id)
    rail_profile = next(p for p in parsed["pipeline"]["pipeline_profiles"]
                        if any(d["settlement_demand_id"] == LOAD_DEMAND for d in demands_of(p)))
    rail_profile_id = rail_profile["pipeline_profile_id"]
    load_sequence, load_fee = next((seq, fee) for seq, fee in fees_of(rail_profile) if fee["fee_id"] == LOAD_FEE)
    assert all(fee["fee_id"] != EXTRA_FEE for _, fee in fees_of(rail_profile))

    unbank = [op("unbind_pop_custodian", pop_id=pop_id)]
    unbanked = preview(sid, unbank + one_fix(preview(sid, unbank)["body"], DEBTOR_CODE)["operations"])
    assert unbanked["body"]["valid"] is True and unbanked["body"]["companion_fixes"] == []
    ok(call("POST", f"/session/{sid}/apply", {"preview_id": unbanked["body"]["preview_id"]}))
    second_fee = preview(sid, [
        op("add_fee", pipeline_profile_id=rail_profile_id, sequence_id=load_sequence["sequence_id"],
           fee_id=EXTRA_FEE, trigger_ids=["Load"], beneficiary_role=load_fee["beneficiary_role"],
           beneficiary_product_role=load_fee["beneficiary_product_role"], payer_role=load_fee["payer_role"],
           settlement_value_date_policy="same_day", count_cost={"amount": 0.05, "currency": "USD"}),
        op("update_settlement_demand", pipeline_profile_id=rail_profile_id,
           settlement_demand_id=LOAD_DEMAND, trigger_ids=["Load"]),
        op("update_fee", pipeline_profile_id=rail_profile_id, fee_id=LOAD_FEE, trigger_ids=["Load"]),
    ])
    # No Pop is banked: nothing forwards Load-Funding, and nothing is offered.
    assert second_fee["body"]["valid"] is True and second_fee["body"]["companion_fixes"] == []
    ok(call("POST", f"/session/{sid}/apply", {"preview_id": second_fee["body"]["preview_id"]}))

    def triggers(body, fee_id):
        profile = profile_of(body["document"]["parsed"], rail_profile_id)
        return next(fee["trigger_ids"] for _, fee in fees_of(profile) if fee["fee_id"] == fee_id)

    BANK_AGAIN = [
        op("bind_pop_custodian", pop_id=pop_id, custodian_product=bank, cash_share=cash_share),
        op("set_deposit_opening", vendor_id=bank["vendor_id"], product_id=bank["product_id"],
           holder_id=pop_id, claim_ref=opening_row["claim_ref"],
           opening_amount=opening_row["opening_amount"]),
    ]
    pv = preview(sid, BANK_AGAIN)
    assert pv["body"]["valid"] is False and codes(pv["body"]) == [DEBTOR_CODE]
    (debtor_again,) = entries(pv["body"], "fix")
    (offer,) = entries(pv["body"], "offer")
    assert debtor_again["code"] == DEBTOR_CODE
    assert offer["fix_id"] == f"load_funding_trigger:{rail_profile_id}/{EXTRA_FEE}"
    assert offer["operations"] == [op("update_fee", pipeline_profile_id=rail_profile_id,
                                      fee_id=EXTRA_FEE, trigger_ids=["Load", "Load-Funding"])]
    assert pv["body"]["withheld_fixes"] == [] and pv["body"]["route_mismatches"] == []
    out["default_offer_bank"] = kept(pv)

    # With the fix: valid, and the offer is still only offered. The fix added
    # the trigger to the demand and to the fee the loader requires it on; the
    # other fee is as it was written.
    fixed = preview(sid, BANK_AGAIN + debtor_again["operations"])
    assert fixed["body"]["valid"] is True and fixed["body"]["companion_fixes"] == [offer]
    assert fixed["body"]["operations"] == BANK_AGAIN + debtor_again["operations"]
    assert triggers(fixed["body"], LOAD_FEE) == ["Load", "Load-Funding"]
    assert triggers(fixed["body"], EXTRA_FEE) == ["Load"]
    out["default_offer_bank_fixed"] = kept(fixed)

    # With the fix and the offer: the fee has the trigger and nothing is offered.
    taken = preview(sid, BANK_AGAIN + debtor_again["operations"] + offer["operations"])
    assert taken["body"]["valid"] is True and taken["body"]["companion_fixes"] == []
    assert triggers(taken["body"], EXTRA_FEE) == ["Load", "Load-Funding"]
    out["default_offer_bank_fixed_offered"] = kept(taken)
    # None of the three previews changed the draft.
    assert ok(call("GET", f"/session/{sid}"))["body"]["revision"] == 2
    ok(call("POST", f"/session/{sid}/close", {"on_dirty": "discard"}))

    # ==================== the default world with a withheld fix (criterion 38)
    # Both issuers bind a role to the first issuer's vendor alone, and a fee
    # of another party is paid through the instrument's role of that name: the
    # first issuer pays that fee for either card. A second product on it makes
    # the vendor ambiguous, and a role that would name its product on the
    # other issuer's card would add that product to that card's chain.
    WITHHELD_REASON = "would_add_product_to_settlement_chain"
    state = ok(call("POST", "/session/open", {"yaml_text": world_text, "label": "default-world-withheld.yaml"}))
    sid = state["body"]["session_id"]
    parsed = state["body"]["document"]["parsed"]
    issuers = [(v["vendor_id"], p) for v in parsed["world"]["vendor_agents"]
               for p in v["products"] if p["product_class"] == PREPAID]
    assert len(issuers) == 2 and issuers[0][0] != issuers[1][0]
    payer_vendor = issuers[0][0]
    own = {rail_profile_id, *(p["pipeline_profile_id"] for _, p in issuers)}
    other_profile, (_, other_fee) = next(
        (p["pipeline_profile_id"], entry) for p in parsed["pipeline"]["pipeline_profiles"]
        if p["pipeline_profile_id"] not in own
        for entry in fees_of(p) if entry[1].get("payer_role") == "ctx.instrument")
    shared = preview(sid, [
        *(op("set_role_binding", vendor_id=vendor_id, product_id=product["product_id"],
             role="scheme_payer", selector={"agent_id": payer_vendor}) for vendor_id, product in issuers),
        op("set_fee_parties", pipeline_profile_id=other_profile, fee_id=other_fee["fee_id"],
           payer_role="ctx.instrument.scheme_payer"),
    ])
    assert shared["body"]["valid"] is True and shared["body"]["companion_fixes"] == []
    assert shared["body"]["withheld_fixes"] == []
    ok(call("POST", f"/session/{sid}/apply", {"preview_id": shared["body"]["preview_id"]}))

    def one_withheld(body):
        (entry,) = body["withheld_fixes"]
        assert set(entry) == {"code", "reason", "text"}
        assert entry["code"] == PARTY_CODE and entry["reason"] == WITHHELD_REASON
        assert f"fee '{other_fee['fee_id']}' payer_role of profile '{other_profile}'" in entry["text"]
        return entry

    SECOND_AGAIN = [
        op("create_profile", pipeline_profile_id="second_product_pipeline"),
        op("create_product", vendor_id=payer_vendor, product_id="prod_second",
           product_label="Second product", product_class="SinkProduct",
           pipeline_profile_id="second_product_pipeline"),
    ]
    pv = preview(sid, SECOND_AGAIN)
    assert pv["body"]["valid"] is False and codes(pv["body"]) == [PARTY_CODE]
    partial_fix = one_fix(pv["body"], PARTY_CODE)
    one_withheld(pv["body"])
    out["default_withheld_second_product"] = kept(pv)

    # With the fix for the other sides: the error stands for the side kept
    # off, no fix is offered, and the preview says so.
    left = preview(sid, SECOND_AGAIN + partial_fix["operations"])
    assert left["body"]["valid"] is False and codes(left["body"]) == [PARTY_CODE]
    assert left["body"]["companion_fixes"] == []
    assert one_withheld(left["body"]) == one_withheld(pv["body"])
    out["default_withheld_second_product_fixed"] = kept(left)
    ok(call("POST", f"/session/{sid}/close", {"on_dirty": "discard"}))

    # ================================================ the small world
    NEED = {"geography": "domestic", "category": "books", "presence": "in_person"}
    BANK = {"vendor_id": "v_harbor_bank", "product_id": "p_harbor_deposits"}
    WORLD = [
        op("kit_custodian_bank", **BANK, pipeline_profile_id="harbor_bank_profile",
           cash_opening_amount=0),
        op("kit_funding_rail", vendor_id="v_wire", product_id="p_wire",
           pipeline_profile_id="wire_profile", settlement_opening_amount=0),
        op("kit_prepaid_issuer", vendor_id="v_lark", product_id="p_lark_card",
           pipeline_profile_id="lark_card_profile", funding_rail_product={"product_id": "p_wire"},
           correspondent_product={"product_id": BANK["product_id"]},
           customer_funds_cash_opening_amount=0, settlement_claim_opening_amount=5000,
           fee_claim_opening_amount=1000, top_up_backing_cash=True),
        op("kit_channel", vendor_id="v_shops", product_id="p_shops",
           pipeline_profile_id="shops_profile", accepted_instrument_classes=[PREPAID],
           message_pattern="single_message", served_needs=[NEED],
           coding_table={"default": {"mcc": "5942", "threeds_rate": 0.0}},
           destination_role="ctx.instrument"),
        op("create_pop", pop_id="pop_readers", pop_label="Readers", pop_count=1000,
           daily_onboard=0.1, daily_active=0.5, daily_transact_amount=20,
           refund_to_purchase_ratio=0.02, own_funds={"opening_amount": 100, "daily_income": 10},
           spending_needs=[{**NEED, "share": 1.0, "avg_ticket": 10}]),
        op("kit_bank_pop", pop_id="pop_readers", custodian_product={"product_id": BANK["product_id"]},
           cash_share=0.25, top_up_backing_cash=True),
        op("kit_attach_instrument", pop_id="pop_readers", product_id="p_lark_card",
           load_target_amount=50, opening_balance=0, loads_per_month=4),
        op("kit_attach_channel", pop_id="pop_readers", product_id="p_shops", spend_share=1.0),
    ]
    built = ok(call("POST", "/session/open", {"template": "blank_v3", "label": "build"}))
    build_sid = built["body"]["session_id"]
    pv = preview(build_sid, WORLD)
    assert pv["body"]["valid"] is True, pv["body"]["validation"]["errors"]
    assert pv["body"]["route_mismatches"] == [] and pv["body"]["companion_fixes"] == []
    ok(call("POST", f"/session/{build_sid}/apply", {"preview_id": pv["body"]["preview_id"]}))
    small_text = ok(call("POST", f"/session/{build_sid}/export"))["body"]["normalized_yaml"]
    ok(call("POST", f"/session/{build_sid}/close", {"on_dirty": "discard"}))

    # The batches. UNBANK leaves the rail's load demand owed by a bank no Pop
    # has (the debtor fix). KIOSK sends a purchase under an id the card does
    # not post on (a mismatch).
    UNBANK = [op("unbind_pop_custodian", pop_id="pop_readers")]
    KIOSK = [op(
        "kit_channel", vendor_id="v_kiosk", product_id="p_kiosk", pipeline_profile_id="kiosk_profile",
        accepted_instrument_classes=[PREPAID], message_pattern="single_message",
        served_needs=[{"geography": "overseas", "category": "travel", "presence": "in_person"}],
        coding_table={"default": {"mcc": "4722", "threeds_rate": 0.0}},
        destination_role="ctx.instrument", outgoing_intent_ids={"Spend": "Kiosk-Purchase"})]

    # An MCP host opens the world; with no draft open in the page, it is the
    # draft the page shows. The host proposes two batches.
    opened = tool("open_session", yaml_text=small_text, label="small-world.yaml")
    sid = opened["session_id"]
    by_host = tool("preview_operations", session_id=sid, operations=UNBANK)
    debtor_fix = one_fix(by_host, DEBTOR_CODE)
    assert by_host["valid"] is False and by_host["route_mismatches"] == []
    by_host_kiosk = tool("preview_operations", session_id=sid, operations=KIOSK)
    assert by_host_kiosk["valid"] is True and by_host_kiosk["companion_fixes"] == []
    assert len(by_host_kiosk["route_mismatches"]) == 1

    # The page reads the host's previews by id.
    pending = ok(call("GET", f"/session/{sid}/preview/{by_host['preview_id']}"))
    assert pending["body"]["origin"] == "mcp" and pending["body"]["operations"] == UNBANK
    assert pending["body"]["companion_fixes"] == [debtor_fix]
    out["small_mcp_preview_unbank"] = kept(pending)
    pending = ok(call("GET", f"/session/{sid}/preview/{by_host_kiosk['preview_id']}"))
    assert pending["body"]["origin"] == "mcp"
    assert pending["body"]["route_mismatches"] == by_host_kiosk["route_mismatches"]
    out["small_mcp_preview_kiosk"] = kept(pending)

    # The assistant proposes the same, and both batches as one.
    connected = ok(call("POST", f"/session/{sid}/assistant/connect", {
        "provider_kind": "openai_compatible", "model": "scripted-model",
        "base_url": f"http://127.0.0.1:{MODEL.server_address[1]}/v1",
        "api_key": "capture-placeholder-not-a-key"}))
    assert connected["body"]["connected"] is True
    proposes(UNBANK, "I previewed taking the Readers out of the bank. The rail's load demand "
                     "still names the bank as debtor, and the preview offers a companion fix.")
    asked = {"text": "Take the Readers out of the bank."}
    answer = ok(call("POST", f"/session/{sid}/assistant/message", asked))
    assert answer["body"]["preview"]["origin"] == "assistant"
    assert answer["body"]["preview"]["operations"] == UNBANK
    assert answer["body"]["preview"]["companion_fixes"] == [debtor_fix]
    answer["body"]["preview"] = trimmed(answer["body"]["preview"])
    out["small_assistant_message_unbank"] = {"request": asked, **answer}

    proposes(UNBANK + KIOSK, "I previewed both changes as one batch. The preview has one "
                             "companion fix and one route mismatch: a purchase at the kiosk "
                             "would not lower the card balance.")
    asked = {"text": "Also add a travel kiosk that sends purchases as Kiosk-Purchase."}
    answer = ok(call("POST", f"/session/{sid}/assistant/message", asked))
    both_body = answer["body"]["preview"]
    assert both_body["origin"] == "assistant" and both_body["operations"] == UNBANK + KIOSK
    assert both_body["companion_fixes"] == [debtor_fix] and len(both_body["route_mismatches"]) == 1
    answer["body"]["preview"] = trimmed(both_body)
    out["small_assistant_message_kiosk"] = {"request": asked, **answer}
    assert not SCRIPT, "the model was asked less often than scripted"

    # What the page attaches to: the draft with the proposals waiting.
    current = ok(call("GET", "/session/current"))
    assert current["body"]["session_id"] == sid and current["body"]["revision"] == 0
    assert current["body"]["valid"] is True and current["body"]["undo_depth"] == 0
    waiting = {p["preview_id"]: p["origin"] for p in current["body"]["pending_previews"]}
    assert waiting[by_host["preview_id"]] == "mcp" and waiting[by_host_kiosk["preview_id"]] == "mcp"
    assert current["body"]["assistant"]["connected"] is True
    out["small_current"] = current
    out["small_assistant_status"] = ok(call("GET", f"/session/{sid}/assistant"))

    catalog = ok(call("GET", f"/session/{sid}/operations"))
    KEEP = {"unbind_pop_custodian", "set_demand_parties", "set_scenario"}
    assert KEEP <= {e["name"] for e in catalog["body"]["operations"]}
    catalog["body"]["operations"] = [e for e in catalog["body"]["operations"] if e["name"] in KEEP]
    catalog["body"]["kits"] = []
    out["small_catalog"] = catalog

    # The page previews the same batch itself (the batch tray).
    by_page = preview(sid, UNBANK)
    assert by_page["body"]["origin"] == "ui" and by_page["body"]["companion_fixes"] == [debtor_fix]
    out["small_preview_unbank"] = kept(by_page)

    # Accepting the fix: the batch plus the fix's operations, previewed again.
    fixed = preview(sid, UNBANK + debtor_fix["operations"])
    assert fixed["body"]["valid"] is True and fixed["body"]["companion_fixes"] == []
    assert fixed["body"]["origin"] == "ui"
    out["small_preview_unbank_fixed"] = kept(fixed)
    fixed_both = preview(sid, UNBANK + KIOSK + debtor_fix["operations"])
    assert fixed_both["body"]["valid"] is True and fixed_both["body"]["companion_fixes"] == []
    # The fix is gone; the mismatch is still reported, and still only a warning.
    assert fixed_both["body"]["route_mismatches"] == both_body["route_mismatches"]
    out["small_preview_unbank_kiosk_fixed"] = kept(fixed_both)

    # Confirm applies the batch and the fix as one batch; one undo takes both back.
    applied = ok(call("POST", f"/session/{sid}/apply", {"preview_id": fixed["body"]["preview_id"]}))
    assert applied["body"]["applied_operations"] == UNBANK + debtor_fix["operations"]
    assert applied["body"]["valid"] is True and applied["body"]["undo_depth"] == 1
    assert applied["body"]["document"]["yaml_text"] == fixed["body"]["document"]["yaml_text"]
    out["small_apply_unbank_fixed"] = applied
    undone = ok(call("POST", f"/session/{sid}/undo"))
    assert undone["body"]["undo_depth"] == 0 and undone["body"]["redo_depth"] == 1
    assert undone["body"]["document"]["yaml_text"] == current["body"]["document"]["yaml_text"]
    out["small_undo_unbank_fixed"] = undone
    ok(call("POST", f"/session/{sid}/close", {"on_dirty": "discard"}))
finally:
    MODEL.shutdown()
    PROC.stdin.close()
    try:
        PROC.wait(timeout=20)
    except subprocess.TimeoutExpired:
        PROC.terminate()
        PROC.wait(timeout=10)
    shutil.rmtree(DRAFTS, ignore_errors=True)

# One entry per line: the session states are large.
lines = [f" {json.dumps(key)}: {json.dumps(value, separators=(',', ':'))}" for key, value in out.items()]
OUT.write_text("{\n" + ",\n".join(lines) + "\n}\n")
for key, value in out.items():
    if key != "_note":
        print(key, value["status"], len(json.dumps(value)))
