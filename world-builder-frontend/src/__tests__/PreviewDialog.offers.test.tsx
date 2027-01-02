/* Optional changes, withheld fixes and the operation of a note, in the
 * preview dialog (ADR-0012 decisions 34 and 38; spec 97 §Companion fixes:
 * "The preview offers an operation that adds `Load-Funding` to that fee. The
 * fee is unchanged unless the author accepts", "When a fix is withheld ... the
 * preview says that no fix is offered and names that reason", "A preview note
 * carries `kind`, `message`, and `operation`"; criteria 33 and 38 as far as
 * the page goes).
 *
 * Most preview bodies are written by hand, in the shapes the service answers
 * with (the last block renders the service's own answers, captured by
 * fixtures/capture_preview_findings.py on the shipped default world): every entry of `companion_fixes[]` is `{fix_id, kind, code, text,
 * operations}` (`kind: "offer"` has `code: null`), `withheld_fixes[]` holds
 * `{code, reason, text}`, and a note carries `kind`, `message`, `operation`
 * and `from_kit`. No id here is one of a shipped world.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { PreviewDialog, type PreviewDialogProps } from "../components/PreviewDialog";
import type { PreviewState } from "../hooks/useEditorSession";
import type {
  CompanionOffer,
  CompanionRepair,
  OperationCall,
  PreviewBody,
  PreviewNote,
  WithheldFix,
} from "../lib/editorTypes";
import { companionEntryName, formatValue, previewFindingCounts } from "../lib/editorFormat";
import type { Diagnostic } from "../lib/types";
import { findings } from "./previewFindingsHarness";

type Proposed = Extract<PreviewState, { kind: "proposed" }>;

const BANK: OperationCall = {
  op: "kit_bank_pop",
  args: { pop_id: "pop_city", custodian_product: { product_id: "bank_accounts" }, cash_share: 0.4 },
};

/** The offer of decision 34 for one fee of a rail profile: `update_fee` with
 *  the fee's triggers plus `Load-Funding`. */
function offerFor(profile: string, fee: string, triggers: string[]): CompanionOffer {
  return {
    fix_id: `load_funding_trigger:${profile}/${fee}`,
    kind: "offer",
    code: null,
    text:
      `Fee '${fee}' of rail profile '${profile}' triggers on ${triggers.join(", ")} and not on ` +
      "Load-Funding: it does not accrue on a banked load until Load-Funding is added to its triggers.",
    operations: [
      {
        op: "update_fee",
        args: { pipeline_profile_id: profile, fee_id: fee, trigger_ids: [...triggers, "Load-Funding"] },
      },
    ],
  };
}

const OFFER = offerFor("rail_pipeline", "fee_rail_topup", ["Load"]);
const SECOND_OFFER = offerFor("rail_pipeline", "fee_rail_weekend", ["Load", "Withdraw"]);

const REPAIR: CompanionRepair = {
  fix_id: "E_POP_SETTLEMENT_INVALID:load_payer",
  kind: "fix",
  code: "E_POP_SETTLEMENT_INVALID",
  text: "A Pop binds a custodian: the debtor of sd_load_pop_to_rail of profile 'rail_pipeline' becomes load_payer.",
  operations: [
    {
      op: "set_demand_parties",
      args: { pipeline_profile_id: "rail_pipeline", settlement_demand_id: "sd_load_pop_to_rail", debtor_role: "load_payer" },
    },
    {
      op: "update_demand",
      args: { pipeline_profile_id: "rail_pipeline", settlement_demand_id: "sd_load_pop_to_rail", trigger_ids: ["Load", "Load-Funding"] },
    },
  ],
};

const WITHHELD: WithheldFix = {
  code: "E_INVOICE_PARTY_PRODUCT_MISSING",
  reason: "would_add_product_to_settlement_chain",
  text:
    "No fix is offered for fee 'fee_card_service' payer_role of profile 'card_pipeline': the role a " +
    "fix would bind on an instrument would name a product that instrument does not name yet, so the " +
    "new role would add that product to the settlement chain of the instrument.",
};

const error = (code: string, message: string): Diagnostic => ({ code, message, path: null, severity: "error" });

/** A preview body as the service answers it, with the findings a test gives. */
function bodyWith(extra: Partial<PreviewBody> = {}): PreviewBody {
  const errors = extra.validation?.errors ?? [];
  return {
    ok: true,
    session_id: "sess_1",
    preview_id: "prev_1",
    base_revision: 3,
    origin: "ui",
    operations: [BANK],
    expanded_operations: [{ ...BANK, from_kit: null }],
    money_facts: [],
    notes: [],
    removed: [],
    rebound: [],
    route_mismatches: [],
    companion_fixes: [],
    withheld_fixes: [],
    document: { yaml_text: "", parses: true, parsed: {} },
    valid: errors.length === 0,
    validation: { valid: errors.length === 0, errors, warnings: [], schema_version: null, pipeline_schema_version: null },
    analysis: { valid: true, errors: [], warnings: [], graph: { nodes: [], edges: [] }, unresolved_refs: [] },
    diff: [{ path: "world.pops[pop_city].own_funds.custodian_product", change: "added", before: null, after: { product_id: "bank_accounts" } }],
    graph_diff: { nodes_added: [], nodes_removed: [], nodes_changed: [], edges_added: [], edges_removed: [] },
    ...extra,
  };
}

const invalid = (...codes: string[]): Pick<PreviewBody, "valid" | "validation"> => ({
  valid: false,
  validation: {
    valid: false,
    errors: codes.map((code) => error(code, `${code} as the loader words it`)),
    warnings: [],
    schema_version: null,
    pipeline_schema_version: null,
  },
});

function proposed(body: PreviewBody, extra: Partial<Proposed> = {}): PreviewState {
  return { kind: "proposed", operations: body.operations, body, stale: null, error: null, ...extra };
}

function setup(preview: PreviewState, props: Partial<PreviewDialogProps> = {}) {
  const handlers = {
    onConfirm: vi.fn(),
    onCancel: vi.fn(),
    onPreviewAgain: vi.fn(),
    onAcceptFix: vi.fn(),
  };
  const user = userEvent.setup();
  const view = render(<PreviewDialog preview={preview} {...handlers} {...props} />);
  return { ...handlers, user, view };
}

const text = (el: Element) => (el.textContent ?? "").replace(/\s+/g, " ").trim();

function precedes(first: Element, second: Element): boolean {
  return Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);
}

describe("PreviewDialog: an optional change (an entry of kind `offer`)", () => {
  it("is shown as optional, with its text, its operations and the accept action, and not as a fix", () => {
    const body = bodyWith({ companion_fixes: [OFFER] });
    setup(proposed(body));

    // It is not among the fixes: it repairs no code, and none is shown for it.
    expect(screen.queryByTestId("preview-companion-fixes")).toBeNull();
    expect(screen.queryByTestId("companion-fix")).toBeNull();
    expect(screen.queryByTestId("companion-fix-code")).toBeNull();

    const block = screen.getByTestId("preview-optional-changes");
    expect(block).toHaveAttribute("data-count", "1");
    expect(within(block).getByRole("heading")).toHaveTextContent("Optional change (1)");
    // The wording says what "optional" means here.
    const lead = text(within(block).getByTestId("optional-changes-lead"));
    expect(lead).toContain("Not part of this batch");
    expect(lead).toContain("not needed to confirm it");
    expect(lead).toContain("Nothing is added unless you choose it");
    expect(lead).toContain("what you leave out stays as it is written");
    expect(text(block)).not.toMatch(/repairs|error|null/i);

    const item = within(block).getByTestId("companion-offer");
    expect(item).toHaveAttribute("data-kind", "offer");
    expect(item).toHaveAttribute("data-fix-id", OFFER.fix_id);
    expect(item).not.toHaveAttribute("data-code");
    expect(text(item)).toContain("optional");
    expect(within(item).getByTestId("companion-offer-text")).toHaveTextContent(OFFER.text);
    const listed = within(item).getAllByTestId("companion-offer-operation");
    expect(listed.map((li) => li.getAttribute("data-op"))).toEqual(["update_fee"]);
    expect(text(listed[0])).toBe(`update_fee ${formatValue(OFFER.operations[0].args)}`);
    // The operation names the fee and the trigger it would add.
    expect(text(listed[0])).toContain("fee_rail_topup");
    expect(text(listed[0])).toContain("Load-Funding");

    // One action, worded as a fix's.
    const actions = within(item).getAllByRole("button");
    expect(actions).toHaveLength(1);
    expect(actions[0]).toBe(within(item).getByTestId("companion-offer-accept"));
    expect(actions[0]).toHaveTextContent(/^Add 1 operation to this batch and preview again$/);
    expect(actions[0]).toBeEnabled();
    // Above the operations and the diff, like the other findings.
    expect(precedes(block, screen.getByTestId("preview-operations"))).toBe(true);
    expect(precedes(block, screen.getByTestId("diff-table"))).toBe(true);
  });

  it("is not chosen beforehand: nothing is selected, the batch holds its own operations, and Confirm does not wait for it", async () => {
    const body = bodyWith({ companion_fixes: [OFFER, SECOND_OFFER] });
    const { onConfirm, onAcceptFix, user } = setup(proposed(body));

    const block = screen.getByTestId("preview-optional-changes");
    expect(within(block).getByRole("heading")).toHaveTextContent("Optional changes (2)");
    expect(within(block).getAllByTestId("companion-offer")).toHaveLength(2);
    // No control of the block holds a choice: there is no checkbox or radio,
    // pressed or not, and nothing reads as selected.
    expect(within(block).queryAllByRole("checkbox")).toHaveLength(0);
    expect(within(block).queryAllByRole("radio")).toHaveLength(0);
    expect(block.querySelectorAll('[aria-pressed="true"], [aria-selected="true"], [aria-checked="true"]')).toHaveLength(0);
    // The batch shown is the batch that was previewed.
    const batch = screen.getAllByTestId("preview-operation");
    expect(batch.map((li) => li.getAttribute("data-op"))).toEqual(["kit_bank_pop"]);
    expect(batch[0]).not.toHaveAttribute("data-from-offer");
    expect(screen.queryByTestId("companion-fixes-accepted")).toBeNull();
    expect(onAcceptFix).not.toHaveBeenCalled();

    // The proposal is valid and is confirmed as it is.
    expect(screen.getByTestId("preview-status")).toHaveAttribute("data-valid", "true");
    const confirm = screen.getByTestId("preview-confirm");
    expect(confirm).toBeEnabled();
    expect(confirm).toHaveTextContent(/^Confirm$/);
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onAcceptFix).not.toHaveBeenCalled();
  });

  it("the accept action hands that entry, and only that entry, to the page", async () => {
    const body = bodyWith({ companion_fixes: [OFFER, SECOND_OFFER] });
    const { onAcceptFix, onConfirm, user } = setup(proposed(body));
    const items = screen.getAllByTestId("companion-offer");
    expect(items.map((li) => li.getAttribute("data-fix-id"))).toEqual([OFFER.fix_id, SECOND_OFFER.fix_id]);

    await user.click(within(items[1]).getByTestId("companion-offer-accept"));
    expect(onAcceptFix).toHaveBeenCalledTimes(1);
    expect(onAcceptFix).toHaveBeenCalledWith(SECOND_OFFER);
    // What the page previews again is the batch plus these operations.
    expect(onAcceptFix.mock.calls[0][0].operations).toEqual([
      {
        op: "update_fee",
        args: {
          pipeline_profile_id: "rail_pipeline",
          fee_id: "fee_rail_weekend",
          trigger_ids: ["Load", "Withdraw", "Load-Funding"],
        },
      },
    ]);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("is listed without the action when the page gives no handler, and the action is disabled while busy or stale", () => {
    const body = bodyWith({ companion_fixes: [OFFER] });
    const bare = setup(proposed(body), { onAcceptFix: undefined });
    expect(screen.getByTestId("companion-offer-text")).toBeInTheDocument();
    expect(screen.queryByTestId("companion-offer-accept")).toBeNull();
    bare.view.unmount();

    const busy = setup(proposed(body), { busy: true });
    expect(screen.getByTestId("companion-offer-accept")).toBeDisabled();
    busy.view.unmount();

    setup(proposed(body, { stale: "the draft changed since this preview" }));
    expect(screen.getByTestId("companion-offer-accept")).toBeDisabled();
  });

  it("stands beside a fix of the same preview, each in its own block, and Confirm needs neither", async () => {
    // Banking the first Pop where the rail still names ctx.pop: the debtor
    // fix repairs the loader's error, and the other load fee is an offer.
    const body = bodyWith({ companion_fixes: [REPAIR, OFFER], ...invalid("E_POP_SETTLEMENT_INVALID") });
    const { onAcceptFix, onConfirm, user } = setup(proposed(body));

    const fixes = screen.getByTestId("preview-companion-fixes");
    expect(fixes).toHaveAttribute("data-count", "1");
    const fix = within(fixes).getByTestId("companion-fix");
    expect(fix).toHaveAttribute("data-kind", "fix");
    expect(fix).toHaveAttribute("data-code", REPAIR.code);
    expect(within(fix).getByTestId("companion-fix-code")).toHaveTextContent(REPAIR.code);
    expect(within(fixes).queryByTestId("companion-offer")).toBeNull();

    const offers = screen.getByTestId("preview-optional-changes");
    expect(offers).toHaveAttribute("data-count", "1");
    expect(within(offers).queryByTestId("companion-fix")).toBeNull();
    expect(precedes(fixes, offers)).toBe(true);

    await user.click(within(offers).getByTestId("companion-offer-accept"));
    expect(onAcceptFix).toHaveBeenLastCalledWith(OFFER);
    await user.click(within(fixes).getByTestId("companion-fix-accept"));
    expect(onAcceptFix).toHaveBeenLastCalledWith(REPAIR);
    expect(onAcceptFix).toHaveBeenCalledTimes(2);

    // A draft may be invalid: Confirm is there with neither accepted.
    const confirm = screen.getByTestId("preview-confirm");
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("once accepted, the new preview says the optional change is in the batch and marks its operation", () => {
    // The preview of the batch plus the offer's operation: the service offers
    // nothing more, and the page remembers what the author added.
    const operations = [BANK, ...OFFER.operations];
    const body = bodyWith({
      operations,
      expanded_operations: operations.map((op) => ({ ...op, from_kit: null })),
      companion_fixes: [],
    });
    setup(proposed(body, { operations, acceptedFixes: [OFFER] }));

    expect(screen.queryByTestId("preview-optional-changes")).toBeNull();
    const accepted = screen.getByTestId("companion-offer-accepted");
    expect(accepted).toHaveAttribute("data-fix-id", OFFER.fix_id);
    expect(accepted).not.toHaveAttribute("data-code");
    expect(text(accepted)).toBe(
      "An optional change you chose is part of this batch now (1 operation: update_fee). Nothing is applied until you confirm.",
    );
    expect(text(accepted)).toContain("Nothing is applied until you confirm");
    expect(text(accepted)).not.toMatch(/fix for|null/);
    expect(screen.queryByTestId("companion-fix-accepted")).toBeNull();

    const batch = screen.getAllByTestId("preview-operation");
    expect(batch.map((li) => li.getAttribute("data-op"))).toEqual(["kit_bank_pop", "update_fee"]);
    expect(batch[0]).not.toHaveAttribute("data-from-offer");
    expect(batch[1]).toHaveAttribute("data-from-offer", OFFER.fix_id);
    expect(batch[1]).not.toHaveAttribute("data-from-fix");
    expect(text(batch[1])).toContain("optional change you added");
  });

  it("an accepted fix and an accepted optional change are each named for what they are", () => {
    const operations = [BANK, ...REPAIR.operations, ...OFFER.operations];
    const body = bodyWith({ operations, expanded_operations: operations.map((op) => ({ ...op, from_kit: null })) });
    setup(proposed(body, { operations, acceptedFixes: [REPAIR, OFFER] }));

    expect(screen.getByTestId("companion-fix-accepted")).toHaveAttribute("data-code", REPAIR.code);
    expect(screen.getByTestId("companion-offer-accepted")).toHaveAttribute("data-fix-id", OFFER.fix_id);
    const batch = screen.getAllByTestId("preview-operation");
    expect(batch.map((li) => li.getAttribute("data-from-fix"))).toEqual([null, REPAIR.code, REPAIR.code, null]);
    expect(batch.map((li) => li.getAttribute("data-from-offer"))).toEqual([null, null, null, OFFER.fix_id]);
  });
});

describe("PreviewDialog: a withheld fix", () => {
  it("says that no fix is offered, for which code, and why, and has no action", async () => {
    const body = bodyWith({ withheld_fixes: [WITHHELD], ...invalid(WITHHELD.code) });
    const { onAcceptFix, onConfirm, user } = setup(proposed(body));

    const block = screen.getByTestId("preview-withheld-fixes");
    expect(block).toHaveAttribute("data-count", "1");
    expect(within(block).getByRole("heading")).toHaveTextContent("No fix is offered (1)");
    const item = within(block).getByTestId("withheld-fix");
    expect(item).toHaveAttribute("data-code", WITHHELD.code);
    expect(item).toHaveAttribute("data-reason", "would_add_product_to_settlement_chain");
    expect(text(item)).toContain(`a fix would have repaired ${WITHHELD.code}`);
    expect(within(item).getByTestId("withheld-fix-code")).toHaveTextContent(WITHHELD.code);
    // The why: the service's sentence, and its stable reason.
    expect(within(item).getByTestId("withheld-fix-text")).toHaveTextContent(WITHHELD.text);
    expect(text(within(item).getByTestId("withheld-fix-text"))).toContain("settlement chain");
    expect(within(item).getByTestId("withheld-fix-reason")).toHaveTextContent(WITHHELD.reason);

    // Nothing to accept: no button, no operations, no fix block.
    expect(within(block).queryAllByRole("button")).toHaveLength(0);
    expect(within(block).queryByTestId("companion-fix-accept")).toBeNull();
    expect(within(block).queryByTestId("companion-fix-operations")).toBeNull();
    expect(screen.queryByTestId("preview-companion-fixes")).toBeNull();
    expect(screen.queryByTestId("preview-optional-changes")).toBeNull();
    expect(onAcceptFix).not.toHaveBeenCalled();

    // The error it leaves is the loader's, in the Validation section; the
    // draft may still be confirmed.
    const errors = within(screen.getByTestId("preview-errors")).getAllByTestId("preview-diagnostic");
    expect(errors.map((e) => e.getAttribute("data-code"))).toEqual([WITHHELD.code]);
    expect(precedes(block, screen.getByTestId("preview-operations"))).toBe(true);
    const confirm = screen.getByTestId("preview-confirm");
    expect(confirm).toBeEnabled();
    expect(confirm).toHaveTextContent("Confirm (draft stays invalid)");
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("is shown beside a fix that repairs the other sides of the same code", () => {
    const partial: CompanionRepair = {
      fix_id: "E_INVOICE_PARTY_PRODUCT_MISSING:vendor_cards",
      kind: "fix",
      code: WITHHELD.code,
      text: "Fee 'fee_card_monthly' beneficiary_role of profile 'card_pipeline' names role 'card_product'.",
      operations: [
        { op: "set_fee_parties", args: { pipeline_profile_id: "card_pipeline", fee_id: "fee_card_monthly", beneficiary_role: "card_product" } },
      ],
    };
    const body = bodyWith({ companion_fixes: [partial], withheld_fixes: [WITHHELD], ...invalid(WITHHELD.code) });
    setup(proposed(body));

    const fixes = screen.getByTestId("preview-companion-fixes");
    const withheld = screen.getByTestId("preview-withheld-fixes");
    expect(within(fixes).getAllByTestId("companion-fix")).toHaveLength(1);
    expect(within(fixes).getByTestId("companion-fix-accept")).toBeEnabled();
    expect(within(withheld).getAllByTestId("withheld-fix")).toHaveLength(1);
    expect(within(withheld).queryAllByRole("button")).toHaveLength(0);
    // The fix first, then what no fix is offered for.
    expect(precedes(fixes, withheld)).toBe(true);
  });

  it("every entry of the list is shown, in the service's order", () => {
    // The block says that no fix is offered in words of its own, whatever the entry's sentence is.
    const other: WithheldFix = { ...WITHHELD, code: "E_OTHER_CODE", text: "The other side names its product through the instrument." };
    setup(proposed(bodyWith({ withheld_fixes: [WITHHELD, other] })));
    const block = screen.getByTestId("preview-withheld-fixes");
    expect(block).toHaveAttribute("data-count", "2");
    expect(within(block).getByRole("heading")).toHaveTextContent("No fix is offered (2)");
    expect(within(block).getAllByTestId("withheld-fix").map((li) => li.getAttribute("data-code"))).toEqual([
      WITHHELD.code,
      "E_OTHER_CODE",
    ]);
  });

  it("no block is shown while the three lists are empty", () => {
    setup(proposed(bodyWith()));
    expect(screen.queryByTestId("preview-withheld-fixes")).toBeNull();
    expect(screen.queryByTestId("preview-optional-changes")).toBeNull();
    expect(screen.queryByTestId("preview-companion-fixes")).toBeNull();
    expect(screen.getByTestId("preview-confirm")).toBeEnabled();
  });
});

describe("PreviewDialog: the operation of a note", () => {
  const notes: PreviewNote[] = [
    {
      kind: "default_applied",
      message: "kit_bank_pop: claim_ref was not given; suggested 'deposit'",
      operation: "kit_bank_pop",
      from_kit: "kit_bank_pop",
    },
    {
      kind: "pricing",
      message: "set_demand_parties: settlement demand 'sd_load_pop_to_rail' of profile 'rail_pipeline': debtor_role: 'ctx.pop' -> 'load_payer'",
      operation: "set_demand_parties",
      from_kit: "kit_bank_pop",
    },
    { kind: "deferred_check", message: "the opening rows were checked on the document the batch leaves", operation: "set_pop_own_funds", from_kit: null },
  ];

  it("each note shows its kind, its message and the operation that wrote it", () => {
    setup(proposed(bodyWith({ notes })));
    const rows = within(screen.getByTestId("preview-notes")).getAllByTestId("preview-note");
    expect(rows).toHaveLength(3);
    rows.forEach((row, i) => {
      expect(row).toHaveAttribute("data-kind", notes[i].kind);
      expect(row).toHaveAttribute("data-operation", notes[i].operation);
      expect(within(row).getByTestId("preview-note-kind")).toHaveTextContent(notes[i].kind);
      expect(within(row).getByTestId("preview-note-message")).toHaveTextContent(notes[i].message);
      expect(within(row).getByTestId("preview-note-operation")).toHaveTextContent(notes[i].operation);
    });
    // A primitive that ran inside a kit names the kit too; a kit's own note
    // and a note outside any kit name the operation alone.
    expect(text(rows[0])).toBe(`default_applied ${notes[0].message} written by kit_bank_pop`);
    expect(text(rows[1])).toBe(`pricing ${notes[1].message} written by set_demand_parties of kit_bank_pop`);
    expect(rows[1]).toHaveAttribute("data-from-kit", "kit_bank_pop");
    expect(text(rows[2])).toBe(`deferred_check ${notes[2].message} written by set_pop_own_funds`);
    expect(rows[2]).not.toHaveAttribute("data-from-kit");
  });
});

describe("what a preview carries, counted and named for other parts of the page", () => {
  it("counts fixes, optional changes and withheld fixes apart", () => {
    expect(previewFindingCounts(bodyWith())).toEqual({ routeMismatches: 0, fixes: 0, offers: 0, withheld: 0 });
    expect(
      previewFindingCounts(bodyWith({ companion_fixes: [REPAIR, OFFER, SECOND_OFFER], withheld_fixes: [WITHHELD] })),
    ).toEqual({ routeMismatches: 0, fixes: 1, offers: 2, withheld: 1 });
  });

  it("reads the three lists of a preview as the service sends them: a body without them is not counted as one with none", () => {
    // Every preview carries `route_mismatches`, `companion_fixes` and
    // `withheld_fixes` (spec 97 §Companion fixes). A body of another shape is
    // not a preview, and is not read as a preview that found nothing.
    const whole = bodyWith();
    for (const list of ["route_mismatches", "companion_fixes", "withheld_fixes"] as const) {
      const lacking: Record<string, unknown> = { ...whole };
      delete lacking[list];
      expect(() => previewFindingCounts(lacking as never)).toThrow(TypeError);
    }
  });

  it("names a fix by the code it repairs and an optional change without one", () => {
    expect(companionEntryName(REPAIR)).toBe("the fix for E_POP_SETTLEMENT_INVALID");
    expect(companionEntryName(OFFER)).toBe("the optional change");
  });
});

describe("PreviewDialog: the service's own answers (captured on the default world)", () => {
  const offersOf = (body: PreviewBody) => body.companion_fixes.filter((e): e is CompanionOffer => e.kind === "offer");
  const repairsOf = (body: PreviewBody) => body.companion_fixes.filter((e): e is CompanionRepair => e.kind === "fix");

  it("the captured answers carry the shapes the page reads", () => {
    const bodies = [
      findings.offerBank().body,
      findings.offerBankFixed().body,
      findings.offerBankFixedOffered().body,
      findings.withheldSecondProduct().body,
      findings.withheldSecondProductFixed().body,
    ];
    for (const body of bodies) {
      expect(Array.isArray(body.withheld_fixes)).toBe(true);
      for (const entry of body.companion_fixes) {
        expect(Object.keys(entry).sort()).toEqual(["code", "fix_id", "kind", "operations", "text"]);
        expect(entry.kind === "offer" ? entry.code === null : typeof entry.code === "string").toBe(true);
      }
      for (const entry of body.withheld_fixes) {
        expect(Object.keys(entry).sort()).toEqual(["code", "reason", "text"]);
      }
      for (const note of body.notes) {
        expect(typeof note.kind).toBe("string");
        expect(typeof note.message).toBe("string");
        expect(typeof note.operation).toBe("string");
        expect("from_kit" in note).toBe(true);
      }
    }
    expect(previewFindingCounts(bodies[0])).toEqual({ routeMismatches: 0, fixes: 1, offers: 1, withheld: 0 });
    expect(previewFindingCounts(bodies[1])).toEqual({ routeMismatches: 0, fixes: 0, offers: 1, withheld: 0 });
    expect(previewFindingCounts(bodies[2])).toEqual({ routeMismatches: 0, fixes: 0, offers: 0, withheld: 0 });
    expect(previewFindingCounts(bodies[3])).toEqual({ routeMismatches: 0, fixes: 1, offers: 0, withheld: 1 });
    expect(previewFindingCounts(bodies[4])).toEqual({ routeMismatches: 0, fixes: 0, offers: 0, withheld: 1 });
  });

  it("banking the first Pop where the rail has a second load fee: the debtor fix in its block, the fee as an optional change in its own", async () => {
    const body = findings.offerBank().body;
    const [repair] = repairsOf(body);
    const [offer] = offersOf(body);
    const { onAcceptFix, onConfirm, user } = setup(proposed(body));

    const fixes = screen.getByTestId("preview-companion-fixes");
    expect(fixes).toHaveAttribute("data-count", "1");
    const fix = within(fixes).getByTestId("companion-fix");
    expect(fix).toHaveAttribute("data-code", repair.code);
    expect(within(fixes).queryByTestId("companion-offer")).toBeNull();

    const block = screen.getByTestId("preview-optional-changes");
    expect(block).toHaveAttribute("data-count", "1");
    expect(within(block).getByRole("heading")).toHaveTextContent("Optional change (1)");
    const item = within(block).getByTestId("companion-offer");
    expect(item).toHaveAttribute("data-fix-id", offer.fix_id);
    expect(offer.fix_id.startsWith("load_funding_trigger:")).toBe(true);
    expect(item).not.toHaveAttribute("data-code");
    // The service's sentence, whole: it names the fee, the rail profile, the
    // triggers and what leaving the fee as it is means.
    expect(within(item).getByTestId("companion-offer-text")).toHaveTextContent(offer.text);
    expect(offer.text).toContain("does not accrue on a banked load");
    expect(offer.text).toContain("stays as written");
    // One operation: the fee's own triggers with Load-Funding added.
    expect(offer.operations).toHaveLength(1);
    const [operation] = offer.operations;
    expect(operation.op).toBe("update_fee");
    expect(operation.args.trigger_ids).toEqual(["Load", "Load-Funding"]);
    expect(offer.fix_id).toBe(
      `load_funding_trigger:${String(operation.args.pipeline_profile_id)}/${String(operation.args.fee_id)}`,
    );
    const listed = within(item).getAllByTestId("companion-offer-operation");
    expect(listed).toHaveLength(1);
    expect(text(listed[0])).toBe(`update_fee ${formatValue(operation.args)}`);
    // It is not the fee the fix repairs, and the fix does not touch it.
    const fixedFees = repair.operations.filter((o) => o.op === "update_fee").map((o) => o.args.fee_id);
    expect(fixedFees).toHaveLength(1);
    expect(fixedFees).not.toContain(operation.args.fee_id);
    expect(screen.queryByTestId("preview-withheld-fixes")).toBeNull();

    // The batch shown is the batch that was previewed; nothing is chosen.
    const batch = screen.getAllByTestId("preview-operation");
    expect(batch.map((li) => li.getAttribute("data-op"))).toEqual(body.operations.map((o) => o.op));
    expect(batch.every((li) => !li.hasAttribute("data-from-offer") && !li.hasAttribute("data-from-fix"))).toBe(true);

    await user.click(within(item).getByTestId("companion-offer-accept"));
    expect(onAcceptFix).toHaveBeenCalledTimes(1);
    expect(onAcceptFix).toHaveBeenCalledWith(offer);
    // The loader's error is the fix's; Confirm waits for neither.
    const errors = within(screen.getByTestId("preview-errors")).getAllByTestId("preview-diagnostic");
    expect(errors.map((e) => e.getAttribute("data-code"))).toEqual([repair.code]);
    await user.click(screen.getByTestId("preview-confirm"));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("with the fix accepted the draft is valid and the fee is still only offered", async () => {
    const first = findings.offerBank().body;
    const [repair] = repairsOf(first);
    const [offer] = offersOf(first);
    const body = findings.offerBankFixed().body;
    // What the service answered for the batch plus the fix's operations.
    expect(body.operations).toEqual([...first.operations, ...repair.operations]);
    expect(body.valid).toBe(true);
    expect(body.companion_fixes).toEqual([offer]);
    const { onConfirm, onAcceptFix, user } = setup(proposed(body, { acceptedFixes: [repair] }));

    expect(screen.queryByTestId("preview-companion-fixes")).toBeNull();
    expect(screen.getByTestId("companion-fix-accepted")).toHaveAttribute("data-code", repair.code);
    expect(screen.queryByTestId("companion-offer-accepted")).toBeNull();
    const block = screen.getByTestId("preview-optional-changes");
    expect(within(block).getByTestId("companion-offer")).toHaveAttribute("data-fix-id", offer.fix_id);
    expect(within(block).getByTestId("companion-offer-accept")).toBeEnabled();

    // No operation of the batch is the offer's: the fee is as it was written.
    const batch = screen.getAllByTestId("preview-operation");
    expect(batch.map((li) => li.getAttribute("data-from-offer"))).toEqual(body.operations.map(() => null));
    expect(batch.map((li) => li.getAttribute("data-from-fix"))).toEqual([
      ...first.operations.map(() => null),
      ...repair.operations.map(() => repair.code),
    ]);
    const offeredFee = String(offer.operations[0].args.fee_id);
    expect(body.diff.some((row) => row.path.includes(offeredFee))).toBe(false);

    expect(screen.getByTestId("preview-status")).toHaveAttribute("data-valid", "true");
    const confirm = screen.getByTestId("preview-confirm");
    expect(confirm).toHaveTextContent(/^Confirm$/);
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onAcceptFix).not.toHaveBeenCalled();
  });

  it("with the optional change accepted too, its operation is in the batch, marked, and nothing more is offered", () => {
    const first = findings.offerBank().body;
    const [repair] = repairsOf(first);
    const [offer] = offersOf(first);
    const body = findings.offerBankFixedOffered().body;
    expect(body.operations).toEqual([...first.operations, ...repair.operations, ...offer.operations]);
    expect(body.valid).toBe(true);
    expect(body.companion_fixes).toEqual([]);
    setup(proposed(body, { acceptedFixes: [repair, offer] }));

    expect(screen.queryByTestId("preview-optional-changes")).toBeNull();
    expect(screen.queryByTestId("preview-companion-fixes")).toBeNull();
    const accepted = screen.getByTestId("companion-offer-accepted");
    expect(accepted).toHaveAttribute("data-fix-id", offer.fix_id);
    expect(text(accepted)).toBe(
      "An optional change you chose is part of this batch now (1 operation: update_fee). Nothing is applied until you confirm.",
    );
    expect(screen.getByTestId("companion-fix-accepted")).toHaveAttribute("data-code", repair.code);

    const batch = screen.getAllByTestId("preview-operation");
    expect(batch.map((li) => li.getAttribute("data-from-offer"))).toEqual([
      ...first.operations.map(() => null),
      ...repair.operations.map(() => null),
      offer.fix_id,
    ]);
    const last = batch[batch.length - 1];
    expect(last).toHaveAttribute("data-op", "update_fee");
    expect(last).not.toHaveAttribute("data-from-fix");
    expect(text(last)).toContain("optional change you added");
    // The diff now holds the fee's triggers.
    const offeredFee = String(offer.operations[0].args.fee_id);
    expect(body.diff.some((row) => row.path.includes(offeredFee))).toBe(true);
  });

  it("a withheld fix is said beside the fix that repairs the other sides, with its reason and no action", () => {
    const body = findings.withheldSecondProduct().body;
    const [repair] = repairsOf(body);
    expect(body.withheld_fixes).toHaveLength(1);
    const [entry] = body.withheld_fixes;
    expect(entry.code).toBe(repair.code);
    const { onAcceptFix } = setup(proposed(body));

    const fixes = screen.getByTestId("preview-companion-fixes");
    expect(within(fixes).getAllByTestId("companion-fix")).toHaveLength(1);
    expect(within(fixes).getByTestId("companion-fix-accept")).toBeEnabled();

    const block = screen.getByTestId("preview-withheld-fixes");
    expect(block).toHaveAttribute("data-count", "1");
    expect(within(block).getByRole("heading")).toHaveTextContent("No fix is offered (1)");
    const item = within(block).getByTestId("withheld-fix");
    expect(item).toHaveAttribute("data-code", entry.code);
    expect(item).toHaveAttribute("data-reason", "would_add_product_to_settlement_chain");
    expect(within(item).getByTestId("withheld-fix-code")).toHaveTextContent(entry.code);
    expect(within(item).getByTestId("withheld-fix-text")).toHaveTextContent(entry.text);
    expect(entry.text).toContain("settlement chain of the instrument");
    expect(within(item).getByTestId("withheld-fix-reason")).toHaveTextContent(entry.reason);
    expect(within(block).queryAllByRole("button")).toHaveLength(0);
    expect(precedes(fixes, block)).toBe(true);
    expect(precedes(block, screen.getByTestId("preview-operations"))).toBe(true);
    expect(screen.queryByTestId("preview-optional-changes")).toBeNull();
    expect(onAcceptFix).not.toHaveBeenCalled();
  });

  it("with that fix accepted no fix is offered at all, and the preview still says which and why", async () => {
    const first = findings.withheldSecondProduct().body;
    const [repair] = repairsOf(first);
    const body = findings.withheldSecondProductFixed().body;
    expect(body.operations).toEqual([...first.operations, ...repair.operations]);
    expect(body.valid).toBe(false);
    expect(body.companion_fixes).toEqual([]);
    expect(body.withheld_fixes).toEqual(first.withheld_fixes);
    const { onConfirm, user } = setup(proposed(body, { acceptedFixes: [repair] }));

    expect(screen.queryByTestId("preview-companion-fixes")).toBeNull();
    const block = screen.getByTestId("preview-withheld-fixes");
    const item = within(block).getByTestId("withheld-fix");
    expect(within(item).getByTestId("withheld-fix-text")).toHaveTextContent(body.withheld_fixes[0].text);
    expect(within(block).queryAllByRole("button")).toHaveLength(0);
    // The error that stands is the loader's, for the side kept off.
    const errors = within(screen.getByTestId("preview-errors")).getAllByTestId("preview-diagnostic");
    expect(errors.map((e) => e.getAttribute("data-code"))).toEqual([body.withheld_fixes[0].code]);
    const confirm = screen.getByTestId("preview-confirm");
    expect(confirm).toHaveTextContent("Confirm (draft stays invalid)");
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("every note of a captured answer names the operation that wrote it", () => {
    const body = findings.offerBankFixedOffered().body;
    expect(body.notes.length).toBeGreaterThan(0);
    setup(proposed(body));
    const rows = within(screen.getByTestId("preview-notes")).getAllByTestId("preview-note");
    expect(rows).toHaveLength(body.notes.length);
    rows.forEach((row, i) => {
      const note = body.notes[i];
      expect(row).toHaveAttribute("data-operation", note.operation);
      expect(within(row).getByTestId("preview-note-operation")).toHaveTextContent(note.operation);
      const kit = note.from_kit && note.from_kit !== note.operation ? ` of ${note.from_kit}` : "";
      expect(text(row)).toBe(`${note.kind} ${note.message} written by ${note.operation}${kit}`);
    });
  });
});
