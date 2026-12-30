/* The preview dialog (spec 97 §Session API, §Kits "A kit that moves or opens
 * money names, in the preview..."): diff rows, the validation of the proposed
 * document, money facts, removed entities, and a refusal in the same dialog.
 * Preview bodies and refusals are the service's own.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { PreviewDialog, type PreviewDialogProps } from "../components/PreviewDialog";
import type { PreviewState } from "../hooks/useEditorSession";
import type { PreviewBody, RefusalBody } from "../lib/editorTypes";
import { captured } from "./editorHarness";

function proposed(body: PreviewBody, extra: Partial<PreviewState> = {}): PreviewState {
  return {
    kind: "proposed",
    operations: body.operations,
    body,
    stale: null,
    error: null,
    ...extra,
  } as PreviewState;
}

function refused(answer: { status: number; body: RefusalBody }, operations = [{ op: "x", args: {} }]): PreviewState {
  return {
    kind: "refused",
    operations,
    status: answer.status,
    reason: answer.body.reason ?? null,
    message: answer.body.message ?? "",
    refusal: answer.body.refusal ?? null,
  };
}

function setup(preview: PreviewState, props: Partial<PreviewDialogProps> = {}) {
  const handlers = {
    onConfirm: vi.fn(),
    onCancel: vi.fn(),
    onPreviewAgain: vi.fn(),
  };
  const user = userEvent.setup();
  render(<PreviewDialog preview={preview} {...handlers} {...props} />);
  return { ...handlers, user };
}

describe("PreviewDialog", () => {
  it("shows the operations, the field-level diff and the graph difference", () => {
    const body = captured.previewVendor().body;
    setup(proposed(body));
    expect(screen.getByTestId("preview-dialog")).toBeInTheDocument();
    const ops = screen.getAllByTestId("preview-operation").map((li) => li.getAttribute("data-op"));
    expect(ops).toEqual(["create_profile", "create_vendor"]);
    expect(screen.getAllByTestId("expanded-operation")).toHaveLength(2);

    const rows = screen.getAllByTestId("diff-row");
    expect(rows.map((r) => r.getAttribute("data-path"))).toEqual([
      "pipeline.pipeline_profiles[profile_1]",
      "world.vendor_agents[vendor_1]",
    ]);
    expect(rows[1]).toHaveAttribute("data-change", "added");
    expect(within(rows[1]).getByTestId("diff-before")).toHaveTextContent("—");
    expect(within(rows[1]).getByTestId("diff-after").textContent).toContain("First Vendor");
    expect(screen.getByTestId("graph-diff").textContent).toContain("3 nodes added");
    expect(screen.getByTestId("graph-diff").textContent).toContain("vendor:vendor_1");
  });

  it("shows before and after of a changed scalar", () => {
    const body = captured.previewSetOwnFunds().body;
    setup(proposed(body));
    const row = screen
      .getAllByTestId("diff-row")
      .find((r) => r.getAttribute("data-path") === body.diff[0].path)!;
    expect(row).toHaveAttribute("data-change", "changed");
    expect(within(row).getByTestId("diff-before")).toHaveTextContent(String(body.diff[0].before));
    expect(within(row).getByTestId("diff-after")).toHaveTextContent(String(body.diff[0].after));
  });

  it("shows the validation of the proposed document with its codes, and allows Confirm while it has hard errors", async () => {
    const body = captured.previewVendor().body;
    expect(body.validation.valid).toBe(false);
    const { onConfirm, user } = setup(proposed(body), {
      currentValidation: captured.openBlank().body.validation,
    });
    expect(screen.getByTestId("preview-status")).toHaveAttribute("data-valid", "false");
    expect(screen.getByTestId("preview-status").textContent).toContain("INVALID");
    const errors = within(screen.getByTestId("preview-errors")).getAllByTestId("preview-diagnostic");
    expect(errors.map((e) => e.getAttribute("data-code"))).toEqual(["E_WORLD_MISSING_POP"]);
    // The session has E_WORLD_MISSING_VENDOR; the batch leaves a different code open.
    expect(errors[0]).toHaveAttribute("data-new", "true");
    expect(screen.getByTestId("preview-invalid-note").textContent).toContain(
      "a draft may be invalid",
    );
    expect(screen.getByTestId("preview-invalid-note").textContent).toContain("cannot be exported");
    const confirm = screen.getByTestId("preview-confirm");
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("reports a valid proposed document only from the service's validation", () => {
    const body = captured.previewSetOwnFunds().body;
    expect(body.validation.valid).toBe(true);
    setup(proposed(body));
    expect(screen.getByTestId("preview-status")).toHaveAttribute("data-valid", "true");
    expect(screen.queryByTestId("preview-invalid-note")).toBeNull();

    // The same body with the verdict flipped by the service: the dialog follows it.
    const flipped = captured.previewSetOwnFunds().body;
    flipped.valid = true; // the convenience flag is not what the dialog reads
    flipped.validation.valid = false;
    flipped.validation.errors = captured.openBlank().body.validation.errors;
    render(
      <PreviewDialog
        preview={proposed(flipped)}
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
        onPreviewAgain={vi.fn()}
      />,
    );
    const statuses = screen.getAllByTestId("preview-status");
    expect(statuses[1]).toHaveAttribute("data-valid", "false");
  });

  it("names the money a batch writes: profile and field, holder, opening amount, payment source, runtime resolution", () => {
    const body = captured.previewSetOwnFunds().body;
    setup(proposed(body));
    const fact = body.money_facts[0];
    const row = screen.getAllByTestId("money-fact-row")[0];
    expect(within(row).getByTestId("money-fact-field")).toHaveTextContent(fact.profile_and_field);
    expect(within(row).getByTestId("money-fact-holder")).toHaveTextContent(fact.holder);
    expect(within(row).getByTestId("money-fact-opening")).toHaveTextContent(
      String(fact.opening_amount),
    );
    expect(within(row).getByTestId("money-fact-source")).toHaveTextContent(fact.payment_source);
    expect(within(row).getByTestId("money-fact-resolution")).toHaveTextContent(
      fact.runtime_resolution,
    );
  });

  it("shows a money fact with no opening amount", () => {
    const body = captured.previewUpdateProductLink().body;
    expect(body.money_facts[0].opening_amount).toBeNull();
    setup(proposed(body));
    expect(screen.getAllByTestId("money-fact-opening")[0]).toHaveTextContent("—");
    expect(screen.getAllByTestId("money-fact-field")[0].textContent).toContain(
      "sd_load_pop_to_rail",
    );
  });

  it("lists every entity a delete removes", () => {
    const body = captured.previewDeleteVendorCascade().body;
    setup(proposed(body));
    const rows = screen.getAllByTestId("removed-row");
    expect(rows).toHaveLength(body.removed.length);
    expect(rows[0].textContent).toContain("channel_link");
    expect(rows[0].textContent).toContain(
      "world.pops[pop_main].channel_links[vendor_merchants_row/prod_card_acceptance]",
    );
    expect(rows.map((r) => r.textContent).join(" ")).toContain("vendor_merchants_row");
  });

  it("shows a refusal with its reason, message, operation and named gaps", async () => {
    const answer = captured.previewRefusedMissingField();
    const { onCancel, user } = setup(
      refused(answer, [{ op: "create_vendor", args: { vendor_id: "vendor_1" } }]),
    );
    const panel = screen.getByTestId("preview-refusal");
    expect(panel).toHaveAttribute("data-reason", "missing_required_field");
    expect(panel).toHaveAttribute("data-status", "422");
    expect(screen.getByTestId("refusal-reason")).toHaveTextContent("missing_required_field");
    expect(screen.getByTestId("refusal-message").textContent).toContain(
      "missing pipeline_profile_id",
    );
    expect(screen.getByTestId("refusal-operation").textContent).toContain("create_vendor");
    expect(screen.getByTestId("refusal-missing").textContent).toContain("pipeline_profile_id");
    expect(screen.getByTestId("refusal-companion").textContent).toContain("create_profile");
    expect(screen.getByTestId("refusal-codes").textContent).toContain(
      "E_PIPELINE_PROFILE_NOT_FOUND",
    );
    // Nothing to confirm: the draft is unchanged.
    expect(screen.queryByTestId("preview-confirm")).toBeNull();
    expect(panel.textContent).toContain("The draft is unchanged");
    await user.click(screen.getByTestId("preview-cancel"));
    expect(onCancel).toHaveBeenCalled();
  });

  it("lists the remaining references of a refused delete and renders the delete choices slot", () => {
    const answer = captured.previewDeleteVendorRefused();
    setup(refused(answer, [{ op: "delete_vendor", args: { vendor_id: "vendor_merchants_row" } }]), {
      refusalActions: <div data-testid="slot-probe">choices</div>,
    });
    expect(screen.getByTestId("preview-refusal")).toHaveAttribute(
      "data-reason",
      "references_remain",
    );
    const refs = screen.getAllByTestId("refusal-reference");
    expect(refs).toHaveLength(1);
    expect(refs[0].textContent).toContain("Pop 'pop_main' links to channel");
    expect(refs[0].textContent).toContain(
      "world.pops[pop_main].channel_links[vendor_merchants_row/prod_card_acceptance].vendor_id",
    );
    expect(screen.getByTestId("slot-probe")).toBeInTheDocument();
  });

  it("shows a stale preview, blocks Confirm and offers to preview again", async () => {
    const body = captured.previewVendor().body;
    const stale = captured.applyStale().body.message!;
    const { onPreviewAgain, user } = setup(proposed(body, { stale } as Partial<PreviewState>));
    expect(screen.getByTestId("preview-stale").textContent).toContain("already applied");
    expect(screen.getByTestId("preview-confirm")).toBeDisabled();
    await user.click(screen.getByTestId("preview-again"));
    expect(onPreviewAgain).toHaveBeenCalledTimes(1);
  });

  it("offers a confirmation token only for a preview another origin proposed", async () => {
    const body = captured.previewVendor().body;
    const issue = vi.fn().mockResolvedValue("tok_123");
    const { user } = setup(proposed({ ...body, origin: "mcp" }), { onIssueConfirmToken: issue });
    await user.click(screen.getByTestId("preview-issue-token"));
    expect(await screen.findByTestId("confirm-token")).toHaveTextContent("tok_123");
  });

  it("does not offer a token for the page's own preview", () => {
    setup(proposed(captured.previewVendor().body), { onIssueConfirmToken: vi.fn() });
    expect(screen.queryByTestId("preview-issue-token")).toBeNull();
  });
});
