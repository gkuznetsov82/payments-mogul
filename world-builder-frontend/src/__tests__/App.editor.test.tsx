/* Editor flows of the World Builder page (spec 97 §Editor UI, acceptance
 * criteria 5, 8, 9, 15, 16; ADR-0012 decisions 20, 21), on the six views of
 * chapter 104. The service is a mocked `fetch` that answers with payloads
 * captured from the real service. What a test reads of a view it reads with
 * that view open (viewHarness.ts): the graph on Graph, the diagnostics on
 * Checks, the YAML on Draft, the chrome's menu for what the menu holds.
 */

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import type { SessionState } from "../lib/editorTypes";
import { captured, fakeService, type FakeServiceOptions } from "./editorHarness";
import {
  closeMenu,
  diagnosticCodes,
  draftYaml as yamlText,
  graphNodeIds,
  menuControl,
  openView,
  pasteYaml,
  setMode,
} from "./viewHarness";

afterEach(() => {
  vi.restoreAllMocks();
  delete (URL as unknown as Record<string, unknown>).createObjectURL;
  delete (URL as unknown as Record<string, unknown>).revokeObjectURL;
});

/** jsdom has no object URLs and cannot follow a download link: stand in for
 *  both, and record what the page hands to the browser. */
function stubDownloads() {
  const blobs: Blob[] = [];
  const fileNames: string[] = [];
  const createObjectURL = vi.fn((blob: Blob) => {
    blobs.push(blob);
    return "blob:world-builder-test";
  });
  Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    fileNames.push(this.download);
  });
  return { blobs, fileNames, createObjectURL };
}

type User = ReturnType<typeof userEvent.setup>;

async function start(options: FakeServiceOptions = {}) {
  // The page generates its forms from the catalog of the session: the one the
  // service answered for the empty draft, with no entry to pick, so every
  // argument that names a party is typed.
  const service = fakeService(options);
  const user = userEvent.setup();
  render(<App />);
  // The page asks for the templates when it mounts; the menu lists them.
  await waitFor(() =>
    expect((menuControl("select-template") as HTMLSelectElement).options.length).toBe(
      captured.templates().body.templates.length + 1,
    ),
  );
  closeMenu();
  return { service, user };
}

async function newWorld(options: FakeServiceOptions = {}) {
  const ctx = await start(options);
  await ctx.user.click(menuControl("btn-new-world"));
  await screen.findByTestId("session-status");
  // The catalog arrives with the session.
  await waitFor(() => expect(ctx.service.callsTo("GET", "/operations")).toHaveLength(1));
  return ctx;
}

/** Open the valid prototype_v0 world from pasted text. */
async function openValidWorld(options: FakeServiceOptions = {}) {
  const ctx = await start(options);
  pasteYaml("config_version: v0\n# the service is mocked\n");
  await ctx.user.click(screen.getByTestId("btn-open-text"));
  await screen.findByTestId("session-status");
  await waitFor(() => expect(ctx.service.callsTo("GET", "/operations")).toHaveLength(1));
  return ctx;
}

/** In Edit mode, open the form of one operation through the operations
 *  catalogue of World. */
async function openOperationForm(user: User, op: string) {
  setMode("edit");
  openView("world");
  const filter = await screen.findByTestId("operations-filter");
  await user.clear(filter);
  await user.type(filter, op);
  const item = screen
    .getAllByTestId("operation-item")
    .find((b) => b.getAttribute("data-op") === op)!;
  await user.click(item);
  return screen.findByTestId("operation-form");
}

const PRODUCT = {
  product_id: "prod_1",
  product_label: "First Product",
  product_class: "GenericProduct",
  pipeline_profile_id: "profile_1",
};

/** Fill the vendor's first product through the fields of its group. */
async function fillProduct(user: User, product: Partial<typeof PRODUCT>) {
  if (product.product_id) await user.type(screen.getByLabelText("product.product_id"), product.product_id);
  if (product.product_label) {
    await user.type(screen.getByLabelText("product.product_label"), product.product_label);
  }
  if (product.product_class) {
    await user.selectOptions(screen.getByLabelText("product.product_class"), product.product_class);
  }
  if (product.pipeline_profile_id) {
    await user.type(screen.getByLabelText("product.pipeline_profile_id"), product.pipeline_profile_id);
  }
}

/** Preview create_vendor from the form (the fake answers with the captured preview). */
async function previewVendor(user: User) {
  await openOperationForm(user, "create_vendor");
  await user.type(screen.getByTestId("arg-vendor_id"), "vendor_1");
  await user.type(screen.getByTestId("arg-vendor_label"), "First Vendor");
  await fillProduct(user, PRODUCT);
  // No JSON is typed: the nested product is a group of fields.
  expect(screen.getByTestId("operation-form").querySelector("textarea")).toBeNull();
  await user.click(screen.getByTestId("operation-form-submit"));
  return screen.findByTestId("preview-dialog");
}

async function applyVendor(user: User) {
  await previewVendor(user);
  await user.click(screen.getByTestId("preview-confirm"));
  await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
}

describe("App editor shell", () => {
  it("names the editor in the header and starts in Inspect with no draft", async () => {
    await start();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("v0.5_editor");
    expect(screen.getByTestId("mode-indicator")).toHaveAttribute("data-mode", "inspect");
    expect(menuControl("mode-inspect")).toHaveAttribute("data-active", "true");
    expect(menuControl("mode-edit")).toHaveAttribute("data-active", "false");
    expect(screen.getByTestId("session-none")).toBeInTheDocument();
    // Undo, Save draft and Export stay on the chrome; Close and Redo are in its menu.
    for (const id of ["btn-save-draft", "btn-export", "btn-undo"]) {
      expect(screen.getByTestId(id)).toBeDisabled();
    }
    for (const id of ["btn-close-session", "btn-redo"]) {
      expect(menuControl(id)).toBeDisabled();
    }
    closeMenu();
    expect(screen.queryByTestId("draft-banner")).toBeNull();
    // World is the view that is open, and it says that no draft is open.
    expect(screen.getByTestId("view-world")).toBeInTheDocument();
    expect(screen.getByTestId("world-empty")).toBeInTheDocument();
    // The viewer of spec 74 is all still there, on Draft. (The section
    // navigator is on World once a world is shown: App.integration.)
    openView("draft");
    for (const id of ["file-input", "btn-validate", "btn-normalize", "btn-analyze", "btn-download", "yaml-input"]) {
      expect(screen.getByTestId(id)).toBeInTheDocument();
    }
  });

  it("New world opens the blank template: diagnostics, badge and YAML come from the session", async () => {
    const { service } = await newWorld();
    expect(service.callsTo("POST", "/session/open")[0].body).toEqual({ template: "blank_v3" });
    const blank = captured.openBlank().body;
    // World is the view that opens with a draft.
    expect(screen.getByTestId("view-world")).toBeInTheDocument();
    expect(diagnosticCodes()).toEqual(["E_WORLD_MISSING_VENDOR"]);
    expect(screen.getByTestId("valid-badge")).toHaveTextContent("INVALID");
    expect(yamlText()).toBe(blank.document.yaml_text);
    expect(screen.getByTestId("yaml-input")).toHaveAttribute("readonly");
    expect(screen.getByTestId("session-label")).toHaveValue("blank_v3");
    expect(screen.getByTestId("session-revision")).toHaveTextContent("rev 0");
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "false");
    expect(screen.getByTestId("session-undo-depth")).toHaveTextContent("undo 0");
    // Nothing was validated or analyzed by the page: the session carries both reports.
    expect(service.callsTo("POST", "/validate")).toHaveLength(0);
    expect(service.callsTo("POST", "/analyze")).toHaveLength(0);
  });

  it("Open lists the templates of the service and opens the chosen one", async () => {
    const { service, user } = await start();
    const select = menuControl("select-template") as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(select.options).map((o) => o.value)).toEqual([
        "",
        ...captured.templates().body.templates,
      ]),
    );
    await user.selectOptions(select, "blank_v3");
    await screen.findByTestId("session-status");
    expect(service.callsTo("POST", "/session/open")[0].body).toEqual({ template: "blank_v3" });
  });

  it("loading a local file opens a draft from that YAML", async () => {
    const { service } = await start();
    const text = "config_version: v0\n# from a file\n";
    const file = { name: "my-world.yaml", text: () => Promise.resolve(text) };
    openView("draft");
    fireEvent.change(screen.getByTestId("file-input"), { target: { files: [file] } });
    await screen.findByTestId("session-status");
    expect(service.callsTo("POST", "/session/open")[0].body).toEqual({
      yaml_text: text,
      label: "my-world.yaml",
    });
    // The graph of the opened world is the session's.
    await waitFor(() =>
      expect(graphNodeIds()).toEqual(
        expect.arrayContaining(["vendor:vendor_alpha", "pop:pop_main"]),
      ),
    );
    expect(screen.getByTestId("valid-badge")).toHaveTextContent("VALID");
  });

  it("the operations menu is an Edit surface; the kit catalogue shows in both modes", async () => {
    await newWorld();
    // Inspect: no operation catalogue on World, no graph actions on Graph;
    // the kit catalogue is on Kits.
    expect(screen.queryByTestId("slot-operations")).toBeNull();
    openView("graph");
    expect(screen.queryByTestId("graph-actions")).toBeNull();
    openView("kits");
    expect(screen.getByTestId("slot-kits")).toBeInTheDocument();
    setMode("edit");
    expect(menuControl("mode-switch")).toHaveAttribute("data-mode", "edit");
    closeMenu();
    expect(screen.getByTestId("slot-kits")).toBeInTheDocument();
    openView("world");
    expect(await screen.findByTestId("operations-menu")).toBeInTheDocument();
    openView("graph");
    expect(screen.getByTestId("graph-actions")).toBeInTheDocument();
    setMode("inspect");
    expect(screen.queryByTestId("graph-actions")).toBeNull();
    openView("world");
    expect(screen.queryByTestId("operations-menu")).toBeNull();
  });

  it("passes the session to the extension slots", async () => {
    await newWorld();
    const blank = captured.openBlank().body;
    expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-mode", "inspect");
    openView("assistant");
    expect(await screen.findByTestId("assistant-panel")).toHaveAttribute(
      "data-session-id",
      blank.session_id,
    );
    expect(screen.getByTestId("assistant-panel")).toHaveAttribute("data-connected", "false");
  });
});

describe("preview, confirm, undo, redo (criterion 5)", () => {
  it("a preview leaves the session document, the graph and the diagnostics unchanged", async () => {
    const { service, user } = await newWorld();
    const before = yamlText();
    await previewVendor(user);
    expect(service.callsTo("POST", "/preview")[0].body).toEqual({
      operations: [
        {
          op: "create_vendor",
          args: {
            vendor_id: "vendor_1",
            vendor_label: "First Vendor",
            product: PRODUCT,
          },
        },
      ],
    });
    // The dialog shows the proposed document's own validation...
    const dialog = screen.getByTestId("preview-dialog");
    expect(
      within(dialog).getAllByTestId("preview-diagnostic").map((d) => d.getAttribute("data-code")),
    ).toEqual(["E_WORLD_MISSING_POP"]);
    expect(within(dialog).getAllByTestId("diff-row").length).toBe(2);
    // ...while the page still shows the session as it is (read view by view
    // behind the dialog, which a test can do and the author need not).
    expect(yamlText()).toBe(before);
    expect(graphNodeIds()).toEqual([]);
    expect(diagnosticCodes()).toEqual(["E_WORLD_MISSING_VENDOR"]);
    expect(screen.getByTestId("btn-undo")).toBeDisabled();
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "false");
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);

    // Cancel applies nothing.
    await user.click(screen.getByTestId("preview-cancel"));
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(yamlText()).toBe(before);
  });

  it("Confirm updates the graph, the diagnostics and the YAML, and enables Undo", async () => {
    const { service, user } = await newWorld();
    await applyVendor(user);
    expect(service.callsTo("POST", "/apply")[0].body).toEqual({
      preview_id: captured.previewVendor().body.preview_id,
    });
    const applied = captured.applyVendor().body;
    await waitFor(() =>
      expect(graphNodeIds().sort()).toEqual(
        ["pipeline_profile:profile_1", "product:vendor_1/prod_1", "vendor:vendor_1"].sort(),
      ),
    );
    openView("world");
    expect(within(screen.getByTestId("section-all")).getByText(/3 nodes/)).toBeInTheDocument();
    expect(diagnosticCodes()).toEqual(["E_WORLD_MISSING_POP"]);
    expect(yamlText()).toBe(applied.document.yaml_text);
    const undo = screen.getByTestId("btn-undo");
    expect(undo).toBeEnabled();
    expect(undo).toHaveAttribute("title", "Undo: create_profile, create_vendor");
    expect(menuControl("btn-redo")).toBeDisabled();
    closeMenu();
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "true");
    expect(screen.getByTestId("session-revision")).toHaveTextContent("rev 1");
    expect(screen.getByTestId("session-undo-depth")).toHaveTextContent("undo 1");
  });

  it("Undo restores the previous graph and YAML; Redo reapplies", async () => {
    const { user } = await newWorld();
    const blankYaml = yamlText();
    await applyVendor(user);
    await waitFor(() => expect(graphNodeIds()).toHaveLength(3));

    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() => expect(graphNodeIds()).toEqual([]));
    expect(yamlText()).toBe(blankYaml);
    expect(diagnosticCodes()).toEqual(["E_WORLD_MISSING_VENDOR"]);
    expect(screen.getByTestId("btn-undo")).toBeDisabled();
    const redo = menuControl("btn-redo");
    expect(redo).toBeEnabled();
    expect(redo).toHaveAttribute("title", "Redo: create_profile, create_vendor");

    await user.click(redo);
    await waitFor(() => expect(graphNodeIds()).toHaveLength(3));
    expect(menuControl("btn-redo")).toBeDisabled();
    closeMenu();
    expect(screen.getByTestId("btn-undo")).toBeEnabled();
  });

  it("a refused batch is shown in the preview dialog and the form can be reopened with its arguments", async () => {
    const { service, user } = await newWorld({
      preview: () => captured.previewRefusedMissingField(),
    });
    await openOperationForm(user, "create_vendor");
    await user.type(screen.getByTestId("arg-vendor_id"), "vendor_1");
    await user.type(screen.getByTestId("arg-vendor_label"), "First Vendor");
    await fillProduct(user, {
      product_id: "prod_1",
      product_label: "First Product",
      product_class: "GenericProduct",
    });
    await user.click(screen.getByTestId("operation-form-submit"));
    const refusal = await screen.findByTestId("preview-refusal");
    expect(refusal).toHaveAttribute("data-reason", "missing_required_field");
    expect(screen.getByTestId("refusal-missing").textContent).toContain("pipeline_profile_id");
    expect(screen.queryByTestId("preview-confirm")).toBeNull();
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(diagnosticCodes()).toEqual(["E_WORLD_MISSING_VENDOR"]);

    await user.click(screen.getByTestId("preview-edit"));
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    expect(await screen.findByTestId("arg-vendor_id")).toHaveValue("vendor_1");
    // The nested arguments are back in their fields.
    expect(screen.getByLabelText("product.product_id")).toHaveValue("prod_1");
    expect(screen.getByLabelText("product.product_label")).toHaveValue("First Product");
    expect(screen.getByLabelText("product.product_class")).toHaveValue("GenericProduct");
    expect(screen.getByLabelText("product.pipeline_profile_id")).toHaveValue("");
  });

  it("a stale preview on Confirm is shown, and Preview again previews the same batch", async () => {
    const { service, user } = await newWorld({
      extra: (c) => (c.path.endsWith("/apply") ? captured.applyStale() : undefined),
    });
    await previewVendor(user);
    await user.click(screen.getByTestId("preview-confirm"));
    expect(await screen.findByTestId("preview-stale")).toHaveTextContent("preview again");
    expect(screen.getByTestId("session-revision")).toHaveTextContent("rev 0");
    const first = service.callsTo("POST", "/preview")[0].body;
    await user.click(screen.getByTestId("preview-again"));
    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(2));
    expect(service.callsTo("POST", "/preview")[1].body).toEqual(first);
    await waitFor(() => expect(screen.queryByTestId("preview-stale")).toBeNull());
    expect(screen.getByTestId("preview-confirm")).toBeEnabled();
  });

  it("a refused delete offers the guided paths, and the chosen path is previewed as one batch", async () => {
    const { service, user } = await openValidWorld({
      preview: (operations) =>
        operations[0].args.on_reference === "cascade"
          ? captured.previewDeleteVendorCascade()
          : captured.previewDeleteVendorRefused(),
    });
    await openOperationForm(user, "delete_vendor");
    await user.type(screen.getByTestId("arg-vendor_id"), "vendor_merchants_row");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(await screen.findByTestId("preview-refusal")).toHaveAttribute(
      "data-reason",
      "references_remain",
    );
    expect(screen.getAllByTestId("refusal-reference")).toHaveLength(1);
    // Nothing was removed by the refusal.
    expect(graphNodeIds()).toContain("vendor:vendor_merchants_row");

    await user.click(within(screen.getByTestId("delete-dialog")).getByTestId("delete-cascade"));
    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(2));
    expect(service.callsTo("POST", "/preview")[1].body).toEqual({
      operations: [
        { op: "delete_vendor", args: { vendor_id: "vendor_merchants_row", on_reference: "cascade" } },
      ],
    });
    // The path is previewed, listing what it removes; nothing is applied yet.
    expect((await screen.findAllByTestId("removed-row")).length).toBe(3);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(graphNodeIds()).toContain("vendor:vendor_merchants_row");
  });
});

describe("draft banner and export gate (criteria 8, 9)", () => {
  it("shows the draft banner while the session has hard errors, and Export is refused with them", async () => {
    const { service, user } = await newWorld();
    const banner = screen.getByTestId("draft-banner");
    expect(banner).toHaveAttribute("data-error-count", "1");
    expect(banner.textContent).toContain("can be edited");
    expect(banner.textContent).toContain("cannot be exported");

    const { createObjectURL } = stubDownloads();
    await user.click(screen.getByTestId("btn-export"));
    const refusal = await screen.findByTestId("export-refusal");
    expect(refusal).toHaveAttribute("data-reason", "export_refused");
    expect(refusal.textContent).toContain("cannot be exported until the loader accepts it");
    expect(
      within(refusal).getAllByTestId("export-error").map((e) => e.getAttribute("data-code")),
    ).toEqual(["E_WORLD_MISSING_VENDOR"]);
    expect(service.callsTo("POST", "/export")).toHaveLength(1);
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(screen.queryByTestId("export-result")).toBeNull();
  });

  it("a valid session has no banner, and Export downloads the normalized YAML", async () => {
    const { service, user } = await openValidWorld();
    expect(service.callsTo("POST", "/session/open")[0].body).toEqual({
      yaml_text: "config_version: v0\n# the service is mocked\n",
    });
    expect(screen.queryByTestId("draft-banner")).toBeNull();
    expect(screen.getByTestId("valid-badge")).toHaveTextContent("VALID");

    const { blobs, fileNames, createObjectURL } = stubDownloads();
    await user.click(screen.getByTestId("btn-export"));
    expect(await screen.findByTestId("export-result")).toBeInTheDocument();
    expect(screen.queryByTestId("export-refusal")).toBeNull();
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(blobs[0].size).toBe(
      new Blob([captured.exportOk().body.normalized_yaml]).size,
    );
    // The file is named after the draft.
    expect(fileNames).toEqual(["prototype_v0.yaml"]);
  });

  it("never shows VALID when the session's validation is not valid, whatever else says so", async () => {
    // A state no service should send: every convenience flag says valid, the
    // loader's report does not. The page reads the report.
    const contradictory: SessionState = captured.openValid().body;
    contradictory.validation = captured.openBlank().body.validation;
    expect(contradictory.valid).toBe(true);
    expect(contradictory.exportable).toBe(true);
    expect(contradictory.analysis.valid).toBe(true);
    expect(contradictory.validation.valid).toBe(false);
    const { user } = await start({
      extra: (c) => {
        if (c.method === "POST" && c.path === "/session/open") return { status: 200, body: contradictory };
        // The viewer endpoints answer "valid" for the same text.
        if (c.path === "/validate") {
          return { status: 200, body: { valid: true, errors: [], warnings: [], schema_version: "v0", pipeline_schema_version: null } };
        }
        if (c.path === "/analyze") return { status: 200, body: contradictory.analysis };
        return undefined;
      },
    });
    await user.click(menuControl("btn-new-world"));
    await screen.findByTestId("session-status");
    expect(screen.getByTestId("valid-badge")).toHaveTextContent("INVALID");
    expect(screen.getByTestId("valid-badge")).toHaveAttribute("data-valid", "false");
    expect(screen.getByTestId("draft-banner")).toBeInTheDocument();
    // The loader's error is listed although the analysis did not repeat it.
    expect(diagnosticCodes()).toContain("E_WORLD_MISSING_VENDOR");

    // A viewer run on the same text cannot turn the badge green either.
    openView("draft");
    await user.click(screen.getByTestId("btn-validate"));
    await waitFor(() => expect(screen.getByText(/last: validate/)).toBeInTheDocument());
    expect(screen.getByTestId("valid-badge")).toHaveTextContent("INVALID");
    expect(screen.queryByText("VALID", { selector: ".wb-badge-ok" })).toBeNull();
  });
});

describe("save and reopen a draft (criterion 15)", () => {
  it("Save draft writes the draft, hard errors included, and clears the dirty marker", async () => {
    const { service, user } = await newWorld();
    await applyVendor(user);
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "true");
    const label = screen.getByTestId("session-label");
    await user.clear(label);
    await user.type(label, "first steps");
    await user.click(screen.getByTestId("btn-save-draft"));
    const result = await screen.findByTestId("save-result");
    expect(service.callsTo("POST", "/save")[0].body).toEqual({ label: "first steps" });
    expect(result).toHaveAttribute("data-valid", "false");
    expect(result.textContent).toContain(captured.saveInvalid().body.draft_id as string);
    expect(result.textContent).toContain("E_WORLD_MISSING_POP");
    await waitFor(() =>
      expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "false"),
    );
    // Saved, still invalid: the banner stays and so does the export gate.
    expect(screen.getByTestId("draft-banner")).toBeInTheDocument();
  });

  it("Save draft sends no label when it was not changed", async () => {
    const { service, user } = await newWorld();
    await user.click(screen.getByTestId("btn-save-draft"));
    await screen.findByTestId("save-result");
    expect(service.callsTo("POST", "/save")[0].body).toEqual({});
  });

  it("Reopen draft lists the drafts with their valid flag and opens an invalid one with its hard errors", async () => {
    const { service, user } = await start();
    await user.click(menuControl("btn-reopen-draft"));
    const dialog = await screen.findByTestId("drafts-dialog");
    const rows = await within(dialog).findAllByTestId("draft-row");
    const listing = captured.drafts().body.drafts as { draft_id: string; label: string }[];
    expect(rows.map((r) => r.getAttribute("data-draft-id"))).toEqual(listing.map((d) => d.draft_id));
    expect(rows[0]).toHaveAttribute("data-valid", "false");
    expect(rows[0].textContent).toContain("first steps");

    await user.click(within(rows[0]).getByTestId("draft-open"));
    await screen.findByTestId("session-status");
    expect(screen.queryByTestId("drafts-dialog")).toBeNull();
    expect(service.callsTo("POST", "/session/open")[0].body).toEqual({
      draft_id: listing[0].draft_id,
    });
    // The reopened session shows the same hard errors, its graph and its undo history.
    expect(diagnosticCodes()).toEqual(["E_WORLD_MISSING_POP"]);
    expect(screen.getByTestId("draft-banner")).toBeInTheDocument();
    expect(screen.getByTestId("valid-badge")).toHaveTextContent("INVALID");
    await waitFor(() => expect(graphNodeIds()).toContain("vendor:vendor_1"));
    expect(screen.getByTestId("btn-undo")).toBeEnabled();
    expect(screen.getByTestId("session-label")).toHaveValue("first steps");

    // Export of that draft is still refused.
    await user.click(screen.getByTestId("btn-export"));
    expect(await screen.findByTestId("export-refusal")).toBeInTheDocument();
  });
});

describe("closing a dirty session (criterion 16)", () => {
  it("Close on a clean session closes it and keeps the text for the viewer", async () => {
    const { service, user } = await newWorld();
    const text = yamlText();
    await user.click(menuControl("btn-close-session"));
    await screen.findByTestId("session-none");
    expect(screen.queryByTestId("dirty-dialog")).toBeNull();
    expect(service.closed).toHaveLength(1);
    // Closing the draft returns the page to World.
    expect(screen.getByTestId("view-world")).toBeInTheDocument();
    expect(yamlText()).toBe(text);
    expect(screen.getByTestId("yaml-input")).not.toHaveAttribute("readonly");
    expect(screen.getByTestId("valid-badge")).toHaveTextContent("no run");
  });

  it("Close on a dirty session asks; Cancel leaves the session open", async () => {
    const { service, user } = await newWorld();
    await applyVendor(user);
    await user.click(menuControl("btn-close-session"));
    const dialog = await screen.findByTestId("dirty-dialog");
    expect(within(dialog).getByTestId("dirty-save")).toBeInTheDocument();
    expect(within(dialog).getByTestId("dirty-discard")).toBeInTheDocument();
    await user.click(within(dialog).getByTestId("dirty-cancel"));
    expect(screen.queryByTestId("dirty-dialog")).toBeNull();
    expect(screen.getByTestId("session-status")).toBeInTheDocument();
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "true");
    expect(service.closed).toHaveLength(0);
    expect(graphNodeIds()).toContain("vendor:vendor_1");
  });

  it("Save in the dialog saves the draft and closes", async () => {
    const { service, user } = await newWorld();
    await applyVendor(user);
    await user.click(menuControl("btn-close-session"));
    await user.click(await screen.findByTestId("dirty-save"));
    await screen.findByTestId("session-none");
    expect(service.closed).toEqual([
      { sessionId: captured.openBlank().body.session_id, onDirty: "save" },
    ]);
    expect(screen.queryByTestId("dirty-dialog")).toBeNull();
  });

  it("New world while dirty asks first; Discard closes and then opens the new world", async () => {
    const { service, user } = await newWorld();
    await applyVendor(user);
    await user.click(menuControl("btn-new-world"));
    await screen.findByTestId("dirty-dialog");
    // Nothing new was opened while the question is open.
    expect(service.callsTo("POST", "/session/open")).toHaveLength(1);
    await user.click(screen.getByTestId("dirty-discard"));
    await waitFor(() => expect(service.callsTo("POST", "/session/open")).toHaveLength(2));
    expect(service.closed).toEqual([
      { sessionId: captured.openBlank().body.session_id, onDirty: "discard" },
    ]);
    await waitFor(() => expect(graphNodeIds()).toEqual([]));
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "false");
    expect(screen.queryByTestId("dirty-dialog")).toBeNull();
  });

  it("Load YAML while dirty asks; after Cancel the file input is empty and the same file can be chosen again", async () => {
    const { service, user } = await newWorld();
    await applyVendor(user);
    openView("draft");
    const input = screen.getByTestId("file-input") as HTMLInputElement;
    const text = "config_version: v0\n# from a file\n";
    // jsdom's File cannot be read as text; the page reads it through `text()`.
    const file = Object.assign(new File([text], "my-world.yaml", { type: "application/yaml" }), {
      text: () => Promise.resolve(text),
    });
    // `upload` does what a browser does: choosing the files the input
    // already holds is no change, and sends no event.
    await user.upload(input, file);
    const dialog = await screen.findByTestId("dirty-dialog");
    expect(dialog).toHaveTextContent("Loading my-world.yaml replaces it.");
    await user.click(within(dialog).getByTestId("dirty-cancel"));
    expect(screen.queryByTestId("dirty-dialog")).toBeNull();
    expect(service.callsTo("POST", "/session/open")).toHaveLength(1);
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "true");
    // Nothing was loaded, and the input does not show a file.
    expect(input.value).toBe("");
    expect(input.files).toHaveLength(0);

    // The same file again: the question is asked again, and Discard loads it.
    await user.upload(input, file);
    await user.click(await screen.findByTestId("dirty-discard"));
    await waitFor(() => expect(service.callsTo("POST", "/session/open")).toHaveLength(2));
    expect(service.callsTo("POST", "/session/open")[1].body).toEqual({
      yaml_text: text,
      label: "my-world.yaml",
    });
  });

  it("Open and Reopen while dirty ask too, and Cancel keeps the draft", async () => {
    const { service, user } = await newWorld();
    await applyVendor(user);
    await user.selectOptions(menuControl("select-template"), "v3_pipeline_full");
    await user.click(await screen.findByTestId("dirty-cancel"));
    expect(service.callsTo("POST", "/session/open")).toHaveLength(1);

    await user.click(menuControl("btn-reopen-draft"));
    const rows = await screen.findAllByTestId("draft-row");
    await user.click(within(rows[0]).getByTestId("draft-open"));
    await user.click(await screen.findByTestId("dirty-cancel"));
    expect(service.callsTo("POST", "/session/open")).toHaveLength(1);
    expect(service.closed).toHaveLength(0);
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "true");
  });

  it("registers the browser's leave prompt only while the session is dirty", async () => {
    const { user } = await newWorld();
    const leave = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    expect(leave()).toBe(false);
    await applyVendor(user);
    expect(leave()).toBe(true);
    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() =>
      expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "false"),
    );
    expect(leave()).toBe(false);
  });
});

describe("proposals from another origin", () => {
  it("lists a waiting preview and opens it for review", async () => {
    const body = { ...captured.previewVendor().body, origin: "mcp" };
    const withPending: SessionState = captured.openBlank().body;
    withPending.pending_previews = [
      {
        preview_id: body.preview_id,
        origin: "mcp",
        base_revision: 0,
        operations: ["create_profile", "create_vendor"],
        valid: false,
      },
    ];
    const { service, user } = await start({
      extra: (c) => {
        if (c.method === "POST" && c.path === "/session/open") return { status: 200, body: withPending };
        if (c.method === "GET" && c.path.includes("/preview/")) return { status: 200, body };
        return undefined;
      },
    });
    await user.click(menuControl("btn-new-world"));
    const waiting = await screen.findByTestId("pending-preview");
    expect(waiting.textContent).toContain("create_profile, create_vendor");
    expect(waiting.textContent).toContain("mcp");
    await user.click(waiting);
    const dialog = await screen.findByTestId("preview-dialog");
    expect(service.callsTo("GET", `/preview/${body.preview_id}`)).toHaveLength(1);
    expect(within(dialog).getByTestId("preview-status").textContent).toContain("proposed by mcp");
    // The user confirms here, or hands the host a token; nothing is applied on its own.
    expect(within(dialog).getByTestId("preview-confirm")).toBeEnabled();
    expect(within(dialog).getByTestId("preview-issue-token")).toBeInTheDocument();
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
  });
});
