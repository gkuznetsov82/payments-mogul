/* Route mismatches and companion fixes in the page (spec 97 §Editor UI,
 * §Companion fixes, §Fitting kits to existing routes; acceptance criteria 24
 * and 29 as far as the page goes): whoever made the preview (an MCP host,
 * the assistant, the batch tray), the preview dialog shows the warnings and
 * the fixes, a fix is added only when the author asks, the new preview
 * replaces the old one, and Confirm applies the batch with the fix as one
 * batch that one Undo takes back.
 *
 * The service is a mocked `fetch` that answers with the flows captured on a
 * small kit-built world (fixtures/capture_preview_findings.py): an MCP host
 * opened the draft and proposed on it, and the assistant is connected.
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import { findings, onlyFix, smallService } from "./previewFindingsHarness";
import { diagnosticCodes, openView, setMode } from "./viewHarness";

afterEach(() => {
  vi.restoreAllMocks();
});

type User = ReturnType<typeof userEvent.setup>;

const UNBANK = findings.unbank().body.operations;
const FIX = onlyFix(findings.unbank().body);
const KIOSK = findings.mcpKiosk().body.operations;

/** The page, attached to the draft the process has open. */
async function start() {
  const service = smallService();
  const user = userEvent.setup();
  render(<App />);
  await screen.findByTestId("session-status");
  await waitFor(() => expect(service.callsTo("GET", "/operations")).toHaveLength(1));
  return { service, user };
}

const dialog = () => within(screen.getByTestId("preview-dialog"));

function precedes(first: Element, second: Element): boolean {
  return Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);
}

async function reviewPending(user: User, previewId: string) {
  const button = (await screen.findAllByTestId("pending-preview")).find(
    (b) => b.getAttribute("data-preview-id") === previewId,
  )!;
  await user.click(button);
  await screen.findByTestId("preview-dialog");
}

async function acceptFix(user: User) {
  await user.click(dialog().getByTestId("companion-fix-accept"));
}

/** The preview the dialog shows, by the id the service gave it. */
const shownPreviewId = () => dialog().getByTestId("preview-status").getAttribute("data-preview-id");

const batchOps = () =>
  dialog()
    .getAllByTestId("preview-operation")
    .map((li) => li.getAttribute("data-op"));

const trayOps = () =>
  screen.queryAllByTestId("batch-item").map((item) => item.getAttribute("data-op"));

/** Give one argument of the open operation form, whatever control it is. */
async function giveArgument(user: User, name: string, value: string) {
  const control = await screen.findByTestId(`arg-${name}`);
  if (control instanceof HTMLSelectElement) {
    await user.selectOptions(control, value);
  } else {
    await user.clear(control);
    await user.type(control, value);
  }
}

/** Open the form of `unbind_pop_custodian` and give its arguments. */
async function openUnbankForm(user: User) {
  setMode("edit");
  openView("world");
  const filter = await screen.findByTestId("operations-filter");
  await user.clear(filter);
  await user.type(filter, UNBANK[0].op);
  await user.click(
    screen.getAllByTestId("operation-item").find((b) => b.getAttribute("data-op") === UNBANK[0].op)!,
  );
  await screen.findByTestId("operation-form");
  for (const [name, value] of Object.entries(UNBANK[0].args)) {
    await giveArgument(user, name, String(value));
  }
}

/** Queue `unbind_pop_custodian` of the Pop through its form. */
async function queueUnbank(user: User) {
  await openUnbankForm(user);
  await user.click(screen.getByTestId("operation-form-add-to-batch"));
  await waitFor(() => expect(screen.queryByTestId("operation-form-dialog")).toBeNull());
}

/** Hold the answers to the requests whose path ends with `pathEnd` until the
 *  returned function is called: the service is slow for those, and the
 *  author goes on meanwhile. */
function holdAnswers(pathEnd: string): () => void {
  const inner = globalThis.fetch;
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) =>
    String(input).split("?")[0].endsWith(pathEnd)
      ? gate.then(() => inner(input, init))
      : inner(input, init)) as typeof fetch;
  return release;
}

describe("App: a companion fix of an MCP host's proposal", () => {
  it("is shown with its action; accepting previews the host's batch followed by the fix, and the new preview replaces the old one", async () => {
    const { service, user } = await start();
    const byHost = findings.mcpUnbank().body;
    await reviewPending(user, byHost.preview_id);

    // The host's preview: invalid by the code the fix repairs.
    expect(shownPreviewId()).toBe(byHost.preview_id);
    expect(dialog().getByTestId("preview-status").textContent).toContain("proposed by mcp");
    expect(dialog().getByTestId("preview-status")).toHaveAttribute("data-valid", "false");
    const fix = dialog().getByTestId("companion-fix");
    expect(fix).toHaveAttribute("data-code", FIX.code);
    expect(within(fix).getByTestId("companion-fix-text")).toHaveTextContent(FIX.text);
    expect(
      within(fix)
        .getAllByTestId("companion-fix-operation")
        .map((li) => li.getAttribute("data-op")),
    ).toEqual(FIX.operations.map((o) => o.op));
    // Nothing was asked of the service for the fix, and nothing was applied.
    expect(service.previewed()).toEqual([]);

    await acceptFix(user);
    await waitFor(() => expect(shownPreviewId()).toBe(findings.unbankFixed().body.preview_id));
    // One preview: the host's batch, then the fix's operations, in order.
    expect(service.previewed()).toEqual([[...UNBANK, ...FIX.operations]]);
    // The new preview: the condition is gone, so the fix is; the diagnostics are the new ones.
    expect(dialog().queryByTestId("companion-fix")).toBeNull();
    expect(dialog().getByTestId("preview-status")).toHaveAttribute("data-valid", "true");
    expect(dialog().queryByTestId("preview-errors")).toBeNull();
    expect(batchOps()).toEqual([...UNBANK, ...FIX.operations].map((o) => o.op));
    expect(dialog().getByTestId("companion-fix-accepted")).toHaveAttribute("data-code", FIX.code);
    // The batch is the author's now: it is confirmed here, not through a token for the host.
    expect(dialog().queryByTestId("preview-issue-token")).toBeNull();
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(service.unanswered).toEqual([]);
  });

  it("Confirm applies the batch with the fix as one batch, and one Undo takes all of it back", async () => {
    const { service, user } = await start();
    await reviewPending(user, findings.mcpUnbank().body.preview_id);
    await acceptFix(user);
    await waitFor(() => expect(shownPreviewId()).toBe(findings.unbankFixed().body.preview_id));

    await user.click(dialog().getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    const applied = service.callsTo("POST", "/apply");
    expect(applied).toHaveLength(1);
    expect(applied[0].body).toEqual({ preview_id: findings.unbankFixed().body.preview_id });
    // The draft the page shows is the applied one: both the batch and the fix are in it.
    expect(service.state.applied_operations).toEqual([...UNBANK, ...FIX.operations]);
    expect(service.state.undo_depth).toBe(1);
    await waitFor(() => expect(screen.getByTestId("btn-undo")).toBeEnabled());
    expect(diagnosticCodes()).not.toContain(FIX.code);

    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() => expect(service.callsTo("POST", "/undo")).toHaveLength(1));
    await waitFor(() => expect(screen.getByTestId("btn-undo")).toBeDisabled());
    expect(service.state.document.yaml_text).toBe(findings.current().body.document.yaml_text);
    expect(service.unanswered).toEqual([]);
  });

  it("is never added unasked: Confirm without it applies the host's preview as it is", async () => {
    const { service, user } = await start();
    const byHost = findings.mcpUnbank().body;
    await reviewPending(user, byHost.preview_id);
    expect(dialog().getByTestId("preview-confirm")).toBeEnabled();
    await user.click(dialog().getByTestId("preview-cancel"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.previewed()).toEqual([]);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);

    // Confirm sends the host's preview id; the fake holds no state for that
    // (it was not captured), which is the point: the page asked for exactly it.
    await reviewPending(user, byHost.preview_id);
    await user.click(dialog().getByTestId("preview-confirm"));
    await waitFor(() => expect(service.callsTo("POST", "/apply")).toHaveLength(1));
    expect(service.callsTo("POST", "/apply")[0].body).toEqual({ preview_id: byHost.preview_id });
    expect(service.previewed()).toEqual([]);
  });
});

describe("App: a route mismatch of an MCP host's proposal", () => {
  it("is a warning above the diff, and the batch can be confirmed as it is", async () => {
    const { service, user } = await start();
    const byHost = findings.mcpKiosk().body;
    const mismatch = byHost.route_mismatches[0];
    await reviewPending(user, byHost.preview_id);

    const block = dialog().getByTestId("preview-route-mismatches");
    expect(precedes(block, dialog().getByTestId("preview-operations"))).toBe(true);
    expect(precedes(block, dialog().getByTestId("diff-table"))).toBe(true);
    const row = within(block).getByTestId("route-mismatch");
    expect(row).toHaveAttribute("data-message", mismatch.message);
    expect(within(row).getByTestId("mismatch-channel").textContent).toContain(mismatch.channel.product_id);
    expect(within(row).getByTestId("mismatch-instrument").textContent).toContain(
      mismatch.instrument.product_id,
    );
    expect(within(row).getByTestId("mismatch-arriving").textContent).toBe(mismatch.arriving_ids.join(""));
    expect(within(row).getByTestId("mismatch-posted").textContent).toContain(mismatch.posted_ids[0]);
    expect(within(row).getByTestId("mismatch-consequence").textContent).toBe(
      "The purchase does not lower the balance.",
    );
    // A warning: the loader's verdict stands and Confirm is as for any valid preview.
    expect(dialog().getByTestId("preview-status")).toHaveAttribute("data-valid", "true");
    expect(dialog().queryByTestId("preview-invalid-note")).toBeNull();
    expect(dialog().queryByTestId("companion-fix")).toBeNull();
    const confirm = dialog().getByTestId("preview-confirm");
    expect(confirm).toBeEnabled();
    expect(confirm).toHaveTextContent(/^Confirm$/);
    expect(byHost.operations).toEqual(KIOSK);
    expect(service.previewed()).toEqual([]);
  });
});

describe("App: a proposal of the assistant", () => {
  it("shows the same warnings and fixes; an accepted fix joins the assistant's batch, and the mismatch stays a warning", async () => {
    const { service, user } = await start();
    const asked = findings.assistantKiosk();
    const proposal = asked.body.preview!;
    expect(proposal.companion_fixes).toHaveLength(1);
    expect(proposal.route_mismatches).toHaveLength(1);

    openView("assistant");
    await waitFor(() => expect(screen.getByTestId("assistant-input")).toBeEnabled());
    await user.type(screen.getByTestId("assistant-input"), asked.request!.text);
    await user.click(screen.getByTestId("assistant-send"));
    await screen.findByTestId("preview-dialog");

    // The preview the assistant made, in the ordinary dialog.
    expect(shownPreviewId()).toBe(proposal.preview_id);
    expect(dialog().getByTestId("preview-status").textContent).toContain("proposed by assistant");
    expect(dialog().getAllByTestId("route-mismatch")).toHaveLength(1);
    expect(dialog().getByTestId("companion-fix")).toHaveAttribute("data-code", FIX.code);
    // The panel says what the preview of that proposal holds.
    const hint = screen.getByTestId("assistant-proposal-findings");
    expect(hint).toHaveAttribute("data-route-mismatches", "1");
    expect(hint).toHaveAttribute("data-companion-fixes", "1");
    expect(hint.textContent).toContain("1 route warning, 1 companion fix");
    expect(service.previewed()).toEqual([]);

    await acceptFix(user);
    const fixed = findings.unbankKioskFixed().body;
    await waitFor(() => expect(shownPreviewId()).toBe(fixed.preview_id));
    // One preview: the assistant's batch, then the fix's operations.
    expect(service.previewed()).toEqual([[...UNBANK, ...KIOSK, ...FIX.operations]]);
    expect(dialog().queryByTestId("companion-fix")).toBeNull();
    expect(dialog().getByTestId("preview-status")).toHaveAttribute("data-valid", "true");
    // The mismatch is still there, still a warning, and Confirm is enabled.
    expect(dialog().getAllByTestId("route-mismatch")).toHaveLength(1);
    expect(dialog().getByTestId("preview-confirm")).toBeEnabled();
    expect(dialog().getByTestId("preview-confirm")).toHaveTextContent(/^Confirm$/);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(service.unanswered).toEqual([]);
  });

  it("Confirm applies the assistant's batch with the fix; Undo takes all of it back", async () => {
    const { service, user } = await start();
    const asked = findings.assistantUnbank();
    openView("assistant");
    await waitFor(() => expect(screen.getByTestId("assistant-input")).toBeEnabled());
    await user.type(screen.getByTestId("assistant-input"), asked.request!.text);
    await user.click(screen.getByTestId("assistant-send"));
    await screen.findByTestId("preview-dialog");
    expect(shownPreviewId()).toBe(asked.body.preview!.preview_id);
    // A fix and no mismatch: the panel says only what there is.
    expect(screen.getByTestId("assistant-proposal-findings").textContent).toContain(
      "1 companion fix: Review shows it",
    );

    await acceptFix(user);
    await waitFor(() => expect(shownPreviewId()).toBe(findings.unbankFixed().body.preview_id));
    expect(service.previewed()).toEqual([[...asked.body.preview!.operations, ...FIX.operations]]);
    await user.click(dialog().getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.callsTo("POST", "/apply").map((c) => c.body)).toEqual([
      { preview_id: findings.unbankFixed().body.preview_id },
    ]);
    expect(service.state.applied_operations).toEqual([...UNBANK, ...FIX.operations]);

    await waitFor(() => expect(screen.getByTestId("btn-undo")).toBeEnabled());
    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() => expect(service.callsTo("POST", "/undo")).toHaveLength(1));
    expect(service.state.undo_depth).toBe(0);
  });
});

describe("App: a companion fix of the batch tray's preview", () => {
  it("joins the tray: Cancel keeps the batch with the fix, Confirm applies both and empties the tray", async () => {
    const { service, user } = await start();
    await queueUnbank(user);
    expect(trayOps()).toEqual(UNBANK.map((o) => o.op));
    expect(service.previewed()).toEqual([]);

    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("preview-dialog");
    expect(service.previewed()).toEqual([UNBANK]);
    expect(shownPreviewId()).toBe(findings.unbank().body.preview_id);
    expect(dialog().getByTestId("companion-fix")).toHaveAttribute("data-code", FIX.code);
    // The fix is offered; the tray is as the author filled it.
    expect(trayOps()).toEqual(UNBANK.map((o) => o.op));

    await acceptFix(user);
    await waitFor(() => expect(shownPreviewId()).toBe(findings.unbankFixed().body.preview_id));
    const whole = [...UNBANK, ...FIX.operations];
    expect(service.previewed()).toEqual([UNBANK, whole]);
    expect(batchOps()).toEqual(whole.map((o) => o.op));
    // The tray is the batch the dialog shows.
    expect(trayOps()).toEqual(whole.map((o) => o.op));

    // Cancel applies nothing and keeps what the author accepted.
    await user.click(dialog().getByTestId("preview-cancel"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(trayOps()).toEqual(whole.map((o) => o.op));
    expect(screen.getByTestId("batch-preview")).toHaveTextContent(`Preview batch (${whole.length})`);

    // Previewed again, the tray sends the batch with the fix; Confirm applies it as one batch.
    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("preview-dialog");
    expect(service.previewed()).toEqual([UNBANK, whole, whole]);
    expect(dialog().queryByTestId("companion-fix")).toBeNull();
    await user.click(dialog().getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.callsTo("POST", "/apply").map((c) => c.body)).toEqual([
      { preview_id: findings.unbankFixed().body.preview_id },
    ]);
    expect(service.state.applied_operations).toEqual(whole);
    expect(screen.queryByTestId("batch-tray")).toBeNull();

    await waitFor(() => expect(screen.getByTestId("btn-undo")).toBeEnabled());
    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() => expect(service.callsTo("POST", "/undo")).toHaveLength(1));
    expect(service.state.undo_depth).toBe(0);
    expect(service.unanswered).toEqual([]);
  });
});

describe("App: a proposal of the assistant that arrives while the author has a dialog open", () => {
  /** Ask the assistant for the batch of two; its answer is held back. */
  async function askHeld(user: User) {
    const asked = findings.assistantKiosk();
    openView("assistant");
    await waitFor(() => expect(screen.getByTestId("assistant-input")).toBeEnabled());
    await user.type(screen.getByTestId("assistant-input"), asked.request!.text);
    const release = holdAnswers("/assistant/message");
    await user.click(screen.getByTestId("assistant-send"));
    return { proposal: asked.body.preview!, release };
  }

  /** The answer has arrived: the panel lists its proposal. The author may
   *  have looked at another view meanwhile; the conversation is kept. */
  async function answered(previewId: string) {
    openView("assistant");
    await waitFor(() =>
      expect(
        screen.queryAllByTestId("assistant-proposal").map((li) => li.getAttribute("data-preview-id")),
      ).toContain(previewId),
    );
  }

  it("does not replace the open preview of the tray: Confirm applies the tray's batch, and the proposal waits", async () => {
    const { service, user } = await start();
    await queueUnbank(user);
    const { proposal, release } = await askHeld(user);
    expect(proposal.operations.map((o) => o.op)).not.toEqual(UNBANK.map((o) => o.op));

    // The author previews the tray while the model is still working.
    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("preview-dialog");
    expect(shownPreviewId()).toBe(findings.unbank().body.preview_id);
    expect(batchOps()).toEqual(UNBANK.map((o) => o.op));

    // The answer arrives. The dialog the author opened is as it was.
    release();
    await answered(proposal.preview_id);
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(shownPreviewId()).toBe(findings.unbank().body.preview_id);
    expect(dialog().getByTestId("preview-status").textContent).not.toContain("proposed by assistant");
    expect(batchOps()).toEqual(UNBANK.map((o) => o.op));
    expect(trayOps()).toEqual(UNBANK.map((o) => o.op));
    // The proposal is not lost: it waits, in the list of the page and in the panel.
    expect(
      screen.getAllByTestId("pending-preview").map((b) => b.getAttribute("data-preview-id")),
    ).toContain(proposal.preview_id);
    const listed = screen
      .getAllByTestId("assistant-proposal")
      .find((li) => li.getAttribute("data-preview-id") === proposal.preview_id)!;
    expect(within(listed).getByTestId("assistant-proposal-review")).toBeEnabled();

    // Confirm applies what the dialog shows: the tray's batch (with its fix),
    // and the tray empties. Nothing of the assistant's batch was applied.
    await acceptFix(user);
    await waitFor(() => expect(shownPreviewId()).toBe(findings.unbankFixed().body.preview_id));
    await user.click(dialog().getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.callsTo("POST", "/apply").map((c) => c.body)).toEqual([
      { preview_id: findings.unbankFixed().body.preview_id },
    ]);
    expect(service.state.applied_operations).toEqual([...UNBANK, ...FIX.operations]);
    expect(screen.queryByTestId("batch-tray")).toBeNull();
    expect(service.unanswered).toEqual([]);
  });

  it("does not open over an operation form: the form keeps what was typed, and Review opens the proposal afterwards", async () => {
    const byAssistant = findings.assistantKiosk().body.preview!;
    const service = smallService({
      // The service answers a pending preview by its id, the assistant's too.
      extra: (call) =>
        call.method === "GET" && call.path.endsWith(`/preview/${byAssistant.preview_id}`)
          ? { status: 200, body: byAssistant }
          : undefined,
    });
    const user = userEvent.setup();
    render(<App />);
    await screen.findByTestId("session-status");
    await waitFor(() => expect(service.callsTo("GET", "/operations")).toHaveLength(1));

    const { proposal, release } = await askHeld(user);
    await openUnbankForm(user);
    const typed = screen.getByTestId(`arg-${Object.keys(UNBANK[0].args)[0]}`) as HTMLInputElement;
    const value = typed.value;
    expect(value).not.toBe("");

    release();
    await answered(proposal.preview_id);
    // The form is the only dialog, with what the author typed.
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    expect(screen.getAllByRole("dialog").map((d) => d.getAttribute("data-testid"))).toEqual([
      "operation-form-dialog",
    ]);
    expect((screen.getByTestId(`arg-${Object.keys(UNBANK[0].args)[0]}`) as HTMLInputElement).value).toBe(value);

    // With the form closed, the proposal is opened from the list of batches that wait.
    await user.click(screen.getByTestId("operation-form-cancel"));
    await waitFor(() => expect(screen.queryByTestId("operation-form-dialog")).toBeNull());
    await reviewPending(user, proposal.preview_id);
    expect(shownPreviewId()).toBe(proposal.preview_id);
    expect(dialog().getByTestId("preview-status").textContent).toContain("proposed by assistant");
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(service.unanswered).toEqual([]);
  });

  it("a proposal opened from the list is never the tray's: confirming it keeps the tray", async () => {
    // The tray's preview was open and cancelled; the next preview shown is a
    // proposal of another origin.
    const { service, user } = await start();
    await queueUnbank(user);
    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("preview-dialog");
    await user.click(dialog().getByTestId("preview-cancel"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    await reviewPending(user, findings.mcpUnbank().body.preview_id);
    await acceptFix(user);
    await waitFor(() => expect(shownPreviewId()).toBe(findings.unbankFixed().body.preview_id));
    // The host's batch with the fix is the author's own batch now, not the tray's.
    expect(trayOps()).toEqual(UNBANK.map((o) => o.op));
    await user.click(dialog().getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.callsTo("POST", "/apply")).toHaveLength(1);
    expect(trayOps()).toEqual(UNBANK.map((o) => o.op));
  });
});

describe("App: the tray changes while its preview is on the way", () => {
  it("the answer is the preview of the batch that was sent, not the tray's: confirming it keeps the changed tray", async () => {
    const { service, user } = await start();
    await queueUnbank(user);
    // The queued operation is opened again and previewed from its form.
    await user.click(screen.getByTestId("batch-item-edit"));
    await screen.findByTestId("operation-form");
    const release = holdAnswers("/preview");
    await user.click(screen.getByTestId("operation-form-submit"));
    await waitFor(() => expect(screen.getByTestId("operation-form-submit")).toHaveTextContent("Previewing"));
    // While the answer is on the way the author changes the operation in the tray.
    const [name] = Object.keys(UNBANK[0].args);
    await giveArgument(user, name, "pop_changed_meanwhile");
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    await waitFor(() => expect(screen.queryByTestId("operation-form-dialog")).toBeNull());
    const changed = screen.getByTestId("batch-item").getAttribute("title");
    expect(changed).toContain("pop_changed_meanwhile");

    release();
    await screen.findByTestId("preview-dialog");
    // The dialog shows the batch that was sent.
    expect(service.previewed()).toEqual([UNBANK]);
    expect(shownPreviewId()).toBe(findings.unbank().body.preview_id);
    // A fix accepted there joins that batch, not the tray.
    await acceptFix(user);
    await waitFor(() => expect(shownPreviewId()).toBe(findings.unbankFixed().body.preview_id));
    expect(screen.getAllByTestId("batch-item")).toHaveLength(1);
    expect(screen.getByTestId("batch-item").getAttribute("title")).toBe(changed);
    await user.click(dialog().getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.callsTo("POST", "/apply")).toHaveLength(1);
    // What the author changed meanwhile is still queued.
    expect(screen.getAllByTestId("batch-item")).toHaveLength(1);
    expect(screen.getByTestId("batch-item").getAttribute("title")).toBe(changed);
  });
});
