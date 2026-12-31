/* Payloads of the guided delete on the shipped default world, unchanged
 * (configs/prototype_v3_runtime_example.yaml; spec 97 acceptance criteria 28
 * and 30), captured from the running service
 * (fixtures/deleteLastProductPayloads.json, written by
 * fixtures/capture_delete_last_product.py).
 *
 * Every vendor of that world owns one product. `prod_prepaid_beta` is the
 * last product of `vendor_beta`; a link of `pop_main` and two opening rows of
 * the bank name it. `pop_main` is banked: an opening row of the bank names it.
 * The issuers hold claims at the bank, and the profiles trigger on each
 * other's intents and settlement demands.
 */

import payloads from "./fixtures/deleteLastProductPayloads.json";
import type { Catalog, RefusalBody, RemovedEntry } from "../lib/editorTypes";
import type { Captured } from "./editorHarness";

const raw = payloads as unknown as Record<string, Captured>;

function cap<T>(name: string): Captured<T> {
  const entry = raw[name];
  if (!entry || typeof entry !== "object" || !("status" in entry)) {
    throw new Error(`no captured payload '${name}'`);
  }
  // A deep copy, so a test cannot change the fixture for the next one.
  return JSON.parse(JSON.stringify(entry)) as Captured<T>;
}

export const lastProductCaptured = {
  /** The catalog of that world, with the entries of the operations below. */
  catalog: () => cap<Catalog>("catalog"),
  /** `delete_product` of the linked last product, default `on_reference`. */
  productRefused: () => cap<RefusalBody>("product_refused"),
  /** The same delete asked with `remove_dependents`, a path that cannot be used. */
  productRemoveDependentsRefused: () => cap<RefusalBody>("product_remove_dependents_refused"),
  /** The same delete asked with `rebind` and a map: refused for the product,
   *  whatever the map. */
  productRebindRefused: () => cap<RefusalBody>("product_rebind_refused"),
  /** The delete followed, in one batch, by `BETA_SECOND_PRODUCT`: the paths
   *  hold for that batch. */
  productBatchRefused: () => cap<RefusalBody>("product_batch_refused"),
  /** What the cascade preview of that delete lists as removed. */
  productCascadeRemoved: () => cap<{ removed: RemovedEntry[] }>("product_cascade_removed"),
  /** `delete_pop` of the banked Pop, default `on_reference`. */
  popRefused: () => cap<RefusalBody>("pop_refused"),
  /** `delete_pop` asked to rebind. */
  popRebindRefused: () => cap<RefusalBody>("pop_rebind_refused"),
  /** `delete_product` of a last product nothing references, default `on_reference`. */
  soloRefused: () => cap<RefusalBody>("solo_refused"),
  /** `clear_product_claim` of an issuer's claim its claim ref and an opening
   *  row still name: an operation with two paths of its own. */
  claimRefused: () => cap<RefusalBody>("claim_refused"),
  /** `delete_profile` of the issuers' profile: references to the profile, to
   *  two of its intents and to one of its settlement demands. */
  profileRefused: () => cap<RefusalBody>("profile_refused"),
  /** `delete_ledger` of a ledger four posting rules of its profile name. */
  ledgerRefused: () => cap<RefusalBody>("ledger_refused"),
};

export const DELETE_BETA = {
  op: "delete_product",
  args: { product_id: "prod_prepaid_beta", vendor_id: "vendor_beta" },
};
export const DELETE_POP = { op: "delete_pop", args: { pop_id: "pop_main" } };
export const CLEAR_CLAIM = {
  op: "clear_product_claim",
  args: {
    product_id: "prod_prepaid_beta",
    vendor_id: "vendor_beta",
    claim_ref: "settlement",
    custodian_role: "correspondent_product",
  },
};
export const DELETE_ISSUER_PROFILE = {
  op: "delete_profile",
  args: { pipeline_profile_id: "prepaid_card_pipeline" },
};
export const DELETE_LEDGER = {
  op: "delete_ledger",
  args: { pipeline_profile_id: "prepaid_card_pipeline", ledger_ref: "customer_funds" },
};
/** The later operation of the `productBatchRefused` capture. */
export const BETA_SECOND_PRODUCT = {
  op: "create_product",
  args: {
    vendor_id: "vendor_beta",
    product_id: "prod_beta_second",
    product_label: "Beta second",
    product_class: "SinkProduct",
    pipeline_profile_id: "acquiring_pipeline",
    entity_roles: {
      self_agent: { agent_id: "vendor_beta" },
      self_product: { product_id: "prod_beta_second" },
    },
    default_product_role: "self_product",
  },
};
