/* The guided delete as the page follows it (spec 97 §Delete, ADR-0012
 * decisions 22, 27 and 29): what a refusal lists, which paths it says can be
 * used and why the others cannot, how a chosen path is turned into the batch
 * that is previewed, how a refused path keeps the flow open, and the rebind
 * targets the catalog of the open draft offers.
 */

import { describe, expect, it } from "vitest";

import type { PreviewState } from "../hooks/useEditorSession";
import {
  ALL_REFERENCES,
  alsoDeletesOf,
  batchWithChoice,
  buildRebindMap,
  choicesOf,
  continueDeleteFlow,
  describeDeleted,
  offeredPaths,
  rebindField,
  rebindMapOf,
  rebindOptions,
  rebindShape,
  rebindTarget,
  referencesOf,
  refusedDeleteIndex,
  resolveDeleteFlow,
  shareOneTarget,
  startDeleteFlow,
  unavailableOf,
  type RebindEntry,
  type RebindPart,
} from "../lib/deleteFlow";
import type { OperationCall, PreviewBody, RefusalBody } from "../lib/editorTypes";
import {
  BATCH_OF_TWO,
  CHANNEL_LINK_PATH,
  deleteCaptured,
  GIFT_LINK_PATH,
  LAST_PRODUCT_THEN_ANOTHER,
  PREPAID_LINK_PATH,
} from "./deleteHarness";
import type { Captured } from "./editorHarness";
import {
  BETA_SECOND_PRODUCT,
  CLEAR_CLAIM,
  DELETE_BETA,
  DELETE_ISSUER_PROFILE,
  DELETE_LEDGER,
  DELETE_POP,
  lastProductCaptured,
} from "./lastProductHarness";

const DELETE_PRODUCT: OperationCall = {
  op: "delete_product",
  args: { product_id: "prod_gift_alpha", vendor_id: "vendor_alpha" },
};

function refused(answer: Captured<RefusalBody>, operations: OperationCall[]): PreviewState {
  return {
    kind: "refused",
    operations,
    status: answer.status,
    reason: answer.body.reason ?? null,
    message: answer.body.message ?? "",
    refusal: answer.body.refusal ?? null,
  };
}

function proposed(answer: Captured<PreviewBody>): PreviewState {
  return {
    kind: "proposed",
    operations: answer.body.operations,
    body: answer.body,
    stale: null,
    error: null,
  };
}

const catalog = deleteCaptured.catalog().body;
/** The catalog of the default world, unchanged (lastProductHarness.ts). */
const defaultCatalog = lastProductCaptured.catalog().body;

describe("a refused delete", () => {
  it("lists every remaining reference with its path, kind and description", () => {
    const refs = referencesOf(deleteCaptured.productRefused().body.refusal);
    expect(refs).toHaveLength(1);
    expect(refs[0]).toMatchObject({
      path: GIFT_LINK_PATH,
      kind: "product_link",
      description: "Pop 'pop_main' links to instrument vendor_alpha/prod_gift_alpha",
      owner: { kind: "pop", id: "pop_main" },
      targetKind: "product",
      target: { vendor_id: "vendor_alpha", product_id: "prod_gift_alpha" },
    });
    expect(referencesOf(null)).toEqual([]);
    expect(choicesOf(deleteCaptured.productRefused().body.refusal)).toEqual([
      "cancel",
      "rebind",
      "remove_dependents",
      "cascade",
    ]);
  });

  it("starts a flow only for a delete the service refused with references_remain", () => {
    const first = refused(deleteCaptured.productRefused(), [DELETE_PRODUCT]);
    expect(refusedDeleteIndex(first, catalog)).toBe(0);
    const flow = startDeleteFlow(first, catalog)!;
    expect(flow.index).toBe(0);
    expect(flow.references.map((r) => r.path)).toEqual([GIFT_LINK_PATH]);
    expect(flow.attempt).toBeNull();
    expect(flow.unavailable).toEqual({});
    expect(flow.offered).toEqual(["refuse", "rebind", "remove_dependents", "cascade"]);
    expect(flow.shown).toBe(first);

    // Another refusal, a proposed batch and a missing catalog start none.
    expect(startDeleteFlow(refused(deleteCaptured.productRebindMissing(), [DELETE_PRODUCT]), catalog)).toBeNull();
    expect(startDeleteFlow(proposed(deleteCaptured.productRemoveDependents()), catalog)).toBeNull();
    expect(startDeleteFlow(first, null)).toBeNull();
    expect(startDeleteFlow(null, catalog)).toBeNull();
    // An operation that takes no on_reference is no guided delete.
    const other = refused(deleteCaptured.productRefused(), [{ op: "rename_product", args: {} }]);
    expect(startDeleteFlow(other, catalog)).toBeNull();
  });
});

describe("the chosen path", () => {
  const flow = startDeleteFlow(refused(deleteCaptured.productRefused(), [DELETE_PRODUCT]), catalog)!;

  it("is the same delete with on_reference, and rebind_map only for a rebind", () => {
    expect(batchWithChoice(flow, "remove_dependents")).toEqual([
      { op: "delete_product", args: { ...DELETE_PRODUCT.args, on_reference: "remove_dependents" } },
    ]);
    const map = { [GIFT_LINK_PATH]: { vendor_id: "vendor_alpha", product_id: "prod_travel_alpha" } };
    expect(batchWithChoice(flow, "rebind", map)).toEqual([
      { op: "delete_product", args: { ...DELETE_PRODUCT.args, on_reference: "rebind", rebind_map: map } },
    ]);
    // A map left over from an earlier attempt does not travel with another path.
    const typed = {
      operations: [{ op: "delete_product", args: { ...DELETE_PRODUCT.args, on_reference: "rebind", rebind_map: map } }],
      index: 0,
    };
    expect(batchWithChoice(typed, "cascade")[0].args).toEqual({
      ...DELETE_PRODUCT.args,
      on_reference: "cascade",
    });
    // The submitted batch is not changed in place.
    expect(DELETE_PRODUCT.args).toEqual({ product_id: "prod_gift_alpha", vendor_id: "vendor_alpha" });
  });

  it("changes only the refused operation of a larger batch", () => {
    const other: OperationCall = { op: "update_vendor", args: { vendor_id: "vendor_alpha" } };
    const batch = batchWithChoice({ operations: [other, DELETE_PRODUCT], index: 1 }, "cascade");
    expect(batch[0]).toBe(other);
    expect(batch[1].args.on_reference).toBe("cascade");
  });

  it("ends the flow when it previews, and keeps it when the service refuses it", () => {
    const choice = {
      onReference: "rebind" as const,
      rebindMap: { "*": { vendor_id: "vendor_alpha", product_id: "prod_missing" } },
    };
    expect(continueDeleteFlow(flow, choice, proposed(deleteCaptured.productRebindOk()))).toBeNull();
    // No answer (the request failed): the flow is as it was.
    expect(continueDeleteFlow(flow, choice, null)).toBe(flow);

    const answer = refused(deleteCaptured.productRebindMissing(), batchWithChoice(flow, "rebind", choice.rebindMap));
    const next = continueDeleteFlow(flow, choice, answer)!;
    expect(next.refusal).toBe(flow.refusal);
    expect(next.shown).toBe(answer);
    expect(next.attempt).toMatchObject({
      onReference: "rebind",
      rebindMap: choice.rebindMap,
      status: 422,
      reason: "rebind_target_invalid",
      path: GIFT_LINK_PATH,
    });
    expect(next.attempt!.message).toContain("product 'prod_missing' is not in the document");
    // The reference is the one already listed, not a second row.
    expect(next.references.map((r) => r.path)).toEqual([GIFT_LINK_PATH]);
  });

  it("knows from the first refusal which paths cannot be used, and why", () => {
    const call: OperationCall = { op: "delete_calendar", args: { calendar_id: "cal_main" } };
    const first = deleteCaptured.calendarRefused();
    const start = startDeleteFlow(refused(first, [call]), catalog)!;
    // A region cannot stand without its calendar, and the draft has no other calendar.
    expect(choicesOf(first.body.refusal)).toEqual(["cancel", "cascade"]);
    expect(Object.keys(start.unavailable).sort()).toEqual(["rebind", "remove_dependents"]);
    expect(start.unavailable.remove_dependents).toContain("no dependent row to remove");
    expect(start.unavailable.rebind).toContain("regions[region_home].calendar_id");
    expect(start.unavailable).toEqual(unavailableOf(first.body.refusal));

    // Asked for all the same, the path is refused with the same reasons.
    const choice = { onReference: "remove_dependents" as const };
    const answer = refused(
      deleteCaptured.calendarRemoveDependentsBlocked(),
      batchWithChoice(start, "remove_dependents"),
    );
    const next = continueDeleteFlow(start, choice, answer)!;
    expect(next.unavailable).toEqual(start.unavailable);
    expect(next.attempt!.reason).toBe("references_remain");
    expect(next.attempt!.message).toContain("cannot settle 1 reference(s)");
    expect(next.references).toHaveLength(1);
    // Typed with that path in the first place, the flow starts knowing it.
    expect(startDeleteFlow(answer, catalog)!.unavailable).toEqual(start.unavailable);
  });

  it("merges what a later refusal says cannot be used", () => {
    const flow0 = startDeleteFlow(refused(deleteCaptured.productRefused(), [DELETE_PRODUCT]), catalog)!;
    const answer = deleteCaptured.productRebindMissing();
    answer.body.refusal!.details.unavailable = { rebind: "no target is left", cascade: 7 };
    const next = continueDeleteFlow(
      flow0,
      { onReference: "rebind", rebindMap: { "*": { product_id: "x" } } },
      refused(answer, batchWithChoice(flow0, "rebind", { "*": { product_id: "x" } })),
    )!;
    // A reason that is not text is no reason.
    expect(next.unavailable).toEqual({ rebind: "no target is left" });
  });

  it("resolves the flow of the preview the page shows", () => {
    const first = flow.shown;
    expect(resolveDeleteFlow(null, null, first, catalog)).toMatchObject({ index: 0, attempt: null });
    expect(resolveDeleteFlow(flow, null, first, catalog)).toBe(flow);

    const missing = { "*": { vendor_id: "vendor_alpha", product_id: "prod_missing" } };
    const operations = batchWithChoice(flow, "rebind", missing);
    const pending = { operations, onReference: "rebind" as const, rebindMap: missing };
    const answer = refused(deleteCaptured.productRebindMissing(), operations);
    // The answer to the pending path continues the flow, before and after it is stored.
    const during = resolveDeleteFlow(flow, pending, answer, catalog)!;
    expect(during.attempt!.reason).toBe("rebind_target_invalid");
    const stored = continueDeleteFlow(flow, pending, answer)!;
    expect(resolveDeleteFlow(stored, null, answer, catalog)).toBe(stored);
    // Any other preview is another matter.
    expect(resolveDeleteFlow(flow, null, proposed(deleteCaptured.productRebindOk()), catalog)).toBeNull();
    expect(resolveDeleteFlow(flow, null, null, catalog)).toBeNull();
    expect(resolveDeleteFlow(flow, null, refused(deleteCaptured.productRebindMissing(), operations), catalog)).toBeNull();
  });
});

/* The paths of a refusal hold for the batch it was raised in: the service
 * tries each one with the other operations. */
describe("a delete inside a batch of several operations", () => {
  it("a later operation that lets the vendor stand makes remove dependents usable and rules the cascade out", () => {
    const answer = deleteCaptured.channelBatchRefused();
    const refusal = answer.body.refusal!;
    expect(refusal.index).toBe(0);
    expect(choicesOf(refusal)).toEqual(["cancel", "remove_dependents"]);
    const reasons = unavailableOf(refusal);
    expect(Object.keys(reasons)).toEqual(["rebind", "cascade"]);
    expect(reasons.cascade).toContain("the batch is refused at operation 2 (create_product)");
    expect(reasons.cascade).toContain("vendor 'vendor_merchants_row' is not in the document");
    // No last-product reason: the vendor stands in this batch.
    expect(Object.values(reasons).join(" ")).not.toContain("last product");

    const flow = startDeleteFlow(refused(answer, LAST_PRODUCT_THEN_ANOTHER), catalog)!;
    expect(flow.index).toBe(0);
    expect(flow.unavailable).toEqual(reasons);
    const chosen = batchWithChoice(flow, "remove_dependents");
    expect(chosen[0].args.on_reference).toBe("remove_dependents");
    expect(chosen[1]).toBe(LAST_PRODUCT_THEN_ANOTHER[1]);
    // The service previews what it offered, and refuses what it called unusable where it said.
    expect(deleteCaptured.channelBatchRemoveDependents().status).toBe(200);
    const cascade = deleteCaptured.channelBatchCascadeRefused().body.refusal!;
    expect([cascade.index, cascade.operation, cascade.reason]).toEqual([1, "create_product", "not_found"]);
  });

  it("the same holds on the default world, with the reasons of its references", () => {
    const refusal = lastProductCaptured.productBatchRefused().body.refusal!;
    expect(choicesOf(refusal)).toEqual(["cancel", "remove_dependents"]);
    const reasons = unavailableOf(refusal);
    expect(Object.keys(reasons)).toEqual(["rebind", "cascade"]);
    expect(reasons.rebind).toContain("the document holds none for");
    expect(reasons.cascade).toContain("operation 2 (create_product)");
    const flow = startDeleteFlow(
      refused(lastProductCaptured.productBatchRefused(), [DELETE_BETA, BETA_SECOND_PRODUCT]),
      lastProductCaptured.catalog().body,
    )!;
    expect(flow.offered).toEqual(["refuse", "rebind", "remove_dependents", "cascade"]);
    expect(flow.unavailable).toEqual(reasons);
  });

  it("when the chosen path stands and another delete asks its own question, the flow is that delete's", () => {
    const first = startDeleteFlow(refused(deleteCaptured.batchRefused(), BATCH_OF_TWO), catalog)!;
    expect(first.index).toBe(0);
    expect(first.references.map((r) => r.path)).toEqual([GIFT_LINK_PATH]);
    expect(choicesOf(first.refusal)).toEqual(["cancel", "rebind", "remove_dependents", "cascade"]);

    const operations = batchWithChoice(first, "remove_dependents");
    const pending = { operations, onReference: "remove_dependents" as const };
    const question = deleteCaptured.batchCalendarQuestion();
    const answer = refused(question, operations);
    for (const next of [
      continueDeleteFlow(first, pending, answer, catalog)!,
      // The page continues without the catalog at hand: the paths are those the refusal names.
      continueDeleteFlow(first, pending, answer)!,
      resolveDeleteFlow(first, pending, answer, catalog)!,
    ]) {
      expect(next.index).toBe(1);
      expect(next.operations).toBe(operations);
      expect(next.refusal).toBe(question.body.refusal);
      expect(next.refusal.operation).toBe("delete_calendar");
      // Its own references and paths, and no refused attempt: the first path stood.
      expect(next.references.map((r) => r.path)).toEqual(["regions[region_home].calendar_id"]);
      expect(next.attempt).toBeNull();
      expect(Object.keys(next.unavailable).sort()).toEqual(["rebind", "remove_dependents"]);
      expect(next.offered.filter((p) => p !== "refuse")).toEqual(["rebind", "remove_dependents", "cascade"]);
      expect(next.shown).toBe(answer);
      // Its choice changes the second delete and keeps the first as chosen.
      const settled = batchWithChoice(next, "cascade");
      expect(settled.map((c) => c.args.on_reference)).toEqual(["remove_dependents", "cascade"]);
    }
    expect(deleteCaptured.batchSettled().body.operations.map((c) => c.args?.on_reference)).toEqual([
      "remove_dependents",
      "cascade",
    ]);
  });

  it("a refusal of the same delete, or one that offers no paths, stays an attempt of the flow", () => {
    const first = startDeleteFlow(refused(deleteCaptured.batchRefused(), BATCH_OF_TWO), catalog)!;
    const operations = batchWithChoice(first, "cascade");
    // Another operation refused for a reason that is no question.
    const elsewhere = deleteCaptured.channelBatchCascadeRefused();
    const next = continueDeleteFlow(first, { onReference: "cascade" }, refused(elsewhere, operations), catalog)!;
    expect(next.index).toBe(0);
    expect(next.attempt).toMatchObject({ onReference: "cascade", reason: "not_found" });
    expect(next.references.map((r) => r.path)).toEqual([GIFT_LINK_PATH]);
    // A question from inside a kit is not a delete of the batch.
    const kit = deleteCaptured.batchCalendarQuestion();
    kit.body.refusal!.from_kit = "kit_channel";
    expect(continueDeleteFlow(first, { onReference: "cascade" }, refused(kit, operations), catalog)!.index).toBe(0);
  });
});

describe("a vendor's last product (criterion 28)", () => {
  it("a rebind asked on a last product is refused for the product, and starts the same flow", () => {
    const answer = lastProductCaptured.productRebindRefused();
    const refusal = answer.body.refusal!;
    expect(refusal.reason).toBe("would_leave_vendor_without_product");
    expect(choicesOf(refusal)).toEqual(["cancel", "cascade"]);
    expect(unavailableOf(refusal).rebind).toContain("'prod_prepaid_beta' is the last product of vendor 'vendor_beta'");
    expect(alsoDeletesOf(refusal)).toEqual([{ kind: "vendor", vendor_id: "vendor_beta" }]);
    const call = {
      op: "delete_product",
      args: { ...DELETE_BETA.args, on_reference: "rebind", rebind_map: { "*": { product_id: "prod_prepaid_alpha" } } },
    };
    const flow = startDeleteFlow(refused(answer, [call]), defaultCatalog)!;
    expect(flow.references.length).toBe(3);
    // The cascade it offers drops the map.
    expect(batchWithChoice(flow, "cascade")[0].args).toEqual({ ...DELETE_BETA.args, on_reference: "cascade" });
  });

  it("offers the cascade, which also deletes the vendor, and says why not the other paths", () => {
    const refusal = lastProductCaptured.productRefused().body.refusal!;
    expect(refusal.reason).toBe("references_remain");
    expect(choicesOf(refusal)).toEqual(["cancel", "cascade"]);
    const reasons = unavailableOf(refusal);
    expect(Object.keys(reasons).sort()).toEqual(["rebind", "remove_dependents"]);
    for (const why of Object.values(reasons)) {
      expect(why).toContain("'prod_prepaid_beta' is the last product of vendor 'vendor_beta'");
    }
    expect(alsoDeletesOf(refusal)).toEqual([{ kind: "vendor", vendor_id: "vendor_beta" }]);
    expect(alsoDeletesOf(refusal).map(describeDeleted)).toEqual(["vendor 'vendor_beta'"]);

    const flow = startDeleteFlow(refused(lastProductCaptured.productRefused(), [DELETE_BETA]), defaultCatalog)!;
    expect(flow.unavailable).toEqual(reasons);
    expect(flow.references.map((r) => r.kind)).toContain("product_link");
    expect(batchWithChoice(flow, "cascade")).toEqual([
      { op: "delete_product", args: { ...DELETE_BETA.args, on_reference: "cascade" } },
    ]);
  });

  it("a path that cannot be used, asked for all the same, starts the same flow", () => {
    const answer = lastProductCaptured.productRemoveDependentsRefused();
    expect(answer.body.refusal!.reason).toBe("would_leave_vendor_without_product");
    const call = { op: "delete_product", args: { ...DELETE_BETA.args, on_reference: "remove_dependents" } };
    const flow = startDeleteFlow(refused(answer, [call]), defaultCatalog)!;
    expect(choicesOf(flow.refusal)).toEqual(["cancel", "cascade"]);
    expect(Object.keys(flow.unavailable).sort()).toEqual(["rebind", "remove_dependents"]);
    expect(flow.references.length).toBeGreaterThan(0);
  });

  it("a last product nothing references starts the flow too, with no reference to list", () => {
    const answer = lastProductCaptured.soloRefused();
    const refusal = answer.body.refusal!;
    expect(refusal.reason).toBe("would_leave_vendor_without_product");
    const batch: OperationCall[] = [
      { op: "clone_vendor", args: {} },
      { op: "delete_product", args: { product_id: "prod_solo", vendor_id: "vendor_solo" } },
    ];
    const state = refused(answer, batch);
    expect(refusedDeleteIndex(state, defaultCatalog)).toBe(1);
    const flow = startDeleteFlow(state, defaultCatalog)!;
    expect(flow.references).toEqual([]);
    expect(alsoDeletesOf(flow.refusal).map(describeDeleted)).toEqual(["vendor 'vendor_solo'"]);
    expect(batchWithChoice(flow, "cascade")[1].args.on_reference).toBe("cascade");
    // The same reason without paths to offer is an ordinary refusal.
    const bare = lastProductCaptured.soloRefused();
    delete bare.body.refusal!.details.choices;
    expect(startDeleteFlow(refused(bare, batch), defaultCatalog)).toBeNull();
  });

  it("is also what the small world answers for the merchants' only product", () => {
    const refusal = deleteCaptured.channelRefused().body.refusal!;
    expect(referencesOf(refusal).map((r) => r.path)).toEqual([CHANNEL_LINK_PATH]);
    expect(choicesOf(refusal)).toEqual(["cancel", "cascade"]);
    expect(alsoDeletesOf(refusal).map(describeDeleted)).toEqual(["vendor 'vendor_merchants_row'"]);
  });

  it("describes what a cascade deletes by kind and id", () => {
    expect(describeDeleted({ kind: "product", vendor_id: "v", product_id: "p" })).toBe("product 'v/p'");
    expect(describeDeleted({ kind: "fee_sequence", pipeline_profile_id: "prof", sequence_id: "s" })).toBe(
      "fee sequence 'prof/s'",
    );
    expect(alsoDeletesOf(deleteCaptured.calendarRefused().body.refusal).map(describeDeleted)).toEqual([
      "region 'region_home'",
    ]);
    expect(alsoDeletesOf(null)).toEqual([]);
    expect(alsoDeletesOf(deleteCaptured.productRefused().body.refusal)).toEqual([]);
  });
});

describe("delete_pop (criterion 30)", () => {
  it("offers no rebind: not in the catalog entry, not in the refusal", () => {
    expect(offeredPaths(defaultCatalog, "delete_pop")).toEqual(["refuse", "remove_dependents", "cascade"]);
    expect(offeredPaths(defaultCatalog, "delete_product")).toEqual([
      "refuse",
      "rebind",
      "remove_dependents",
      "cascade",
    ]);
    expect(offeredPaths(defaultCatalog, "no_such_operation")).toBeNull();
    expect(offeredPaths(null, "delete_pop")).toBeNull();

    const answer = lastProductCaptured.popRefused();
    expect(choicesOf(answer.body.refusal)).toEqual(["cancel", "remove_dependents", "cascade"]);
    // Not a path that cannot be used: no path at all.
    expect(unavailableOf(answer.body.refusal)).toEqual({});
    const flow = startDeleteFlow(refused(answer, [DELETE_POP]), defaultCatalog)!;
    expect(flow.offered).toEqual(["refuse", "remove_dependents", "cascade"]);
    expect(flow.references.map((r) => r.kind)).toEqual(["deposit_opening_holder"]);
  });

  it("a call that asks for it is an ordinary refusal with its own reason", () => {
    const answer = lastProductCaptured.popRebindRefused();
    expect(answer.body.refusal!.reason).toBe("rebind_not_offered");
    expect(answer.body.refusal!.message).toContain("remove_dependents removes the Pop's opening row");
    const call = { op: "delete_pop", args: { pop_id: "pop_main", on_reference: "rebind" } };
    expect(startDeleteFlow(refused(answer, [call]), defaultCatalog)).toBeNull();
  });
});

/* Spec 97 §Delete and catalog contract §8.1: `clear_product_claim` refuses
 * with the details of a guided delete. It takes two paths of its own; the
 * refusal says why the two others are none of its own. */
describe("clear_product_claim: a guided delete with two paths", () => {
  it("starts a flow that offers remove dependents and carries the reasons of the paths it has not", () => {
    const answer = lastProductCaptured.claimRefused();
    const refusal = answer.body.refusal!;
    expect(refusal.reason).toBe("references_remain");
    expect(offeredPaths(defaultCatalog, "clear_product_claim")).toEqual(["refuse", "remove_dependents"]);
    const flow = startDeleteFlow(refused(answer, [CLEAR_CLAIM]), defaultCatalog)!;
    expect(flow.offered).toEqual(["refuse", "remove_dependents"]);
    expect(choicesOf(refusal)).toEqual(["cancel", "remove_dependents"]);
    expect(Object.keys(flow.unavailable).sort()).toEqual(["cascade", "rebind"]);
    expect(flow.unavailable.rebind).toContain("set_settlement_claim_ref");
    expect(flow.unavailable.cascade).toContain("nothing more for a cascade to delete");
    expect(flow.references.map((r) => r.kind)).toEqual(["settlement_claim_ref", "deposit_opening"]);
    // The operation publishes no rebind_map: there is no shape to build one from.
    expect(rebindShape(defaultCatalog, "clear_product_claim")).toBeNull();
    expect(batchWithChoice(flow, "remove_dependents")).toEqual([
      { op: "clear_product_claim", args: { ...CLEAR_CLAIM.args, on_reference: "remove_dependents" } },
    ]);
  });
});

/* The rebind targets: the catalog entry of the delete publishes the closed
 * shape of `rebind_map`, `helpers.references` the entries of the draft, and
 * the lookup is the one of the generated forms. */
describe("rebind targets, from the catalog", () => {
  const index = catalog.helpers.references!;
  const productRefusal = deleteCaptured.productRefused().body.refusal!;
  const linkRef = referencesOf(productRefusal)[0];
  const deleted = productRefusal.details.target as Record<string, unknown>;
  const shape = rebindShape(catalog, "delete_product")!;

  it("reads the closed shape of rebind_map from the catalog entry of the delete", () => {
    const entry = catalog.operations.find((e) => e.name === "delete_product")!;
    const schema = entry.arguments.properties.rebind_map;
    expect(schema["x-when"]).toEqual({ on_reference: ["rebind"] });
    expect(Object.keys(schema.properties ?? {})).toEqual([ALL_REFERENCES]);
    expect(shape.arguments).toBe(entry.arguments.properties);
    expect(shape.each).toBe(schema.additionalProperties);
    expect(shape.all).toBe(schema.properties!["*"]);
    for (const group of [shape.each, shape.all]) {
      expect(group.additionalProperties).toBe(false);
      expect(Object.keys(group.properties ?? {}).sort()).toEqual(["product_id", "vendor_id"]);
    }
    // No catalog, an unknown operation, or one that takes no rebind: no shape.
    expect(rebindShape(null, "delete_product")).toBeNull();
    expect(rebindShape(catalog, "no_such_operation")).toBeNull();
    expect(rebindShape(catalog, "delete_pop")).toBeNull();
    expect(rebindShape(catalog, "create_product")).toBeNull();
  });

  it("finds the field of the group a reference is rebound through by the kind it names", () => {
    const field = rebindField(shape.each, linkRef.targetKind)!;
    expect(field.name).toBe("product_id");
    expect(field.mark.kind).toBe("product");
    // A chosen product fills the vendor part of the same group.
    expect(field.fills).toEqual({ vendor: "vendor_id" });
    expect(rebindField(shape.each, "calendar")).toBeNull();
    expect(rebindField(shape.each, null)).toBeNull();

    // A group of several kinds: each kind of reference has its own field.
    const vendorShape = rebindShape(catalog, "delete_vendor")!;
    expect(rebindField(vendorShape.each, "product")!.name).toBe("product_id");
    const vendorField = rebindField(vendorShape.each, "vendor")!;
    expect(vendorField.name).toBe("vendor_id");
    expect(vendorField.fills).toEqual({});
    const profileShape = rebindShape(defaultCatalog, "delete_profile")!;
    expect(
      ["profile", "intent", "demand"].map((kind) => rebindField(profileShape.each, kind)!.name),
    ).toEqual(["pipeline_profile_id", "intent_id", "settlement_demand_id"]);
  });

  it("offers the other products of the draft, as the forms' picker lists them, without the one deleted", () => {
    const field = rebindField(shape.each, "product")!;
    const offered = rebindOptions(index, shape, shape.each, field, DELETE_PRODUCT.args, [linkRef.target], deleted);
    expect(offered.map((o) => o.id)).toEqual(["prod_prepaid_alpha", "prod_travel_alpha", "prod_card_acceptance"]);
    // Each says what tells it apart: its vendor and its class.
    expect(offered[0].detail).toContain("vendor_alpha");
    expect(offered[0].detail).toContain("RetailPayment-Card-Prepaid");
    expect(offered[2].detail).toContain("SinkChannelProduct");
    // Every entry of the index for that kind but the product being deleted.
    expect(index.product.map((e) => e.id).filter((id) => id !== "prod_gift_alpha")).toEqual(
      offered.map((o) => o.id),
    );
    // No index: nothing to offer, and the picker is a text field.
    expect(rebindOptions(null, shape, shape.each, field, DELETE_PRODUCT.args, [linkRef.target], deleted)).toEqual([]);
  });

  it("leaves out what goes with a deleted vendor: its other products", () => {
    const refusal = deleteCaptured.vendorRefused().body.refusal!;
    const refs = referencesOf(refusal);
    expect(refs.map((r) => r.path)).toEqual([PREPAID_LINK_PATH, GIFT_LINK_PATH]);
    const vendorShape = rebindShape(catalog, "delete_vendor")!;
    const field = rebindField(vendorShape.each, "product")!;
    const offered = rebindOptions(
      index,
      vendorShape,
      vendorShape.each,
      field,
      { vendor_id: "vendor_alpha" },
      [refs[0].target],
      refusal.details.target as Record<string, unknown>,
    );
    expect(offered.map((o) => o.id)).toEqual(["prod_card_acceptance"]);
    // A reference to the vendor itself: the other vendors.
    const vendorField = rebindField(vendorShape.each, "vendor")!;
    expect(
      rebindOptions(index, vendorShape, vendorShape.each, vendorField, { vendor_id: "vendor_alpha" }, [
        { vendor_id: "vendor_alpha" },
      ]).map((o) => o.id),
    ).toEqual(["vendor_merchants_row"]);
  });

  it("narrows by the arguments of the delete: a ledger is rebound inside its profile", () => {
    const refusal = lastProductCaptured.ledgerRefused().body.refusal!;
    const refs = referencesOf(refusal);
    const ledgerShape = rebindShape(defaultCatalog, "delete_ledger")!;
    const field = rebindField(ledgerShape.each, refs[0].targetKind)!;
    expect(field.name).toBe("ledger_ref");
    // The scope names an argument of the operation, not a field of the group.
    expect(field.mark.profile).toBe("pipeline_profile_id");
    expect(field.fills).toEqual({});
    const offered = rebindOptions(
      defaultCatalog.helpers.references,
      ledgerShape,
      ledgerShape.each,
      field,
      DELETE_LEDGER.args,
      refs.map((r) => r.target),
      refusal.details.target as Record<string, unknown>,
    );
    const inProfile = defaultCatalog.helpers
      .references!.ledger.filter((e) => e.profile === DELETE_LEDGER.args.pipeline_profile_id)
      .map((e) => e.id);
    expect(inProfile).toContain("customer_funds");
    expect(offered.map((o) => o.id)).toEqual(inProfile.filter((id) => id !== "customer_funds"));
    expect(offered.length).toBeGreaterThan(0);
  });

  it("leaves out what goes with a deleted profile: its own intents and demands", () => {
    const refusal = lastProductCaptured.profileRefused().body.refusal!;
    const refs = referencesOf(refusal);
    const gone = refusal.details.target as Record<string, unknown>;
    const profileShape = rebindShape(defaultCatalog, "delete_profile")!;
    const references = defaultCatalog.helpers.references!;
    const offeredFor = (kind: string) => {
      const field = rebindField(profileShape.each, kind)!;
      const current = refs.filter((r) => r.targetKind === kind).map((r) => r.target);
      return rebindOptions(references, profileShape, profileShape.each, field, DELETE_ISSUER_PROFILE.args, current, gone).map(
        (o) => o.id,
      );
    };
    const own = (kind: string) =>
      references[kind].filter((e) => e.profile === "prepaid_card_pipeline").map((e) => e.id);
    expect(own("intent").length).toBeGreaterThan(0);
    expect(own("demand").length).toBeGreaterThan(0);
    for (const id of own("intent")) expect(offeredFor("intent")).not.toContain(id);
    for (const id of own("demand")) expect(offeredFor("demand")).not.toContain(id);
    expect(offeredFor("intent")).toContain("Load");
    expect(offeredFor("demand")).toContain("sd_load_pop_to_rail");
    expect(offeredFor("profile")).not.toContain("prepaid_card_pipeline");
    expect(offeredFor("profile")).toContain("funding_rail_pipeline");
  });

  it("a chosen entry gives the id and what it fills; a typed id is sent under its field alone", () => {
    const field = rebindField(shape.each, "product")!;
    const [prepaid] = rebindOptions(index, shape, shape.each, field, DELETE_PRODUCT.args, [linkRef.target], deleted);
    expect(rebindTarget(field, prepaid.id, prepaid)).toEqual({
      product_id: "prod_prepaid_alpha",
      vendor_id: "vendor_alpha",
    });
    expect(rebindTarget(field, " prod_missing ", null)).toEqual({ product_id: "prod_missing" });
    // Text typed after a pick is no longer that entry.
    expect(rebindTarget(field, "prod_prepaid_alpha_2", prepaid)).toEqual({ product_id: "prod_prepaid_alpha_2" });
    expect(rebindTarget(field, "   ", null)).toBeNull();
  });

  it("builds the closed map: `*` for all, then one entry per reference that has its own", () => {
    const travel = { product_id: "prod_travel_alpha", vendor_id: "vendor_alpha" };
    expect(buildRebindMap({}, {})).toEqual({});
    expect(buildRebindMap({}, { [GIFT_LINK_PATH]: travel, [PREPAID_LINK_PATH]: null })).toEqual({
      [GIFT_LINK_PATH]: travel,
    });
    expect(buildRebindMap(travel, { [GIFT_LINK_PATH]: undefined })).toEqual({ "*": travel });
    expect(Object.keys(buildRebindMap(travel, { [GIFT_LINK_PATH]: { product_id: "p" } }))).toEqual([
      "*",
      GIFT_LINK_PATH,
    ]);
    // Every value is a closed group of the catalog's fields: never a bare id.
    const allowed = Object.keys(shape.each.properties ?? {});
    for (const target of Object.values(buildRebindMap(travel, { [GIFT_LINK_PATH]: travel }))) {
      expect(typeof target).toBe("object");
      for (const key of Object.keys(target)) expect(allowed).toContain(key);
    }
  });

  it("the targets chosen for all go under `*` where the kinds of reference share no field of the target", () => {
    // A profile, an intent and a demand are three fields that fill nothing of
    // one another: one `*` carries a target for each kind.
    const profileShape = rebindShape(lastProductCaptured.catalog().body, "delete_profile")!;
    const fields = ["profile", "intent", "demand"].map((kind) => rebindField(profileShape.all, kind)!);
    expect(shareOneTarget(fields)).toBe(true);
    const entries: RebindEntry[] = [
      { path: "a.profile", field: "pipeline_profile_id", target: null },
      { path: "b.intent", field: "intent_id", target: null },
      { path: "c.demand", field: "settlement_demand_id", target: { settlement_demand_id: "sd" } },
    ];
    expect(rebindMapOf(entries, [], fields)).toEqual({ "c.demand": { settlement_demand_id: "sd" } });
    expect(
      rebindMapOf(
        entries,
        [
          { field: "pipeline_profile_id", target: { pipeline_profile_id: "p" } },
          { field: "intent_id", target: { intent_id: "Load" } },
        ],
        fields,
      ),
    ).toEqual({
      "*": { pipeline_profile_id: "p", intent_id: "Load" },
      "c.demand": { settlement_demand_id: "sd" },
    });
    // References of one kind alone share `*` too, with what the entry fills.
    const product = rebindField(shape.all, "product")!;
    expect(shareOneTarget([product])).toBe(true);
    const travel = { product_id: "prod_travel_alpha", vendor_id: "vendor_alpha" };
    expect(
      rebindMapOf(
        [
          { path: GIFT_LINK_PATH, field: "product_id", target: null },
          { path: PREPAID_LINK_PATH, field: "product_id", target: null },
        ],
        [{ field: "product_id", target: travel }],
        [product],
      ),
    ).toEqual({ "*": travel });
  });

  it("where a chosen product fills the field the vendor references take, each reference gets the target of its own kind by its path", () => {
    // delete_vendor: a reference to a product of the vendor takes `product_id`
    // (the chosen entry fills `vendor_id` with its vendor), a role that names
    // the vendor takes `vendor_id`. One `*` would give one kind the other's
    // vendor, so there is none.
    const vendorShape = rebindShape(lastProductCaptured.catalog().body, "delete_vendor")!;
    const product = rebindField(vendorShape.all, "product")!;
    const vendor = rebindField(vendorShape.all, "vendor")!;
    expect([product.name, vendor.name]).toEqual(["product_id", "vendor_id"]);
    expect(Object.values(product.fills)).toEqual(["vendor_id"]);
    const fields = [product, vendor];
    expect(shareOneTarget(fields)).toBe(false);
    expect(shareOneTarget([vendor, product])).toBe(false);

    const entries: RebindEntry[] = [
      { path: "p1.product", field: "product_id", target: null },
      { path: "p2.product", field: "product_id", target: null },
      { path: "v1.agent_id", field: "vendor_id", target: null },
      { path: "v2.agent_id", field: "vendor_id", target: null },
    ];
    const chosenProduct: RebindPart = {
      field: "product_id",
      target: { product_id: "prod", vendor_id: "vendor_of_prod" },
    };
    const chosenVendor: RebindPart = { field: "vendor_id", target: { vendor_id: "vendor_chosen" } };
    // Both chosen, in either order: the product keeps its own vendor.
    for (const parts of [
      [chosenProduct, chosenVendor],
      [chosenVendor, chosenProduct],
    ]) {
      expect(rebindMapOf(entries, parts, fields)).toEqual({
        "p1.product": { product_id: "prod", vendor_id: "vendor_of_prod" },
        "p2.product": { product_id: "prod", vendor_id: "vendor_of_prod" },
        "v1.agent_id": { vendor_id: "vendor_chosen" },
        "v2.agent_id": { vendor_id: "vendor_chosen" },
      });
    }
    // Only the product chosen: the vendor references have no target, and the
    // vendor of the product is not one for them.
    expect(rebindMapOf(entries, [chosenProduct], fields)).toEqual({
      "p1.product": { product_id: "prod", vendor_id: "vendor_of_prod" },
      "p2.product": { product_id: "prod", vendor_id: "vendor_of_prod" },
    });
    // A product id typed by hand carries no vendor, and takes none from the
    // vendor chosen for the vendor references.
    expect(
      rebindMapOf(entries, [{ field: "product_id", target: { product_id: "typed" } }, chosenVendor], fields),
    ).toEqual({
      "p1.product": { product_id: "typed" },
      "p2.product": { product_id: "typed" },
      "v1.agent_id": { vendor_id: "vendor_chosen" },
      "v2.agent_id": { vendor_id: "vendor_chosen" },
    });
    // A reference with a target of its own keeps it.
    const own = entries.map((entry) =>
      entry.path === "v2.agent_id" ? { ...entry, target: { vendor_id: "vendor_own" } } : entry,
    );
    expect(rebindMapOf(own, [chosenVendor], fields)).toEqual({
      "v1.agent_id": { vendor_id: "vendor_chosen" },
      "v2.agent_id": { vendor_id: "vendor_own" },
    });
    expect(Object.keys(rebindMapOf(own, [chosenProduct, chosenVendor], fields))).not.toContain(ALL_REFERENCES);
  });
});
