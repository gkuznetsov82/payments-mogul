/* The two editor findings of a preview, in the preview dialog (spec 97
 * §Editor UI: "route mismatches appear as warnings above the diff, and each
 * companion fix has an action that adds it to the batch and previews again";
 * §Fitting kits to existing routes, Mismatch report; §Companion fixes;
 * acceptance criteria 24 and 29 as far as the page goes).
 *
 * The preview bodies are the service's own: captured on the shipped default
 * world and on a small kit-built world (fixtures/capture_preview_findings.py).
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  PreviewDialog,
  operationsFromFixes,
  type PreviewDialogProps,
} from "../components/PreviewDialog";
import type { PreviewState } from "../hooks/useEditorSession";
import type { CompanionFix, CompanionRepair, PreviewBody, PreviewNote } from "../lib/editorTypes";
import { formatValue } from "../lib/editorFormat";
import { findings, onlyFix } from "./previewFindingsHarness";

type Proposed = Extract<PreviewState, { kind: "proposed" }>;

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
  render(<PreviewDialog preview={preview} {...handlers} {...props} />);
  return { ...handlers, user };
}

/** The one entry of `companion_fixes[]` of a captured preview, which repairs
 *  a loader code (an optional change repairs none). */
function onlyRepair(body: PreviewBody): CompanionRepair {
  const entry = onlyFix(body);
  if (entry.kind === "offer") throw new Error(`'${entry.fix_id}' is an optional change, not a fix`);
  return entry;
}

/** A note as the Notes section shows it: its kind, its sentence, then the
 *  operation that wrote it (and the kit that operation ran in). */
function noteLine(note: PreviewNote): string {
  const kit = note.from_kit && note.from_kit !== note.operation ? ` of ${note.from_kit}` : "";
  return `${note.kind} ${note.message} written by ${note.operation}${kit}`;
}

/** True when `first` comes before `second` in the document. */
function precedes(first: Element, second: Element): boolean {
  return Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);
}

const text = (el: Element) => (el.textContent ?? "").replace(/\s+/g, " ").trim();

describe("PreviewDialog: route mismatches", () => {
  it("shows every mismatch with the channel, the instrument, the message, the id that arrives, the ids the profile posts on and the consequence", () => {
    const body = findings.issuerAuthorIds().body;
    expect(body.route_mismatches).toHaveLength(2);
    setup(proposed(body));

    const block = screen.getByTestId("preview-route-mismatches");
    expect(block).toHaveAttribute("data-count", "2");
    const rows = within(block).getAllByTestId("route-mismatch");
    expect(rows).toHaveLength(2);
    body.route_mismatches.forEach((m, i) => {
      const row = within(rows[i]);
      expect(rows[i]).toHaveAttribute("data-message", m.message);
      expect(rows[i]).toHaveAttribute("data-direction", m.direction);
      expect(text(row.getByTestId("mismatch-channel"))).toContain(m.channel.product_id);
      expect(text(row.getByTestId("mismatch-channel"))).toContain(m.channel.vendor_id);
      expect(text(row.getByTestId("mismatch-instrument"))).toContain(m.instrument.product_id);
      expect(text(row.getByTestId("mismatch-instrument"))).toContain(m.instrument.vendor_id);
      expect(text(row.getByTestId("mismatch-message"))).toContain(m.message);
      expect(m.arriving_ids.length).toBeGreaterThan(0);
      for (const id of m.arriving_ids) {
        expect(text(row.getByTestId("mismatch-arriving"))).toContain(id);
      }
      expect(m.posted_ids.length).toBeGreaterThan(0);
      for (const id of m.posted_ids) {
        expect(text(row.getByTestId("mismatch-posted"))).toContain(id);
      }
      expect(text(row.getByTestId("mismatch-profile"))).toContain(m.pipeline_profile_id);
      // The service's sentence is on the row, for whoever points at it.
      expect(rows[i]).toHaveAttribute("title", m.text);
    });
    // The consequence in plain words, per direction, as the service worded it.
    const consequences = Object.fromEntries(
      rows.map((r) => [
        r.getAttribute("data-direction"),
        text(within(r).getByTestId("mismatch-consequence")),
      ]),
    );
    expect(consequences).toEqual({
      purchase: "The purchase does not lower the balance.",
      refund: "The refund does not raise the balance.",
    });
  });

  it("stands above the operations and the diff", () => {
    setup(proposed(findings.issuerAuthorIds().body));
    const block = screen.getByTestId("preview-route-mismatches");
    expect(precedes(block, screen.getByTestId("preview-operations"))).toBe(true);
    expect(precedes(block, screen.getByTestId("diff-table"))).toBe(true);
    expect(precedes(block, screen.getByTestId("preview-validation"))).toBe(true);
    expect(precedes(screen.getByTestId("preview-status"), block)).toBe(true);
  });

  it("is a warning: the verdict is the loader's, Confirm is enabled, and nothing calls the document invalid", async () => {
    const body = findings.issuerAuthorIds().body;
    expect(body.validation.valid).toBe(true);
    const { onConfirm, onAcceptFix, user } = setup(proposed(body));

    expect(screen.getByTestId("preview-status")).toHaveAttribute("data-valid", "true");
    expect(screen.getByTestId("preview-status").textContent).toContain("PROPOSED: VALID");
    expect(screen.queryByTestId("preview-invalid-note")).toBeNull();
    expect(screen.queryByTestId("preview-errors")).toBeNull();
    const block = screen.getByTestId("preview-route-mismatches");
    expect(block.textContent).toContain("warning");
    expect(block.textContent).toContain("the batch can be confirmed as it is");
    expect(block.textContent).not.toMatch(/invalid|error|cannot be exported/i);
    // A mismatch is no diagnostic of the loader: the validation section lists
    // what the loader said and nothing more.
    expect(screen.getByTestId("preview-validation").textContent).toContain("0 errors");
    const listed = within(screen.getByTestId("preview-validation")).queryAllByTestId("preview-diagnostic");
    expect(listed.map((d) => d.getAttribute("data-code"))).toEqual(
      body.validation.warnings.map((w) => w.code),
    );
    // And it offers no action of its own.
    expect(within(block).queryAllByRole("button")).toHaveLength(0);

    const confirm = screen.getByTestId("preview-confirm");
    expect(confirm).toBeEnabled();
    expect(confirm).toHaveTextContent(/^Confirm$/);
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onAcceptFix).not.toHaveBeenCalled();
  });

  it("says so when the profile posts on no id for that direction", () => {
    // The service may send an empty `posted_ids`; the captured entry is cut to that.
    const body = findings.mcpKiosk().body;
    expect(body.route_mismatches).toHaveLength(1);
    body.route_mismatches[0].posted_ids = [];
    setup(proposed(body));
    const row = screen.getByTestId("route-mismatch");
    expect(text(within(row).getByTestId("mismatch-posted"))).toContain("no id for a purchase");
    expect(text(within(row).getByTestId("mismatch-profile"))).toContain(
      body.route_mismatches[0].pipeline_profile_id,
    );
  });

  it("is shown the same for a preview an MCP host or the assistant made", () => {
    const byHost = findings.mcpKiosk().body;
    expect(byHost.origin).toBe("mcp");
    const first = render(
      <PreviewDialog preview={proposed(byHost)} onConfirm={vi.fn()} onCancel={vi.fn()} onPreviewAgain={vi.fn()} />,
    );
    expect(screen.getByTestId("preview-status").textContent).toContain("proposed by mcp");
    expect(screen.getAllByTestId("route-mismatch")).toHaveLength(1);
    expect(text(screen.getByTestId("mismatch-arriving"))).toBe(byHost.route_mismatches[0].arriving_ids.join(""));
    first.unmount();

    const byAssistant = findings.assistantKiosk().body.preview!;
    expect(byAssistant.origin).toBe("assistant");
    setup(proposed(byAssistant));
    expect(screen.getByTestId("preview-status").textContent).toContain("proposed by assistant");
    expect(screen.getAllByTestId("route-mismatch")).toHaveLength(byAssistant.route_mismatches.length);
    expect(screen.getAllByTestId("companion-fix")).toHaveLength(byAssistant.companion_fixes.length);
    expect(byAssistant.route_mismatches.length).toBe(1);
    expect(byAssistant.companion_fixes.length).toBe(1);
  });
});

describe("PreviewDialog: companion fixes", () => {
  it("shows each fix with the code it repairs, its sentence, the operations it would add, and one action", () => {
    const body = findings.secondProduct().body;
    const fix = onlyRepair(body);
    expect(fix.code).toBe("E_INVOICE_PARTY_PRODUCT_MISSING");
    expect(fix.operations.length).toBeGreaterThan(1);
    setup(proposed(body));

    const block = screen.getByTestId("preview-companion-fixes");
    expect(block).toHaveAttribute("data-count", "1");
    const item = within(block).getByTestId("companion-fix");
    expect(item).toHaveAttribute("data-fix-id", fix.fix_id);
    expect(item).toHaveAttribute("data-code", fix.code);
    expect(within(item).getByTestId("companion-fix-code")).toHaveTextContent(fix.code);
    expect(within(item).getByTestId("companion-fix-text")).toHaveTextContent(fix.text);
    // The operations, in order, listed as the dialog lists a batch: name and arguments.
    const listed = within(item).getAllByTestId("companion-fix-operation");
    expect(listed.map((li) => li.getAttribute("data-op"))).toEqual(fix.operations.map((o) => o.op));
    fix.operations.forEach((call, i) => {
      expect(text(listed[i])).toBe(`${call.op} ${formatValue(call.args)}`);
    });
    const batch = screen.getAllByTestId("preview-operation");
    expect(text(batch[0])).toBe(`${body.operations[0].op} ${formatValue(body.operations[0].args)}`);
    // One action.
    const actions = within(item).getAllByRole("button");
    expect(actions).toHaveLength(1);
    expect(actions[0]).toBe(within(item).getByTestId("companion-fix-accept"));
    expect(actions[0]).toHaveTextContent(
      `Add ${fix.operations.length} operations to this batch and preview again`,
    );
    expect(actions[0]).toBeEnabled();
    // The fix repairs an error the validation of this preview lists.
    const errors = within(screen.getByTestId("preview-errors")).getAllByTestId("preview-diagnostic");
    expect(errors.map((e) => e.getAttribute("data-code"))).toContain(fix.code);
    // It stands above the operations and the diff.
    expect(precedes(block, screen.getByTestId("preview-operations"))).toBe(true);
    expect(precedes(block, screen.getByTestId("diff-table"))).toBe(true);
  });

  it("hands the fix to the page only when its action is used; Confirm is another matter", async () => {
    const body = findings.secondProduct().body;
    const fix = onlyFix(body);
    const { onAcceptFix, onConfirm, user } = setup(proposed(body));
    // Showing the dialog accepts nothing.
    expect(onAcceptFix).not.toHaveBeenCalled();

    // Confirm without the fix stays possible: a draft may be invalid.
    const confirm = screen.getByTestId("preview-confirm");
    expect(confirm).toBeEnabled();
    expect(confirm).toHaveTextContent("Confirm (draft stays invalid)");
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onAcceptFix).not.toHaveBeenCalled();

    await user.click(screen.getByTestId("companion-fix-accept"));
    expect(onAcceptFix).toHaveBeenCalledTimes(1);
    expect(onAcceptFix).toHaveBeenCalledWith(fix);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("lists a fix without the action when the page gives no handler", () => {
    setup(proposed(findings.secondProduct().body), { onAcceptFix: undefined });
    expect(screen.getByTestId("companion-fix-text")).toBeInTheDocument();
    expect(screen.getAllByTestId("companion-fix-operation").length).toBeGreaterThan(0);
    expect(screen.queryByTestId("companion-fix-accept")).toBeNull();
  });

  it("disables the action while a request runs and once the preview is stale", () => {
    const body = findings.secondProduct().body;
    const busy = render(
      <PreviewDialog preview={proposed(body)} busy onConfirm={vi.fn()} onCancel={vi.fn()} onPreviewAgain={vi.fn()} onAcceptFix={vi.fn()} />,
    );
    expect(screen.getByTestId("companion-fix-accept")).toBeDisabled();
    busy.unmount();

    // A stale preview is previewed again first: the fix was found for a draft that moved on.
    setup(proposed(body, { stale: "the draft changed since this preview" }));
    expect(screen.getByTestId("companion-fix-accept")).toBeDisabled();
    expect(screen.getByTestId("preview-again")).toBeEnabled();
  });

  it("shows the preview that replaced it: the fix is gone, the batch holds its operations, the diagnostics are the new ones", () => {
    const fix = onlyRepair(findings.secondProduct().body);
    const body = findings.secondProductFixed().body;
    expect(body.companion_fixes).toEqual([]);
    setup(proposed(body, { acceptedFixes: [fix] }));

    expect(screen.queryByTestId("preview-companion-fixes")).toBeNull();
    expect(screen.getByTestId("preview-status")).toHaveAttribute("data-valid", "true");
    expect(screen.queryByTestId("preview-errors")).toBeNull();
    expect(screen.getByTestId("preview-confirm")).toHaveTextContent(/^Confirm$/);
    // The dialog says the fix is part of the batch, and which operations it added.
    const accepted = screen.getByTestId("companion-fix-accepted");
    expect(accepted).toHaveAttribute("data-code", fix.code);
    expect(text(accepted)).toContain(`${fix.operations.length} operations`);
    expect(text(accepted)).toContain("Nothing is applied until you confirm");
    const batch = screen.getAllByTestId("preview-operation");
    const original = body.operations.length - fix.operations.length;
    expect(batch.map((li) => li.getAttribute("data-op"))).toEqual(body.operations.map((o) => o.op));
    expect(batch.map((li) => li.getAttribute("data-from-fix"))).toEqual([
      ...Array(original).fill(null),
      ...Array(fix.operations.length).fill(fix.code),
    ]);
    expect(text(batch[original])).toContain(`companion fix for ${fix.code}`);
  });

  it("shows warnings and fixes together, each from its own list", () => {
    const body = findings.both().body;
    expect(body.route_mismatches).toHaveLength(2);
    expect(body.companion_fixes).toHaveLength(1);
    setup(proposed(body));
    const warnings = screen.getByTestId("preview-route-mismatches");
    const fixes = screen.getByTestId("preview-companion-fixes");
    expect(within(warnings).getAllByTestId("route-mismatch")).toHaveLength(2);
    expect(within(fixes).getAllByTestId("companion-fix")).toHaveLength(1);
    expect(precedes(warnings, fixes)).toBe(true);
    expect(precedes(fixes, screen.getByTestId("preview-operations"))).toBe(true);
    // The verdict is the loader's alone: invalid by the error the fix repairs.
    expect(screen.getByTestId("preview-status")).toHaveAttribute("data-valid", "false");
    expect(screen.getByTestId("preview-confirm")).toBeEnabled();
  });
});

describe("PreviewDialog: a preview with neither finding", () => {
  it("renders no warning block and no fix block", () => {
    const body = findings.unrelated().body;
    expect(body.route_mismatches).toEqual([]);
    expect(body.companion_fixes).toEqual([]);
    setup(proposed(body));
    expect(screen.getByTestId("preview-operations")).toBeInTheDocument();
    expect(screen.queryByTestId("preview-route-mismatches")).toBeNull();
    expect(screen.queryByTestId("route-mismatch")).toBeNull();
    expect(screen.queryByTestId("preview-companion-fixes")).toBeNull();
    expect(screen.queryByTestId("companion-fix")).toBeNull();
    expect(screen.queryByTestId("companion-fix-accept")).toBeNull();
    expect(screen.queryByTestId("companion-fixes-accepted")).toBeNull();
    expect(screen.getAllByTestId("preview-operation")[0]).not.toHaveAttribute("data-from-fix");
  });
});

describe("operationsFromFixes", () => {
  const call = (op: string) => ({ op, args: {} });
  const fix = (code: string, ...ops: string[]): CompanionFix => ({
    fix_id: `${code}:x`,
    kind: "fix",
    code,
    text: "",
    operations: ops.map(call),
  });
  const offer = (id: string, ...ops: string[]): CompanionFix => ({
    fix_id: id,
    kind: "offer",
    code: null,
    text: "",
    operations: ops.map(call),
  });

  it("marks the tail of the batch, fix by fix, in the order they were accepted", () => {
    const batch = ["a", "b", "f1", "f2", "g1"].map(call);
    const [one, two] = [fix("E_ONE", "f1", "f2"), fix("E_TWO", "g1")];
    const marks = operationsFromFixes(batch, [one, two]);
    expect([...marks.entries()].sort()).toEqual([
      [2, one],
      [3, one],
      [4, two],
    ]);
  });

  it("marks the operations of an accepted optional change with that entry, not with a code", () => {
    const batch = ["a", "f1", "o1"].map(call);
    const [repair, optional] = [fix("E_ONE", "f1"), offer("load_funding_trigger:rail/fee_x", "o1")];
    const marks = operationsFromFixes(batch, [repair, optional]);
    expect([...marks.keys()].sort()).toEqual([1, 2]);
    expect(marks.get(1)).toBe(repair);
    expect(marks.get(2)).toBe(optional);
    expect(marks.get(2)?.code).toBeNull();
  });

  it("marks nothing without an accepted fix, and never more than the batch holds", () => {
    expect(operationsFromFixes([call("a")], []).size).toBe(0);
    expect(operationsFromFixes([call("f1")], [fix("E_ONE", "f1", "f2")]).size).toBe(0);
  });
});

// Spec 97 §Fitting kits to existing routes: when a kit reads an id from the
// document "the preview says where it was read"; §Kits: "Kit defaults are
// suggestions shown in the preview." The Notes section is where the page
// shows both.
describe("PreviewDialog: the notes of a kit", () => {
  it("says where an id was read from the document, and which defaults the kit applied", () => {
    const body = findings.mcpKiosk().body;
    const read = body.notes.filter((note) => note.kind === "read_from_document");
    const defaults = body.notes.filter((note) => note.kind === "default_applied");
    // The channel of the capture left its refund id to the kit.
    expect(read.length).toBeGreaterThan(0);
    expect(defaults.length).toBeGreaterThan(0);
    setup(proposed(body));

    const list = screen.getByTestId("preview-notes");
    expect(list.closest("section")).toHaveTextContent("Notes");
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(body.notes.length);
    body.notes.forEach((note, i) => {
      // Each note in the order the service gave it: its kind, its sentence,
      // and the operation that wrote it.
      expect(text(rows[i])).toBe(noteLine(note));
      expect(rows[i].querySelector(".wb-kind-tag")).toHaveTextContent(note.kind);
      expect(within(rows[i]).getByTestId("preview-note-message")).toHaveTextContent(note.message);
      expect(note.operation).toBeTruthy();
      expect(within(rows[i]).getByTestId("preview-note-operation")).toHaveTextContent(note.operation);
    });
    for (const note of read) {
      const row = rows[body.notes.indexOf(note)];
      const fields = note as unknown as { field: string; value: string; source: string };
      // The argument that was left out, the id that is used, and where it was read.
      expect(text(row)).toContain(fields.field);
      expect(text(row)).toContain(`'${fields.value}'`);
      expect(text(row)).toContain(fields.source);
    }
  });

  it("every captured preview that has notes lists each of them", () => {
    const withNotes = [findings.issuerAuthorIds(), findings.both(), findings.unbankFixed(), findings.unbankKioskFixed()];
    let readNotes = 0;
    for (const { body } of withNotes) {
      expect(body.notes.length).toBeGreaterThan(0);
      const view = render(
        <PreviewDialog preview={proposed(body)} onConfirm={vi.fn()} onCancel={vi.fn()} onPreviewAgain={vi.fn()} />,
      );
      const rows = within(screen.getByTestId("preview-notes")).getAllByRole("listitem");
      expect(rows.map(text)).toEqual(body.notes.map(noteLine));
      readNotes += body.notes.filter((note) => note.kind === "read_from_document").length;
      view.unmount();
    }
    expect(readNotes).toBeGreaterThan(0);
  });

  it("is not shown for a preview with no note", () => {
    const body = { ...findings.unrelated().body, notes: [] };
    setup(proposed(body));
    expect(screen.queryByTestId("preview-notes")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Notes" })).toBeNull();
  });
});
