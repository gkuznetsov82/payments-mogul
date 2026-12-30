"""Capture the payloads of the last-product and `delete_pop` tests of the
guided delete from the running World Builder service into
`deleteLastProductPayloads.json` (read by `lastProductHarness.ts`).

    python -m uvicorn engine.world_builder.service:app --port 8109
    python world-builder-frontend/src/__tests__/fixtures/capture_delete_last_product.py \\
        http://localhost:8109 \\
        world-builder-frontend/src/__tests__/fixtures/deleteLastProductPayloads.json .

Arguments: the service URL, the fixture to write, the repository root. The
world is configs/prototype_v3_runtime_example.yaml, unchanged (spec 97
acceptance criteria 28 and 30). Only refusals and the catalog entries of the
deletes are kept: the session states of that world are large, and the tests
that confirm and undo a cascade run on the small world of
`capture_delete_flow.py`.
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


def close(sid):
    call("POST", f"/session/{sid}/close", {"on_dirty": "discard"})


world_text = (REPO / "configs" / "prototype_v3_runtime_example.yaml").read_text()

out = {
    "_note": (
        "Captured from engine.world_builder.service (python -m uvicorn "
        "engine.world_builder.service:app) on 2026-12-30 by the guided-delete tests of a "
        "vendor's last product and of delete_pop. Each entry is {status, body} exactly as the "
        "service answered, but for `catalog`, which keeps the three operations the tests read "
        "and leaves out `helpers.references`. The world is "
        "configs/prototype_v3_runtime_example.yaml, unchanged. Regenerate with "
        "capture_delete_last_product.py rather than edit by hand."
    ),
}


def fresh(label):
    state = ok(call("POST", "/session/open", {"yaml_text": world_text, "label": label}))
    assert state["body"]["document"]["yaml_text"] == world_text, "the world is opened unchanged"
    return state, state["body"]["session_id"]


def with_args(call_, **extra):
    return {"op": call_["op"], "args": {**call_["args"], **extra}}


# ------------------------------------------------- catalog (a subset of it)
state, sid = fresh("default-world.yaml")
catalog = ok(call("GET", f"/session/{sid}/operations"))
KEEP = {"delete_vendor", "delete_product", "delete_pop"}
names = {e["name"] for e in catalog["body"]["operations"]}
assert KEEP <= names, KEEP - names
catalog["body"]["operations"] = [e for e in catalog["body"]["operations"] if e["name"] in KEEP]
catalog["body"]["kits"] = []
catalog["body"]["helpers"].pop("references", None)
out["catalog"] = catalog

# ----------------- the linked last product of an issuer (criterion 28)
DELETE_PRODUCT = {"op": "delete_product",
                  "args": {"product_id": "prod_prepaid_beta", "vendor_id": "vendor_beta"}}
refused = preview(sid, [DELETE_PRODUCT], 422)
details = refused["body"]["refusal"]["details"]
assert details["choices"] == ["cancel", "cascade"], details["choices"]
assert set(details["unavailable"]) == {"rebind", "remove_dependents"}
assert details["also_deletes"] == [{"kind": "vendor", "vendor_id": "vendor_beta"}]
out["product_refused"] = refused
# A path that cannot be used, asked for all the same.
out["product_remove_dependents_refused"] = preview(
    sid, [with_args(DELETE_PRODUCT, on_reference="remove_dependents")], 422)
# A rebind asked on the last product is refused for the product, whatever the map.
asked = preview(sid, [with_args(DELETE_PRODUCT, on_reference="rebind",
                                rebind_map={"*": {"product_id": "prod_prepaid_alpha"}})], 422)
assert asked["body"]["refusal"]["reason"] == "would_leave_vendor_without_product", asked["body"]["refusal"]
assert asked["body"]["refusal"]["details"]["choices"] == ["cancel", "cascade"]
out["product_rebind_refused"] = asked
# In a batch whose later operation adds another product to the vendor, the
# paths hold for that batch: remove_dependents can be used, a cascade cannot.
SECOND_PRODUCT = {"op": "create_product", "args": {
    "vendor_id": "vendor_beta", "product_id": "prod_beta_second", "product_label": "Beta second",
    "product_class": "SinkProduct", "pipeline_profile_id": "acquiring_pipeline",
    "entity_roles": {"self_agent": {"agent_id": "vendor_beta"},
                     "self_product": {"product_id": "prod_beta_second"}},
    "default_product_role": "self_product"}}
in_batch = preview(sid, [DELETE_PRODUCT, SECOND_PRODUCT], 422)
details = in_batch["body"]["refusal"]["details"]
assert details["choices"] == ["cancel", "remove_dependents"], details["choices"]
assert set(details["unavailable"]) == {"rebind", "cascade"}, details["unavailable"]
out["product_batch_refused"] = in_batch
# The cascade is previewed and lists the vendor; only that list is kept.
pv = preview(sid, [with_args(DELETE_PRODUCT, on_reference="cascade")])
assert ("vendor", "vendor_beta") in [(r["kind"], r["id"]) for r in pv["body"]["removed"]]
out["product_cascade_removed"] = {"status": pv["status"], "body": {"removed": pv["body"]["removed"]}}

# ------------------------------------------ delete_pop (criterion 30)
DELETE_POP = {"op": "delete_pop", "args": {"pop_id": "pop_main"}}
refused = preview(sid, [DELETE_POP], 422)
assert refused["body"]["refusal"]["details"]["choices"] == ["cancel", "remove_dependents", "cascade"]
out["pop_refused"] = refused
out["pop_rebind_refused"] = preview(sid, [with_args(DELETE_POP, on_reference="rebind")], 422)
assert out["pop_rebind_refused"]["body"]["refusal"]["reason"] == "rebind_not_offered"

# --------------- a last product nothing references: refused all the same
# A vendor with one product, cloned from one the world has; nothing names the clone.
source = next(v for v in state["body"]["document"]["parsed"]["world"]["vendor_agents"]
              if v["vendor_id"] == "vendor_acquirer_row")
clone = [{"op": "clone_vendor", "args": {
    "vendor_id": source["vendor_id"], "new_vendor_id": "vendor_solo",
    "product_id_map": {source["products"][0]["product_id"]: "prod_solo"}}}]
solo = [*clone, {"op": "delete_product", "args": {"product_id": "prod_solo", "vendor_id": "vendor_solo"}}]
refused = preview(sid, solo, 422)
assert refused["body"]["refusal"]["reason"] == "would_leave_vendor_without_product"
assert refused["body"]["refusal"]["details"]["references"] == []
out["solo_refused"] = refused
close(sid)

OUT.write_text(json.dumps(out, indent=1) + "\n")
for key, value in out.items():
    if key != "_note":
        print(key, value["status"], len(json.dumps(value)))
