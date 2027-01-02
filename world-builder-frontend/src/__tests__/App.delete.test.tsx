/* The guided delete, the graph actions and the diagnostics of the World
 * Builder page, end to end (spec 97 §Delete, §Editor UI; ADR-0012 decisions
 * 22, 26 and 27; acceptance criteria 7, 19 and 28, UI side), a delete inside
 * a batch of two operations included, on the six views of chapter 104: the
 * graph actions are on Graph, the operation catalogue on World, the
 * diagnostics on Checks, the YAML on Draft. The service is a mocked `fetch` that
 * answers with payloads captured from the real service (deleteHarness.ts).
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import type { SessionState } from "../lib/editorTypes";
import {
  CHANNEL_LINK_PATH,
  deleteCaptured,
  deleteService,
  GIFT_LINK_PATH,
  LAST_PRODUCT_THEN_ANOTHER,
  type DeleteFamily,
} from "./deleteHarness";
import { captured } from "./editorHarness";
import {
  checkRows,
  closeMenu,
  diagnosticCodes,
  draftYaml as yamlText,
  graphNodeIds,
  menuControl,
  openView,
  pasteYaml,
  pressGraphNode,
  setMode,
} from "./viewHarness";

afterEach(() => {
  vi.restoreAllMocks();
});

type User = ReturnType<typeof userEvent.setup>;

const GIFT_NODE = "product:vendor_alpha/prod_gift_alpha";
const DELETE_GIFT = { product_id: "prod_gift_alpha", vendor_id: "vendor_alpha" };

/** The codes the page lists for a session state: the analysis diagnostics,
 *  then what only the loader reported. */
function codesOf(state: SessionState): string[] {
  const { analysis, validation } = state;
  const key = (d: { severity: string; code: string; path: string | null; message: string }) =>
    `${d.severity}|${d.code}|${d.path ?? ""}|${d.message}`;
  const listed = [...analysis.errors, ...analysis.warnings, ...analysis.unresolved_refs];
  const seen = new Set(listed.map(key));
  for (const d of [...validation.errors, ...validation.warnings]) {
    if (!seen.has(key(d))) listed.push(d);
  }
  return listed.map((d) => d.code);
}

/** Open the captured world as a draft from pasted text. */
async function openWorld(family: DeleteFamily = "product") {
  const service = deleteService(family);
  const user = userEvent.setup();
  render(<App />);
  await waitFor(() =>
    expect((menuControl("select-template") as HTMLSelectElement).options.length).toBe(
      captured.templates().body.templates.length + 1,
    ),
  );
  closeMenu();
  pasteYaml("config_version: v0\n# the service is mocked\n");
  await user.click(screen.getByTestId("btn-open-text"));
  await screen.findByTestId("session-status");
  await waitFor(() => expect(service.callsTo("GET", "/operations")).toHaveLength(1));
  await waitFor(() => expect(graphNodeIds().length).toBeGreaterThan(0));
  return { service, user };
}

/** Edit mode, with Graph open: the graph actions are there. */
async function editMode(_user: User) {
  setMode("edit");
  openView("graph");
  await screen.findByTestId("graph-actions");
}

/** Select a node on Graph, as a click on it does. */
async function selectNode(nodeId: string) {
  pressGraphNode(nodeId);
  await waitFor(() =>
    expect(screen.getByTestId("graph-selection-actions")).toHaveAttribute("data-node-id", nodeId),
  );
}

function graphAction(op: string): HTMLElement {
  openView("graph");
  const found = screen.getAllByTestId("graph-action").find((b) => b.getAttribute("data-op") === op);
  if (!found) throw new Error(`no graph action for '${op}'`);
  return found;
}

/** Edit mode, the linked product selected, Delete pressed: the delete dialog. */
async function refusedDeleteOfGift(family: DeleteFamily = "product") {
  const ctx = await openWorld(family);
  await editMode(ctx.user);
  await selectNode(GIFT_NODE);
  await ctx.user.click(graphAction("delete_product"));
  const dialog = await screen.findByTestId("delete-dialog");
  return { ...ctx, dialog };
}

function previewBodies(service: ReturnType<typeof deleteService>) {
  return service.callsTo("POST", "/preview").map((c) => c.body);
}

/** The picker of the new target of the one listed reference. */
function rebindPicker(): HTMLInputElement {
  return screen.getByTestId("delete-rebind-target") as HTMLInputElement;
}

/** Open a picker and choose the entry with this id from its list. */
async function chooseFrom(user: User, input: HTMLElement, id: string) {
  await user.click(input);
  const list = document.getElementById(input.getAttribute("aria-controls") ?? "");
  if (!list) throw new Error("the picker shows no list");
  const option = within(list)
    .getAllByRole("option")
    .find((el) => el.getAttribute("data-value") === id);
  if (!option) throw new Error(`the picker does not offer '${id}'`);
  await user.click(option);
}

/** Open the form of an operation from the operation catalogue of World. */
async function openForm(user: User, op: string) {
  openView("world");
  const filter = await screen.findByTestId("operations-filter");
  await user.clear(filter);
  await user.type(filter, op);
  await user.click(
    screen.getAllByTestId("operation-item").find((b) => b.getAttribute("data-op") === op)!,
  );
  await screen.findByTestId("operation-form");
}

describe("guided delete (criterion 7)", () => {
  it("a delete refused while a Pop link names the product opens the dialog with that link", async () => {
    const { service, dialog } = await refusedDeleteOfGift();
    // The delete was previewed with the default on_reference: nothing chosen yet.
    expect(previewBodies(service)).toEqual([
      { operations: [{ op: "delete_product", args: DELETE_GIFT }] },
    ]);
    expect(screen.getByTestId("preview-refusal")).toHaveAttribute("data-reason", "references_remain");
    expect(dialog).toHaveAttribute("data-op", "delete_product");
    expect(dialog.textContent).toContain("1 reference remains");
    const rows = within(dialog).getAllByTestId("delete-reference");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveAttribute("data-kind", "product_link");
    expect(rows[0].textContent).toContain(GIFT_LINK_PATH);
    expect(rows[0].textContent).toContain("Pop 'pop_main' links to instrument");
    for (const id of ["delete-cancel", "delete-rebind", "delete-remove-dependents", "delete-cascade"]) {
      expect(within(dialog).getByTestId(id)).toBeInTheDocument();
    }
    // The reference has its picker, and the rebind targets come from the open
    // draft: the other products the catalog lists. No JSON is typed.
    const target = within(dialog).getByTestId("delete-rebind-target");
    expect(within(dialog).getByLabelText(`rebind ${GIFT_LINK_PATH} to`)).toBe(target);
    expect(target).toHaveAttribute("data-entries", "3");
    expect(dialog.querySelector("textarea")).toBeNull();
    // Nothing was removed.
    expect(graphNodeIds()).toContain(GIFT_NODE);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(screen.queryByTestId("preview-confirm")).toBeNull();
  });

  it("Remove dependents is previewed, lists the link it removes, Confirm applies and Undo restores", async () => {
    const { service, user, dialog } = await refusedDeleteOfGift();
    const before = yamlText();
    const openCodes = codesOf(deleteCaptured.open().body);
    expect(diagnosticCodes()).toEqual(openCodes);

    await user.click(within(dialog).getByTestId("delete-remove-dependents"));
    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(2));
    expect(previewBodies(service)[1]).toEqual({
      operations: [
        { op: "delete_product", args: { ...DELETE_GIFT, on_reference: "remove_dependents" } },
      ],
    });

    // The chosen path opens in the ordinary preview dialog and waits for Confirm.
    const removed = await screen.findAllByTestId("removed-row");
    expect(screen.queryByTestId("delete-dialog")).toBeNull();
    expect(removed).toHaveLength(2);
    const link = removed.find((r) => r.textContent?.includes("product_link"))!;
    expect(link.textContent).toContain(GIFT_LINK_PATH);
    expect(link.textContent).toContain("names the deleted product 'vendor_alpha/prod_gift_alpha'");
    expect(removed.map((r) => r.textContent).join(" ")).toContain(
      "world.vendor_agents[vendor_alpha].products[prod_gift_alpha]",
    );
    // The dialog shows the proposed document's diagnostics; the page still the session's.
    const preview = deleteCaptured.productRemoveDependents().body;
    expect(
      within(screen.getByTestId("preview-dialog"))
        .getAllByTestId("preview-diagnostic")
        .map((d) => d.getAttribute("data-code")),
    ).toEqual([...preview.validation.errors, ...preview.validation.warnings].map((d) => d.code));
    expect(diagnosticCodes()).toEqual(openCodes);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(graphNodeIds()).toContain(GIFT_NODE);
    expect(yamlText()).toBe(before);

    // Confirm applies that batch.
    await user.click(screen.getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.callsTo("POST", "/apply")[0].body).toEqual({ preview_id: preview.preview_id });
    const applied = deleteCaptured.productApplied().body;
    await waitFor(() => expect(graphNodeIds()).not.toContain(GIFT_NODE));
    expect(yamlText()).toBe(applied.document.yaml_text);
    expect(yamlText()).not.toContain("prod_gift_alpha");
    // The diagnostics list is the new session's.
    expect(diagnosticCodes()).toEqual(codesOf(applied));
    expect(diagnosticCodes()).not.toEqual(openCodes);
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "true");
    const undo = screen.getByTestId("btn-undo");
    expect(undo).toBeEnabled();
    expect(undo).toHaveAttribute("title", "Undo: delete_product");

    // Undo restores the product and the link.
    await user.click(undo);
    await waitFor(() => expect(graphNodeIds()).toContain(GIFT_NODE));
    expect(yamlText()).toBe(before);
    expect(yamlText()).toContain("product_id: prod_gift_alpha\n      known: true");
    expect(diagnosticCodes()).toEqual(openCodes);
  });

  it("Cancel leaves the session unchanged", async () => {
    const { service, user, dialog } = await refusedDeleteOfGift();
    const before = yamlText();
    await user.click(within(dialog).getByTestId("delete-cancel"));
    expect(screen.queryByTestId("delete-dialog")).toBeNull();
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    expect(service.callsTo("POST", "/preview")).toHaveLength(1);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(yamlText()).toBe(before);
    expect(graphNodeIds()).toContain(GIFT_NODE);
    expect(screen.getByTestId("session-revision")).toHaveTextContent("rev 0");
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "false");
    expect(screen.getByTestId("btn-undo")).toBeDisabled();
  });

  it("the same dialog opens when the delete is previewed from the operation form", async () => {
    const { service, user } = await openWorld();
    await editMode(user);
    openView("world");
    const filter = await screen.findByTestId("operations-filter");
    await user.type(filter, "delete_product");
    await user.click(
      screen.getAllByTestId("operation-item").find((b) => b.getAttribute("data-op") === "delete_product")!,
    );
    await screen.findByTestId("operation-form");
    await user.type(screen.getByTestId("arg-product_id"), "prod_gift_alpha");
    await user.click(screen.getByTestId("operation-form-submit"));
    const dialog = await screen.findByTestId("delete-dialog");
    expect(within(dialog).getAllByTestId("delete-reference")).toHaveLength(1);
    expect(previewBodies(service)[0]).toEqual({
      operations: [{ op: "delete_product", args: { product_id: "prod_gift_alpha" } }],
    });
  });
});

describe("guided delete: cascade", () => {
  it("paths that cannot be used are shown disabled with the reason; Cascade is previewed, confirmed and undone", async () => {
    const { service, user } = await openWorld("calendar");
    await editMode(user);
    await selectNode("calendar:cal_main");
    const before = yamlText();
    await user.click(graphAction("delete_calendar"));
    const dialog = await screen.findByTestId("delete-dialog");
    expect(within(dialog).getByTestId("delete-reference")).toHaveAttribute(
      "data-path",
      "regions[region_home].calendar_id",
    );
    expect(within(dialog).queryByTestId("delete-attempt-error")).toBeNull();

    // A region cannot stand without its calendar and the draft has no other
    // calendar: the dialog says so before the author chooses.
    const removeDependents = within(dialog).getByTestId("delete-remove-dependents");
    expect(removeDependents).toBeDisabled();
    expect(removeDependents).toHaveAttribute("data-unavailable", "true");
    expect(within(dialog).getByTestId("delete-rebind")).toBeDisabled();
    const reasons = within(dialog).getAllByTestId("delete-unavailable-reason");
    expect(reasons.map((r) => r.getAttribute("data-path"))).toEqual(["rebind", "remove_dependents"]);
    expect(reasons[1].textContent).toContain("no dependent row to remove");
    await user.click(removeDependents);
    expect(service.callsTo("POST", "/preview")).toHaveLength(1);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(yamlText()).toBe(before);

    // The cascade can be used, and says what else it deletes.
    expect(within(dialog).getByTestId("delete-cascade")).toHaveTextContent(
      "Cascade: also delete region 'region_home'",
    );
    await user.click(screen.getByTestId("delete-cascade"));
    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(2));
    expect(previewBodies(service)[1]).toEqual({
      operations: [{ op: "delete_calendar", args: { calendar_id: "cal_main", on_reference: "cascade" } }],
    });
    const removed = await screen.findAllByTestId("removed-row");
    // Every entity the cascade removes is listed before Confirm.
    expect(removed.map((r) => r.textContent).join(" | ")).toContain("calendars[cal_main]");
    expect(removed.map((r) => r.textContent).join(" | ")).toContain("regions[region_home]");
    expect(removed.map((r) => r.textContent).join(" | ")).toContain(
      "world.vendor_agents[vendor_alpha].region_id",
    );
    expect(removed).toHaveLength(deleteCaptured.calendarCascade().body.removed.length);
    expect(screen.queryByTestId("delete-dialog")).toBeNull();
    expect(graphNodeIds()).toEqual(expect.arrayContaining(["calendar:cal_main", "region:region_home"]));
    expect(yamlText()).toBe(before);

    await user.click(screen.getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    await waitFor(() => expect(graphNodeIds()).not.toContain("calendar:cal_main"));
    expect(graphNodeIds()).not.toContain("region:region_home");
    expect(yamlText()).toBe(deleteCaptured.calendarApplied().body.document.yaml_text);
    expect(screen.getByTestId("btn-undo")).toHaveAttribute("title", "Undo: delete_calendar");

    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() =>
      expect(graphNodeIds()).toEqual(expect.arrayContaining(["calendar:cal_main", "region:region_home"])),
    );
    expect(yamlText()).toBe(before);
  });
});

describe("guided delete: a vendor's last product (criterion 28)", () => {
  const CHANNEL_NODE = "product:vendor_merchants_row/prod_card_acceptance";
  const MERCHANTS_NODE = "vendor:vendor_merchants_row";
  const DELETE_CHANNEL = { product_id: "prod_card_acceptance", vendor_id: "vendor_merchants_row" };

  it("the dialog offers the cascade, which also deletes the vendor, and shows the other paths as unavailable", async () => {
    const { service, user } = await openWorld("channel");
    await editMode(user);
    await selectNode(CHANNEL_NODE);
    await user.click(graphAction("delete_product"));
    const dialog = await screen.findByTestId("delete-dialog");
    expect(previewBodies(service)).toEqual([
      { operations: [{ op: "delete_product", args: DELETE_CHANNEL }] },
    ]);
    expect(within(dialog).getByTestId("delete-reference")).toHaveAttribute("data-path", CHANNEL_LINK_PATH);

    // Rebind and remove dependents are there, disabled, each with the reason.
    for (const id of ["delete-rebind", "delete-remove-dependents"]) {
      const button = within(dialog).getByTestId(id);
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("data-unavailable", "true");
    }
    const reasons = within(dialog).getAllByTestId("delete-unavailable-reason");
    expect(reasons.map((r) => r.getAttribute("data-path"))).toEqual(["rebind", "remove_dependents"]);
    for (const reason of reasons) {
      expect(reason.textContent).toContain(
        "'prod_card_acceptance' is the last product of vendor 'vendor_merchants_row'",
      );
    }
    expect(within(dialog).queryByTestId("delete-rebind-target")).toBeNull();
    // The cascade says that it also deletes the vendor.
    const cascade = within(dialog).getByTestId("delete-cascade");
    expect(cascade).toBeEnabled();
    expect(cascade).toHaveTextContent("Cascade: also delete vendor 'vendor_merchants_row'");
    // Nothing was removed.
    expect(graphNodeIds()).toEqual(expect.arrayContaining([CHANNEL_NODE, MERCHANTS_NODE]));
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(screen.queryByTestId("preview-confirm")).toBeNull();
  });

  it("the cascade preview lists the vendor; Confirm removes both and Undo restores both", async () => {
    const { service, user } = await openWorld("channel");
    await editMode(user);
    await selectNode(CHANNEL_NODE);
    const before = yamlText();
    await user.click(graphAction("delete_product"));
    const dialog = await screen.findByTestId("delete-dialog");

    // The chosen path is previewed before any confirm.
    await user.click(within(dialog).getByTestId("delete-cascade"));
    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(2));
    expect(previewBodies(service)[1]).toEqual({
      operations: [{ op: "delete_product", args: { ...DELETE_CHANNEL, on_reference: "cascade" } }],
    });
    const removed = await screen.findAllByTestId("removed-row");
    expect(screen.queryByTestId("delete-dialog")).toBeNull();
    const listed = removed.map((r) => r.textContent).join(" | ");
    expect(listed).toContain("world.vendor_agents[vendor_merchants_row].products[prod_card_acceptance]");
    const vendorRow = removed.find((r) => r.textContent?.startsWith("vendor "))!;
    expect(vendorRow.textContent).toContain("world.vendor_agents[vendor_merchants_row]");
    expect(vendorRow.textContent).toContain("the delete leaves it with no product");
    expect(listed).toContain(CHANNEL_LINK_PATH);
    expect(removed).toHaveLength(deleteCaptured.channelCascade().body.removed.length);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(graphNodeIds()).toEqual(expect.arrayContaining([CHANNEL_NODE, MERCHANTS_NODE]));
    expect(yamlText()).toBe(before);

    // Confirm removes both.
    await user.click(screen.getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.callsTo("POST", "/apply")[0].body).toEqual({
      preview_id: deleteCaptured.channelCascade().body.preview_id,
    });
    await waitFor(() => expect(graphNodeIds()).not.toContain(CHANNEL_NODE));
    expect(graphNodeIds()).not.toContain(MERCHANTS_NODE);
    expect(yamlText()).toBe(deleteCaptured.channelApplied().body.document.yaml_text);
    expect(yamlText()).not.toContain("vendor_merchants_row");
    expect(yamlText()).not.toContain("prod_card_acceptance");
    const undo = screen.getByTestId("btn-undo");
    expect(undo).toHaveAttribute("title", "Undo: delete_product");

    // Undo restores both, and the link.
    await user.click(undo);
    await waitFor(() =>
      expect(graphNodeIds()).toEqual(expect.arrayContaining([CHANNEL_NODE, MERCHANTS_NODE])),
    );
    expect(yamlText()).toBe(before);
  });
});

describe("guided delete: rebind (criterion 19)", () => {
  it("a rebind to a missing target is refused in the dialog and leaves the session unchanged", async () => {
    const { service, user, dialog } = await refusedDeleteOfGift();
    const before = yamlText();

    // A target typed by hand that the draft does not have.
    const missing = { [GIFT_LINK_PATH]: { product_id: "prod_missing" } };
    await user.type(rebindPicker(), "prod_missing");
    await user.click(within(dialog).getByTestId("delete-rebind"));

    const error = await screen.findByTestId("delete-attempt-error");
    expect(previewBodies(service)[1]).toEqual({
      operations: [
        { op: "delete_product", args: { ...DELETE_GIFT, on_reference: "rebind", rebind_map: missing } },
      ],
    });
    expect(error).toHaveAttribute("data-reason", "rebind_target_invalid");
    expect(screen.getByTestId("delete-attempt-message")).toHaveTextContent(
      "product 'prod_missing' is not in the document",
    );
    expect(screen.getByTestId("delete-reference")).toHaveAttribute("data-refused", "true");
    // Nothing to confirm, nothing applied, the session as it was.
    expect(screen.queryByTestId("preview-confirm")).toBeNull();
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(yamlText()).toBe(before);
    expect(graphNodeIds()).toContain(GIFT_NODE);
    expect(screen.getByTestId("session-revision")).toHaveTextContent("rev 0");
    expect(screen.getByTestId("session-dirty")).toHaveAttribute("data-dirty", "false");
    expect(screen.getByTestId("btn-undo")).toBeDisabled();
    // What the author typed is still there to correct.
    expect(rebindPicker()).toHaveValue("prod_missing");
  });

  it("a picked target builds the rebind map; a refused one can be changed, and the rebind is previewed", async () => {
    const { service, user, dialog } = await refusedDeleteOfGift();
    const before = yamlText();

    // The Pop already links to this product: the service refuses the target.
    await chooseFrom(user, rebindPicker(), "prod_prepaid_alpha");
    await user.click(within(dialog).getByTestId("delete-rebind"));
    const error = await screen.findByTestId("delete-attempt-error");
    expect(previewBodies(service)[1].operations[0].args).toEqual({
      ...DELETE_GIFT,
      on_reference: "rebind",
      rebind_map: { [GIFT_LINK_PATH]: { vendor_id: "vendor_alpha", product_id: "prod_prepaid_alpha" } },
    });
    expect(error).toHaveAttribute("data-reason", "rebind_target_invalid");
    expect(error.textContent).toContain("already links to 'vendor_alpha/prod_prepaid_alpha'");
    expect(yamlText()).toBe(before);

    // Choose again: a product nothing links to.
    expect(rebindPicker()).toHaveValue("prod_prepaid_alpha");
    await chooseFrom(user, rebindPicker(), "prod_travel_alpha");
    await user.click(screen.getByTestId("delete-rebind"));
    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(3));
    expect(previewBodies(service)[2].operations[0].args).toEqual({
      ...DELETE_GIFT,
      on_reference: "rebind",
      rebind_map: { [GIFT_LINK_PATH]: { vendor_id: "vendor_alpha", product_id: "prod_travel_alpha" } },
    });
    // The preview dialog lists what is rebound and what is removed.
    const rebound = await screen.findAllByTestId("rebound-row");
    expect(rebound).toHaveLength(1);
    expect(rebound[0].textContent).toContain(GIFT_LINK_PATH);
    expect(rebound[0].textContent).toContain("vendor_alpha/prod_gift_alpha → vendor_alpha/prod_travel_alpha");
    expect(screen.getAllByTestId("removed-row")).toHaveLength(1);
    expect(screen.queryByTestId("delete-dialog")).toBeNull();
    expect(screen.getByTestId("preview-confirm")).toBeEnabled();

    // Still only a preview: Cancel leaves the session unchanged.
    await user.click(screen.getByTestId("preview-cancel"));
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(yamlText()).toBe(before);
    expect(screen.getByTestId("session-revision")).toHaveTextContent("rev 0");
  });
});

/* Spec 97 §Delete: the paths of a refusal hold for the batch the delete is
 * in. The tray holds the delete of a vendor's last product and the
 * `create_product` that gives the vendor another one. Alone, that delete
 * offers only the cascade (the tests above); in this batch the vendor stands,
 * so the dependents can be removed, and a cascade would delete the vendor the
 * later operation adds the product to. */
describe("guided delete inside a batch of two operations", () => {
  const CHANNEL_NODE = "product:vendor_merchants_row/prod_card_acceptance";
  const SECOND_NODE = "product:vendor_merchants_row/prod_second_row";
  const MERCHANTS_NODE = "vendor:vendor_merchants_row";
  const [DELETE_LAST, CREATE_SECOND] = LAST_PRODUCT_THEN_ANOTHER;

  function trayOps(): string[] {
    return screen.queryAllByTestId("batch-item").map((item) => item.getAttribute("data-op") ?? "");
  }

  /** Edit mode, with the two operations queued in the tray from their forms. */
  async function queuedBatch() {
    const ctx = await openWorld("channelBatch");
    const { user } = ctx;
    await editMode(user);

    await openForm(user, "delete_product");
    await chooseFrom(user, screen.getByTestId("arg-product_id"), "prod_card_acceptance");
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    await waitFor(() => expect(screen.queryByTestId("operation-form")).toBeNull());

    await openForm(user, "create_product");
    await chooseFrom(user, screen.getByTestId("arg-vendor_id"), "vendor_merchants_row");
    await user.type(screen.getByTestId("arg-product_id"), "prod_second_row");
    await user.type(screen.getByTestId("arg-product_label"), "Second product");
    await user.selectOptions(screen.getByTestId("arg-product_class"), "GenericProduct");
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    await waitFor(() => expect(screen.queryByTestId("operation-form")).toBeNull());
    return ctx;
  }

  it("offers the paths true for the batch; the chosen path previews the whole batch, Confirm applies both and Undo restores both", async () => {
    const { service, user } = await queuedBatch();
    const before = yamlText();
    // Queuing previews nothing.
    expect(trayOps()).toEqual(["delete_product", "create_product"]);
    expect(service.callsTo("POST", "/preview")).toHaveLength(0);

    // The tray is previewed as one batch, and the delete in it is refused.
    await user.click(screen.getByTestId("batch-preview"));
    const dialog = await screen.findByTestId("delete-dialog");
    expect(previewBodies(service)).toEqual([{ operations: [DELETE_LAST, CREATE_SECOND] }]);
    expect(screen.getByTestId("preview-refusal")).toHaveAttribute("data-reason", "references_remain");
    expect(dialog).toHaveAttribute("data-op", "delete_product");
    expect(within(dialog).getByTestId("delete-reference")).toHaveAttribute("data-path", CHANNEL_LINK_PATH);

    // The paths are those of the batch. The vendor stands in it, so the
    // dependents can be removed; a cascade is ruled out by the later
    // operation, and the dialog says where the batch would be refused.
    const refusal = deleteCaptured.channelBatchRefused().body.refusal!;
    const reasonsOfBatch = (refusal.details as { unavailable: Record<string, string> }).unavailable;
    expect(refusal.details.choices).toEqual(["cancel", "remove_dependents"]);
    const remove = within(dialog).getByTestId("delete-remove-dependents");
    expect(remove).toBeEnabled();
    expect(remove).toHaveAttribute("data-unavailable", "false");
    const cascade = within(dialog).getByTestId("delete-cascade");
    expect(cascade).toBeDisabled();
    expect(cascade).toHaveAttribute("data-unavailable", "true");
    // The button still names what a cascade deletes: the vendor the later
    // operation needs.
    expect(cascade).toHaveTextContent("Cascade: also delete vendor 'vendor_merchants_row'");
    expect(within(dialog).queryByTestId("delete-cascade-also")).toBeNull();
    expect(within(dialog).getByTestId("delete-rebind")).toBeDisabled();
    const reasons = within(dialog).getAllByTestId("delete-unavailable-reason");
    expect(reasons.map((r) => r.getAttribute("data-path"))).toEqual(["rebind", "cascade"]);
    expect(reasons[0].textContent).toContain(reasonsOfBatch.rebind);
    expect(reasons[1].textContent).toContain(reasonsOfBatch.cascade);
    expect(reasons[1].textContent).toContain("the batch is refused at operation 2 (create_product)");
    expect(within(dialog).queryByTestId("delete-rebind-target")).toBeNull();
    // Alone, the same delete offers the cascade and nothing else.
    expect(deleteCaptured.channelRefused().body.refusal!.details.choices).toEqual(["cancel", "cascade"]);
    // A path that cannot be used chooses nothing.
    await user.click(cascade);
    expect(service.callsTo("POST", "/preview")).toHaveLength(1);
    // Nothing is applied, and the tray keeps the batch.
    expect(trayOps()).toEqual(["delete_product", "create_product"]);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(yamlText()).toBe(before);

    // The chosen path previews the whole batch: the delete with its path,
    // then the other operation, unchanged.
    await user.click(remove);
    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(2));
    expect(previewBodies(service)[1]).toEqual({
      operations: [
        { op: DELETE_LAST.op, args: { ...DELETE_LAST.args, on_reference: "remove_dependents" } },
        CREATE_SECOND,
      ],
    });
    const removed = await screen.findAllByTestId("removed-row");
    expect(screen.queryByTestId("delete-dialog")).toBeNull();
    const preview = deleteCaptured.channelBatchRemoveDependents().body;
    expect(preview.operations.map((call) => call.op)).toEqual(["delete_product", "create_product"]);
    expect(removed).toHaveLength(preview.removed.length);
    const listed = removed.map((r) => r.textContent).join(" | ");
    expect(listed).toContain(CHANNEL_LINK_PATH);
    expect(listed).toContain("world.vendor_agents[vendor_merchants_row].products[prod_card_acceptance]");
    // The vendor is not among what is removed.
    expect(removed.find((r) => r.textContent?.startsWith("vendor "))).toBeUndefined();
    // Still a preview: the graph, the document and the tray are as they were.
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(graphNodeIds()).toContain(CHANNEL_NODE);
    expect(graphNodeIds()).not.toContain(SECOND_NODE);
    expect(yamlText()).toBe(before);
    expect(trayOps()).toEqual(["delete_product", "create_product"]);

    // Confirm applies both operations as one batch, and the tray empties.
    await user.click(screen.getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.callsTo("POST", "/apply").map((c) => c.body)).toEqual([{ preview_id: preview.preview_id }]);
    const applied = deleteCaptured.channelBatchApplied().body;
    await waitFor(() => expect(graphNodeIds()).not.toContain(CHANNEL_NODE));
    expect(graphNodeIds()).toEqual(expect.arrayContaining([SECOND_NODE, MERCHANTS_NODE]));
    expect(yamlText()).toBe(applied.document.yaml_text);
    expect(yamlText()).not.toContain("prod_card_acceptance");
    expect(yamlText()).toContain("product_id: prod_second_row");
    expect(screen.queryByTestId("batch-tray")).toBeNull();
    expect(screen.getByTestId("session-revision")).toHaveTextContent("rev 1");
    expect(applied.undo_depth).toBe(1);
    const undo = screen.getByTestId("btn-undo");
    expect(undo).toBeEnabled();
    expect(undo).toHaveAttribute("title", `Undo: ${applied.undo_label}`);
    expect(applied.undo_label).toContain("delete_product");
    expect(applied.undo_label).toContain("create_product");

    // One undo restores both: the deleted product and its link are back, and
    // the product the batch created is gone.
    await user.click(undo);
    await waitFor(() => expect(graphNodeIds()).toContain(CHANNEL_NODE));
    expect(service.callsTo("POST", "/undo")).toHaveLength(1);
    expect(graphNodeIds()).not.toContain(SECOND_NODE);
    expect(graphNodeIds()).toContain(MERCHANTS_NODE);
    expect(yamlText()).toBe(before);
    expect(yamlText()).toContain("prod_card_acceptance");
    expect(yamlText()).not.toContain("prod_second_row");
    expect(diagnosticCodes()).toEqual(codesOf(deleteCaptured.openChannelBatch().body));
  });

  it("Cancel in the dialog leaves the draft unchanged and the batch in the tray", async () => {
    const { service, user } = await queuedBatch();
    const before = yamlText();
    await user.click(screen.getByTestId("batch-preview"));
    const dialog = await screen.findByTestId("delete-dialog");
    await user.click(within(dialog).getByTestId("delete-cancel"));
    expect(screen.queryByTestId("delete-dialog")).toBeNull();
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    expect(trayOps()).toEqual(["delete_product", "create_product"]);
    expect(service.callsTo("POST", "/preview")).toHaveLength(1);
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(yamlText()).toBe(before);
    expect(screen.getByTestId("session-revision")).toHaveTextContent("rev 0");
  });
});

describe("graph actions on the page", () => {
  it("are an Edit surface: hidden in Inspect", async () => {
    const { user } = await openWorld();
    expect(menuControl("mode-inspect")).toHaveAttribute("data-active", "true");
    closeMenu();
    openView("graph");
    expect(screen.queryByTestId("graph-actions")).toBeNull();
    await editMode(user);
    expect(screen.getByTestId("graph-actions")).toBeInTheDocument();
    setMode("inspect");
    expect(screen.getByTestId("view-graph")).toBeInTheDocument();
    expect(screen.queryByTestId("graph-actions")).toBeNull();
    expect(screen.queryByTestId("graph-action")).toBeNull();
  });

  it("open the operation form with the arguments of the selected vendor, product and Pop", async () => {
    const { user } = await openWorld();
    await editMode(user);

    await selectNode("vendor:vendor_alpha");
    await user.click(graphAction("create_product"));
    await screen.findByTestId("operation-form");
    expect(screen.getByTestId("arg-vendor_id")).toHaveValue("vendor_alpha");
    expect(screen.getByTestId("arg-product_id")).toHaveValue("");
    await user.click(screen.getByTestId("operation-form-cancel"));

    await selectNode(GIFT_NODE);
    await user.click(graphAction("set_role_binding"));
    await screen.findByTestId("operation-form");
    expect(screen.getByTestId("arg-product_id")).toHaveValue("prod_gift_alpha");
    expect(screen.getByTestId("arg-vendor_id")).toHaveValue("vendor_alpha");
    await user.click(screen.getByTestId("operation-form-cancel"));

    await user.click(graphAction("rename_product"));
    await screen.findByTestId("operation-form");
    expect(screen.getByTestId("arg-product_id")).toHaveValue("prod_gift_alpha");
    expect(screen.getByTestId("arg-new_product_id")).toHaveValue("");
    await user.click(screen.getByTestId("operation-form-cancel"));

    await selectNode("pop:pop_main");
    await user.click(graphAction("create_channel_link"));
    await screen.findByTestId("operation-form");
    expect(screen.getByTestId("arg-pop_id")).toHaveValue("pop_main");
    expect(screen.getByTestId("arg-product_id")).toHaveValue("");
    await user.click(screen.getByTestId("operation-form-cancel"));

    await user.click(graphAction("create_product_link"));
    await screen.findByTestId("operation-form");
    expect(screen.getByTestId("arg-pop_id")).toHaveValue("pop_main");
  });
});

describe("diagnostics (spec 97 §Editor UI)", () => {
  const WITH_NODE = "world.pops[pop_main].product_links";

  /** The row of Checks whose diagnostic is at this location. */
  function rowAt(path: string): HTMLElement {
    const row = checkRows().find((r) => r.textContent?.includes(`@ ${path}`));
    if (!row) throw new Error(`no diagnostic at '${path}'`);
    return row;
  }

  const popNode = () => document.querySelector('.react-flow__node[data-id="pop:pop_main"]');

  it("in Edit Open party shows the party in World and names the form field to open; Show on graph focuses its node", async () => {
    const { user } = await openWorld("broken");
    expect(diagnosticCodes()).toEqual(codesOf(deleteCaptured.openBroken().body));
    await editMode(user);
    openView("world");
    expect(screen.getByTestId("slot-entity")).toHaveAttribute("data-focus-node-id", "");

    const row = rowAt(WITH_NODE);
    expect(row).toHaveAttribute("data-has-target", "true");
    await user.click(within(row).getByTestId("open-party"));
    // World opens on the party, and the path the diagnostic names is the
    // field to open.
    expect(screen.getByTestId("view-world")).toBeInTheDocument();
    const slot = screen.getByTestId("slot-entity");
    expect(slot).toHaveAttribute("data-focus-node-id", "pop:pop_main");
    expect(slot).toHaveAttribute("data-focus-path", WITH_NODE);
    expect(slot).toHaveAttribute("data-focus-code", "E_LINK_TARGET_MISSING");
    expect(rowAt(WITH_NODE)).toHaveAttribute("data-focused", "true");
    expect(screen.queryByTestId("diagnostic-no-target-fallback")).toBeNull();

    // Show on graph: the node is selected and the graph focuses it.
    await user.click(within(rowAt(WITH_NODE)).getByTestId("show-on-graph"));
    expect(screen.getByTestId("view-graph")).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByTestId("graph-selection-actions")).toHaveAttribute(
        "data-node-id",
        "pop:pop_main",
      ),
    );
    expect(popNode()).toHaveClass("wb-node-focused");
    // Open fields on that selection still opens the field the diagnostic names.
    await user.click(screen.getByTestId("open-fields"));
    expect(screen.getByTestId("slot-entity")).toHaveAttribute("data-focus-path", WITH_NODE);

    // Selecting another node on the graph closes the field.
    pressGraphNode("vendor:vendor_alpha");
    await user.click(screen.getByTestId("open-fields"));
    await waitFor(() =>
      expect(screen.getByTestId("slot-entity")).toHaveAttribute("data-focus-node-id", ""),
    );
  });

  it("in Inspect a diagnostic focuses the graph and opens no form field", async () => {
    const { user } = await openWorld("broken");
    await user.click(within(rowAt(WITH_NODE)).getByTestId("show-on-graph"));
    await waitFor(() => expect(popNode()).toHaveClass("wb-node-focused"));
    await user.click(screen.getByTestId("open-fields"));
    const slot = screen.getByTestId("slot-entity");
    expect(slot).toHaveAttribute("data-focus-node-id", "");
    expect(slot).toHaveAttribute("data-focus-path", "");
    // Open party shows the party, and opens no field either.
    await user.click(within(rowAt(WITH_NODE)).getByTestId("open-party"));
    expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-node-id", "pop:pop_main");
    expect(screen.getByTestId("slot-entity")).toHaveAttribute("data-focus-node-id", "");
  });

  // The loader's own row of this fault has a path that names the list and no
  // row of it (`world.pops[].product_links`). The service gives it the node
  // of the party its message names (spec 104 §Checks: "Open party opens the
  // party the diagnostic names in World"), so it is no diagnostic without a
  // location: it has a graph target and Open party opens the Pop, not the
  // World section. A diagnostic that names no party and opens its section
  // is in App.views.test.tsx (`E_METHOD_ORDER_INVALID`).
  it("the loader's row, whose path names no row of the list, opens the party its message names and has a graph target", async () => {
    const { user } = await openWorld("broken");
    await editMode(user);

    const WITHOUT_ROW = "world.pops[].product_links";
    const row = rowAt(WITHOUT_ROW);
    expect(row.textContent).toContain("E_LINK_TARGET_MISSING");
    expect(row).toHaveAttribute("data-has-target", "true");
    expect(within(row).queryByTestId("diagnostic-no-target")).toBeNull();
    expect(within(row).getByTestId("show-on-graph")).toBeInTheDocument();

    await user.click(within(row).getByTestId("open-party"));
    expect(screen.getByTestId("view-world")).toBeInTheDocument();
    expect(screen.queryByTestId("section-fields")).toBeNull();
    expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-node-id", "pop:pop_main");
    const slot = screen.getByTestId("slot-entity");
    expect(slot).toHaveAttribute("data-focus-node-id", "pop:pop_main");
    expect(slot).toHaveAttribute("data-focus-code", "E_LINK_TARGET_MISSING");
    expect(screen.queryByTestId("diagnostic-no-target-fallback")).toBeNull();

    await user.click(within(rowAt(WITHOUT_ROW)).getByTestId("show-on-graph"));
    expect(screen.getByTestId("view-graph")).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByTestId("graph-selection-actions")).toHaveAttribute(
        "data-node-id",
        "pop:pop_main",
      ),
    );
    expect(popNode()).toHaveClass("wb-node-focused");
  });
});
