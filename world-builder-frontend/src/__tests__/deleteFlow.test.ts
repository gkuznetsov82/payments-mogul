/* The guided delete as the page follows it (spec 97 §Delete, ADR-0012
 * decisions 22, 27 and 29): what a refusal lists, which paths it says can be
 * used and why the others cannot, how a chosen path is turned into the batch
 * that is previewed, how a refused path keeps the flow open, and the rebind
 * targets the open draft offers.
 */

import { describe, expect, it } from "vitest";

import type { PreviewState } from "../hooks/useEditorSession";
import {
  alsoDeletesOf,
  batchWithChoice,
  choicesOf,
  commonCandidates,
  continueDeleteFlow,
  describeDeleted,
  offeredPaths,
  isRebindTarget,
  parseRebindMap,
  rebindCandidates,
  rebindMapText,
  referencesOf,
  refusedDeleteIndex,
  resolveDeleteFlow,
  startDeleteFlow,
  targetKey,
  unavailableOf,
  type DeleteReference,
} from "../lib/deleteFlow";
import type { OperationCall, PreviewBody, RefusalBody } from "../lib/editorTypes";
import {
  BATCH_OF_TWO,
  CHANNEL_LINK_PATH,
  deleteCaptured,
  GIFT_LINK_PATH,
  LAST_PRODUCT_THEN_ANOTHER,
} from "./deleteHarness";
import type { Captured } from "./editorHarness";
import {
  BETA_SECOND_PRODUCT,
  DELETE_BETA,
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
const doc = deleteCaptured.open().body.document.parsed;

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
  const defaultCatalog = lastProductCaptured.catalog().body;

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
  const defaultCatalog = lastProductCaptured.catalog().body;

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

describe("rebind targets offered from the open draft", () => {
  const linkRef = referencesOf(deleteCaptured.productRefused().body.refusal)[0];
  const deleted = deleteCaptured.productRefused().body.refusal!.details.target as Record<string, unknown>;

  it("offers the other products, those of the replaced product's class first", () => {
    const candidates = rebindCandidates(doc, linkRef, deleted);
    expect(candidates.map((c) => c.target)).toEqual([
      { vendor_id: "vendor_alpha", product_id: "prod_prepaid_alpha" },
      { vendor_id: "vendor_alpha", product_id: "prod_travel_alpha" },
      { vendor_id: "vendor_merchants_row", product_id: "prod_card_acceptance" },
    ]);
    expect(candidates.map((c) => c.group)).toEqual([
      "same class (RetailPayment-Card-Prepaid)",
      "same class (RetailPayment-Card-Prepaid)",
      "other classes",
    ]);
    expect(candidates[0].label).toBe("vendor_alpha/prod_prepaid_alpha (RetailPayment-Card-Prepaid)");
    // The product being deleted is not a target.
    expect(candidates.map((c) => targetKey(c.target))).not.toContain(targetKey(linkRef.target));
  });

  it("puts the other custodians first for a custodian reference, whatever they are called", () => {
    const world = {
      world: {
        vendor_agents: [
          {
            vendor_id: "v_bank_a",
            products: [{ product_id: "deposits_a", product_class: "CustodianProduct" }],
          },
          {
            vendor_id: "v_issuer",
            products: [{ product_id: "card", product_class: "RetailPayment-Card-Prepaid" }],
          },
          {
            vendor_id: "v_bank_b",
            products: [{ product_id: "deposits_b", product_class: "CustodianProduct" }],
          },
        ],
      },
    };
    const ref: DeleteReference = {
      path: "world.pops[p].own_funds.custodian_product",
      kind: "pop_custodian",
      description: null,
      owner: { kind: "pop", id: "p" },
      targetKind: "product",
      target: { vendor_id: "v_bank_a", product_id: "deposits_a" },
      current: "v_bank_a/deposits_a",
    };
    const candidates = rebindCandidates(world, ref, { kind: "product", ...ref.target });
    expect(candidates.map((c) => [c.target, c.group])).toEqual([
      [{ vendor_id: "v_bank_b", product_id: "deposits_b" }, "same class (CustodianProduct)"],
      [{ vendor_id: "v_issuer", product_id: "card" }, "other classes"],
    ]);
    // A deleted vendor takes its products with it: none of them is offered.
    const whenVendorGoes = rebindCandidates(world, ref, { kind: "vendor", vendor_id: "v_bank_b" });
    expect(whenVendorGoes.map((c) => c.target.product_id)).toEqual(["card"]);
  });

  it("offers the other ids of the same kind for a single-id target", () => {
    const calendarRef = referencesOf(deleteCaptured.calendarRefused().body.refusal)[0];
    const two = { ...(doc as Record<string, unknown>), calendars: [{ calendar_id: "cal_main" }, { calendar_id: "cal_other" }] };
    expect(rebindCandidates(two, calendarRef)).toEqual([
      { label: "cal_other", target: { calendar_id: "cal_other" }, group: null },
    ]);
    // The draft has only the calendar being deleted: nothing to offer.
    expect(rebindCandidates(doc, calendarRef)).toEqual([]);

    const vendorRef: DeleteReference = {
      path: "world.pops[pop_main].channel_links[vendor_merchants_row/prod_card_acceptance].vendor_id",
      kind: "channel_link",
      description: null,
      owner: null,
      targetKind: "vendor",
      target: { vendor_id: "vendor_merchants_row" },
      current: "vendor_merchants_row",
    };
    expect(rebindCandidates(doc, vendorRef).map((c) => c.target)).toEqual([{ vendor_id: "vendor_alpha" }]);
  });

  it("looks for a ref of a profile inside that profile", () => {
    const withProfiles = {
      pipeline: {
        pipeline_profiles: [
          {
            pipeline_profile_id: "profile_a",
            ledger_construction: [{ ledger_ref: "ledger_one" }, { ledger_ref: "ledger_two" }],
            posting_rules: [{ source_ledger_ref: "ledger_one", destination_ledger_ref: "ledger_two" }],
          },
          { pipeline_profile_id: "profile_b", ledger_construction: [{ ledger_ref: "ledger_elsewhere" }] },
        ],
      },
    };
    const ref: DeleteReference = {
      path: "pipeline.pipeline_profiles[profile_a].posting_rules[0].source_ledger_ref",
      kind: "posting_rule_ledger",
      description: null,
      owner: null,
      targetKind: "ledger",
      target: { pipeline_profile_id: "profile_a", ledger_ref: "ledger_one" },
      current: "ledger_one",
    };
    expect(rebindCandidates(withProfiles, ref).map((c) => c.target)).toEqual([{ ledger_ref: "ledger_two" }]);
    expect(rebindCandidates(null, ref)).toEqual([]);
    expect(rebindCandidates(withProfiles, { ...ref, target: null })).toEqual([]);
  });

  it("keeps for all references only the targets every one of them can take", () => {
    const a = [
      { label: "x", target: { vendor_id: "v", product_id: "x" }, group: null },
      { label: "y", target: { vendor_id: "v", product_id: "y" }, group: null },
    ];
    const b = [{ label: "y", target: { product_id: "y", vendor_id: "v" }, group: null }];
    expect(commonCandidates([a, b]).map((c) => c.label)).toEqual(["y"]);
    expect(commonCandidates([a, []])).toEqual([]);
    expect(commonCandidates([])).toEqual([]);
  });

  it("reads and writes the rebind map as JSON text", () => {
    expect(rebindMapText({})).toBe("");
    const map = { "*": { calendar_id: "cal_other" } };
    expect(parseRebindMap(rebindMapText(map))).toEqual({ map, error: null });
    expect(parseRebindMap("  ")).toEqual({ map: {}, error: null });
    expect(parseRebindMap("[1]").error).toContain("JSON object");
    expect(parseRebindMap("{oops").error).toContain("not valid JSON");
  });

  it("a target is the group the catalog declares: an object of ids, never a bare id", () => {
    expect(isRebindTarget({ product_id: "p", vendor_id: "v" })).toBe(true);
    expect(isRebindTarget({ ledger_ref: "l" })).toBe(true);
    for (const not of ["prod_other", null, 7, [], {}, { product_id: 7 }, { product_id: { id: "p" } }]) {
      expect(isRebindTarget(not)).toBe(false);
    }
    const bare = parseRebindMap('{"*": "prod_other"}');
    expect(bare.map).toBeNull();
    expect(bare.error).toContain("the target of *");
    expect(bare.error).toContain("a bare id is not a target");
    const mixed = parseRebindMap(JSON.stringify({ "*": { product_id: "p" }, [GIFT_LINK_PATH]: "p" }));
    expect(mixed.error).toContain(GIFT_LINK_PATH);
    // Every candidate the draft offers has that shape, and so matches the
    // `rebind_map` schema of the catalog entry: a closed group of the same keys.
    const entry = catalog.operations.find((e) => e.name === "delete_product")!;
    const schema = entry.arguments.properties.rebind_map as unknown as {
      properties: Record<string, { properties: Record<string, unknown>; additionalProperties: boolean }>;
      additionalProperties: { properties: Record<string, unknown>; additionalProperties: boolean };
      "x-when": Record<string, unknown>;
    };
    expect(schema["x-when"]).toEqual({ on_reference: ["rebind"] });
    expect(Object.keys(schema.properties)).toEqual(["*"]);
    for (const group of [schema.properties["*"], schema.additionalProperties]) {
      expect(group.additionalProperties).toBe(false);
      expect(Object.keys(group.properties).sort()).toEqual(["product_id", "vendor_id"]);
    }
    const reference = referencesOf(deleteCaptured.productRefused().body.refusal)[0];
    const candidates = rebindCandidates(doc, reference);
    expect(candidates.length).toBeGreaterThan(0);
    for (const candidate of candidates) {
      expect(isRebindTarget(candidate.target)).toBe(true);
      expect(Object.keys(candidate.target).sort()).toEqual(["product_id", "vendor_id"]);
    }
  });
});
