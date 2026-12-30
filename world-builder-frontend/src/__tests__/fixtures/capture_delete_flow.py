"""Capture the payloads of the guided-delete tests from the running World
Builder service into `deleteFlowPayloads.json` (read by `deleteHarness.ts`).

    python -m uvicorn engine.world_builder.service:app --port 8109
    python world-builder-frontend/src/__tests__/fixtures/capture_delete_flow.py \\
        http://localhost:8109 \\
        world-builder-frontend/src/__tests__/fixtures/deleteFlowPayloads.json .

Arguments: the service URL, the fixture to write, the repository root. Session
and preview ids differ on every run; the tests read them from the fixture.
"""

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = sys.argv[1]
OUT = Path(sys.argv[2])
REPO = Path(sys.argv[3])


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as res:
            return {"status": res.status, "body": json.loads(res.read())}
    except urllib.error.HTTPError as exc:
        return {"status": exc.code, "body": json.loads(exc.read())}


def ok(answer, status=200):
    assert answer["status"] == status, json.dumps(answer)[:800]
    return answer


def preview(sid, ops, status=200):
    return ok(call("POST", f"/session/{sid}/preview", {"operations": ops}), status)


def apply(sid, pv):
    return ok(call("POST", f"/session/{sid}/apply", {"preview_id": pv["body"]["preview_id"]}))


def close(sid):
    call("POST", f"/session/{sid}/close", {"on_dirty": "discard"})


# ---------------------------------------------------------------- the world
# prototype_v0 (no pipeline, small), with two more products on the issuer, a
# Pop link to one of them, and a calendar, a region and a vendor in the region.
base_text = (REPO / "configs" / "prototype_v0.yaml").read_text()
seed = ok(call("POST", "/session/open", {"yaml_text": base_text, "label": "seed"}))
sid = seed["body"]["session_id"]
build = [
    {"op": "create_product", "args": {
        "vendor_id": "vendor_alpha", "product_id": "prod_gift_alpha",
        "product_label": "Alpha Gift Card", "product_class": "RetailPayment-Card-Prepaid"}},
    {"op": "create_product", "args": {
        "vendor_id": "vendor_alpha", "product_id": "prod_travel_alpha",
        "product_label": "Alpha Travel Card", "product_class": "RetailPayment-Card-Prepaid"}},
    {"op": "create_product_link", "args": {
        "pop_id": "pop_main", "vendor_id": "vendor_alpha", "product_id": "prod_gift_alpha",
        "known": True, "onboarded_count": 0}},
    {"op": "create_calendar", "args": {"calendar_id": "cal_main", "weekend_profile": "sat_sun"}},
    {"op": "create_region", "args": {"region_id": "region_home", "calendar_id": "cal_main"}},
    {"op": "set_vendor_region", "args": {"vendor_id": "vendor_alpha", "region_id": "region_home"}},
]
pv = call("POST", f"/session/{sid}/preview", {"operations": build})
if pv["status"] != 200:
    print(json.dumps(pv, indent=1)[:3000])
    sys.exit(1)
built = apply(sid, pv)
assert built["body"]["valid"], built["body"]["validation"]["errors"]
world_text = built["body"]["document"]["yaml_text"]
close(sid)

out = {
    "_note": (
        "Captured from engine.world_builder.service (python -m uvicorn "
        "engine.world_builder.service:app) on 2026-12-30 by the guided-delete tests. Each "
        "entry is {status, body} exactly as the service answered; `catalog` keeps a subset "
        "of the operations. The world is configs/prototype_v0.yaml with two more products on "
        "the issuer, a Pop link to one of them, a calendar, a region and the issuer in that "
        "region. The merchants vendor keeps its one product, the channel the Pop links to. "
        "The `batch_*` and `channel_batch_*` entries are previews of two operations: the "
        "paths of their refusals hold for the batch. `vendor_refused` is the delete of the "
        "issuer, whose two products the Pop links to. "
        "Regenerate with capture_delete_flow.py rather than edit by hand."
    ),
}


def fresh(label):
    state = ok(call("POST", "/session/open", {"yaml_text": world_text, "label": label}))
    return state, state["body"]["session_id"]


# ------------------------------------------------- catalog (a subset of it)
state, sid = fresh("delete-flow.yaml")
catalog = ok(call("GET", f"/session/{sid}/operations"))
KEEP = {
    "create_vendor", "create_product", "create_pop", "create_product_link",
    "create_channel_link", "set_role_binding",
    "delete_vendor", "delete_product", "delete_pop", "delete_profile",
    "delete_region", "delete_calendar", "delete_product_link",
    "rename_vendor", "rename_product", "rename_pop", "rename_profile",
}
names = {e["name"] for e in catalog["body"]["operations"]}
assert KEEP <= names, KEEP - names
catalog["body"]["operations"] = [e for e in catalog["body"]["operations"] if e["name"] in KEEP]
catalog["body"]["kits"] = []
out["catalog"] = catalog
out["open"] = state

DELETE_PRODUCT = {"op": "delete_product",
                  "args": {"product_id": "prod_gift_alpha", "vendor_id": "vendor_alpha"}}


def with_args(call_, **extra):
    return {"op": call_["op"], "args": {**call_["args"], **extra}}


# ------------------------ family 1: delete_product, remove dependents (criterion 7)
refused = preview(sid, [DELETE_PRODUCT], 422)
out["product_refused"] = refused
link_path = refused["body"]["refusal"]["details"]["references"][0]["path"]
# Rebind previews on the same revision (criterion 19). An id typed in the
# dialog's picker is sent under its field alone; a chosen entry fills the vendor.
out["product_rebind_missing"] = preview(
    sid, [with_args(DELETE_PRODUCT, on_reference="rebind",
                    rebind_map={link_path: {"product_id": "prod_missing"}})], 422)
out["product_rebind_duplicate"] = preview(
    sid, [with_args(DELETE_PRODUCT, on_reference="rebind",
                    rebind_map={link_path: {"vendor_id": "vendor_alpha", "product_id": "prod_prepaid_alpha"}})], 422)
out["product_rebind_ok"] = preview(
    sid, [with_args(DELETE_PRODUCT, on_reference="rebind",
                    rebind_map={link_path: {"vendor_id": "vendor_alpha", "product_id": "prod_travel_alpha"}})])
pv = preview(sid, [with_args(DELETE_PRODUCT, on_reference="remove_dependents")])
out["product_remove_dependents"] = pv
out["product_applied"] = apply(sid, pv)
out["product_undone"] = ok(call("POST", f"/session/{sid}/undo"))
close(sid)

# ------------------------------------- family 2: delete_calendar, cascade
state, sid = fresh("delete-flow.yaml")
out["open_calendar"] = state
DELETE_CALENDAR = {"op": "delete_calendar", "args": {"calendar_id": "cal_main"}}
out["calendar_refused"] = preview(sid, [DELETE_CALENDAR], 422)
out["calendar_remove_dependents_blocked"] = preview(
    sid, [with_args(DELETE_CALENDAR, on_reference="remove_dependents")], 422)
pv = preview(sid, [with_args(DELETE_CALENDAR, on_reference="cascade")])
out["calendar_cascade"] = pv
out["calendar_applied"] = apply(sid, pv)
out["calendar_undone"] = ok(call("POST", f"/session/{sid}/undo"))
close(sid)

# ------- family 3: delete_product of a vendor's last product, cascade (criterion 28)
# The merchants vendor owns one product, and the Pop's channel link names it.
state, sid = fresh("delete-flow.yaml")
out["open_channel"] = state
DELETE_CHANNEL = {"op": "delete_product",
                  "args": {"product_id": "prod_card_acceptance", "vendor_id": "vendor_merchants_row"}}
refused = preview(sid, [DELETE_CHANNEL], 422)
details = refused["body"]["refusal"]["details"]
assert details["choices"] == ["cancel", "cascade"], details
assert details["also_deletes"] == [{"kind": "vendor", "vendor_id": "vendor_merchants_row"}], details
out["channel_refused"] = refused
pv = preview(sid, [with_args(DELETE_CHANNEL, on_reference="cascade")])
out["channel_cascade"] = pv
out["channel_applied"] = apply(sid, pv)
out["channel_undone"] = ok(call("POST", f"/session/{sid}/undo"))
close(sid)

# ---------------- family 4: two deletes in one batch, each with its own question
# The paths of a refusal hold for the batch. The first delete asks first; with
# its path chosen, the second asks its own.
state, sid = fresh("delete-flow.yaml")
refused = preview(sid, [DELETE_PRODUCT, DELETE_CALENDAR], 422)
refusal = refused["body"]["refusal"]
assert refusal["index"] == 0 and refusal["operation"] == "delete_product", refusal
assert refusal["details"]["choices"] == ["cancel", "rebind", "remove_dependents", "cascade"], refusal
out["batch_refused"] = refused
second = preview(sid, [with_args(DELETE_PRODUCT, on_reference="remove_dependents"), DELETE_CALENDAR], 422)
refusal = second["body"]["refusal"]
assert refusal["index"] == 1 and refusal["operation"] == "delete_calendar", refusal
assert refusal["details"]["choices"] == ["cancel", "cascade"], refusal
out["batch_calendar_question"] = second
out["batch_settled"] = preview(sid, [with_args(DELETE_PRODUCT, on_reference="remove_dependents"),
                                     with_args(DELETE_CALENDAR, on_reference="cascade")])
close(sid)

# ------ family 5: a last product, and a later operation that adds another product
# The vendor stands in this batch, so remove_dependents can be used; a cascade
# would delete the vendor the later operation adds the product to.
state, sid = fresh("delete-flow.yaml")
out["open_channel_batch"] = state
SECOND_PRODUCT = {"op": "create_product", "args": {
    "vendor_id": "vendor_merchants_row", "product_id": "prod_second_row",
    "product_label": "Second product", "product_class": "GenericProduct"}}
refused = preview(sid, [DELETE_CHANNEL, SECOND_PRODUCT], 422)
details = refused["body"]["refusal"]["details"]
assert details["choices"] == ["cancel", "remove_dependents"], details
assert sorted(details["unavailable"]) == ["cascade", "rebind"], details
assert "operation 2 (create_product)" in details["unavailable"]["cascade"], details
out["channel_batch_refused"] = refused
out["channel_batch_cascade_refused"] = preview(
    sid, [with_args(DELETE_CHANNEL, on_reference="cascade"), SECOND_PRODUCT], 422)
# The chosen path previews the whole batch; confirm applies both operations
# as one batch, and one undo takes both back.
pv = preview(sid, [with_args(DELETE_CHANNEL, on_reference="remove_dependents"), SECOND_PRODUCT])
out["channel_batch_remove_dependents"] = pv
applied = apply(sid, pv)
products = [p["product_id"] for v in applied["body"]["document"]["parsed"]["world"]["vendor_agents"]
            if v["vendor_id"] == "vendor_merchants_row" for p in v["products"]]
assert products == ["prod_second_row"], products
out["channel_batch_applied"] = applied
undone = ok(call("POST", f"/session/{sid}/undo"))
assert undone["body"]["document"]["yaml_text"] == world_text, "one undo restores both"
out["channel_batch_undone"] = undone
close(sid)

# ---------- family 6: delete_vendor, two references to products of the vendor
# The Pop links to two products of the issuer: a rebind needs a target for
# each, or one for both.
state, sid = fresh("delete-flow.yaml")
refused = preview(sid, [{"op": "delete_vendor", "args": {"vendor_id": "vendor_alpha"}}], 422)
details = refused["body"]["refusal"]["details"]
assert [r["target_kind"] for r in details["references"]] == ["product", "product"], details
out["vendor_refused"] = refused
close(sid)

# -------------------- a draft whose diagnostics name a node and a path
state, sid = fresh("delete-flow.yaml")
broken_text = world_text.replace("product_id: prod_gift_alpha\n      known", "product_id: prod_nowhere\n      known")
if broken_text == world_text:
    broken_text = None
close(sid)
if broken_text is None:
    print("could not break the link; yaml was:\n", world_text)
    sys.exit(1)
broken = ok(call("POST", "/session/open", {"yaml_text": broken_text, "label": "broken-link.yaml"}))
out["open_broken"] = broken
close(broken["body"]["session_id"])

OUT.write_text(json.dumps(out, indent=1) + "\n")
for key, value in out.items():
    if key != "_note":
        print(key, value["status"], len(json.dumps(value)))
