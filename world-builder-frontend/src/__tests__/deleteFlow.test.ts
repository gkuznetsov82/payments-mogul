/* The guided delete as the page follows it (spec 97 §Delete, ADR-0012
 * decision 22): what a refusal lists, how a chosen path is turned into the
 * batch that is previewed, how a refused path keeps the flow open, and the
 * rebind targets the open draft offers.
 */

import { describe, expect, it } from "vitest";

import type { PreviewState } from "../hooks/useEditorSession";
import {
  batchWithChoice,
  choicesOf,
  commonCandidates,
  continueDeleteFlow,
  parseRebindMap,
  rebindCandidates,
  rebindMapText,
  referencesOf,
  refusedDeleteIndex,
  resolveDeleteFlow,
  startDeleteFlow,
  targetKey,
  type DeleteReference,
} from "../lib/deleteFlow";
import type { OperationCall, PreviewBody, RefusalBody } from "../lib/editorTypes";
import { deleteCaptured, GIFT_LINK_PATH } from "./deleteHarness";
import type { Captured } from "./editorHarness";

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
    expect(flow.blocked).toEqual([]);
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
    const choice = { onReference: "rebind" as const, rebindMap: { "*": "prod_missing" } };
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

  it("remembers a path the service says cannot settle the references", () => {
    const call: OperationCall = { op: "delete_calendar", args: { calendar_id: "cal_main" } };
    const start = startDeleteFlow(refused(deleteCaptured.calendarRefused(), [call]), catalog)!;
    const choice = { onReference: "remove_dependents" as const };
    const answer = refused(
      deleteCaptured.calendarRemoveDependentsBlocked(),
      batchWithChoice(start, "remove_dependents"),
    );
    const next = continueDeleteFlow(start, choice, answer)!;
    expect(next.blocked).toEqual(["remove_dependents"]);
    expect(next.attempt!.reason).toBe("references_remain");
    expect(next.attempt!.message).toContain("cannot settle 1 reference(s)");
    expect(next.references).toHaveLength(1);
    // Typed with that path in the first place, the flow starts with it blocked.
    expect(startDeleteFlow(answer, catalog)!.blocked).toEqual(["remove_dependents"]);
  });

  it("resolves the flow of the preview the page shows", () => {
    const first = flow.shown;
    expect(resolveDeleteFlow(null, null, first, catalog)).toMatchObject({ index: 0, attempt: null });
    expect(resolveDeleteFlow(flow, null, first, catalog)).toBe(flow);

    const operations = batchWithChoice(flow, "rebind", { "*": "prod_missing" });
    const pending = { operations, onReference: "rebind" as const, rebindMap: { "*": "prod_missing" } };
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
});
