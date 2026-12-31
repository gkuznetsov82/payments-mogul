/* The smaller editor components: the operations menu, the kit catalogue,
 * graph actions, the guided-delete choices, the drafts list and the unsaved
 * changes dialog (spec 97 §Editor UI, §Delete; ADR-0012 decisions 20-22).
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DeleteDialog } from "../components/DeleteDialog";
import { DirtyDialog } from "../components/DirtyDialog";
import { DraftsDialog } from "../components/DraftsDialog";
import { GraphActions, idsOfNode } from "../components/GraphActions";
import { KitMenu } from "../components/KitMenu";
import { OperationsMenu } from "../components/OperationsMenu";
import type { Catalog, DraftListing } from "../lib/editorTypes";
import { knownValuesByKey, exportFileName } from "../lib/editorFormat";
import { captured } from "./editorHarness";

/** The captured catalog with one of its kits, so a test can address the one
 *  item: the kit the service registers for a banked Pop, as it answered it
 *  (`kit`, `shape`, `authors`). The whole kit catalogue is tested in
 *  KitMenu.test.tsx. */
function catalogWithKit(): Catalog {
  const catalog = captured.catalog().body;
  const kit = catalog.kits.find((entry) => entry.name === "kit_bank_pop");
  if (!kit) throw new Error("the captured catalog has no 'kit_bank_pop'");
  return { ...catalog, kits: [kit] };
}

describe("OperationsMenu", () => {
  it("lists the catalog by group, in the catalog's group order", async () => {
    const user = userEvent.setup();
    const catalog = captured.catalog().body;
    render(<OperationsMenu catalog={catalog} onOpenOperation={vi.fn()} />);
    const groups = screen.getAllByTestId("operations-group").map((g) => g.getAttribute("data-group"));
    const present = new Set(catalog.operations.map((e) => e.group));
    expect(groups).toEqual(catalog.groups.filter((g) => present.has(g)));
    // A group opens on click and shows its operations.
    expect(screen.queryAllByTestId("operation-item")).toHaveLength(0);
    await user.click(screen.getByTestId("operations-group-pops"));
    const names = screen.getAllByTestId("operation-item").map((b) => b.getAttribute("data-op"));
    expect(names).toEqual(
      catalog.operations.filter((e) => e.group === "pops").map((e) => e.name),
    );
  });

  it("filters by name or summary and opens the chosen operation", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    const catalog = captured.catalog().body;
    render(<OperationsMenu catalog={catalog} onOpenOperation={onOpen} />);
    await user.type(screen.getByTestId("operations-filter"), "rename");
    const names = screen.getAllByTestId("operation-item").map((b) => b.getAttribute("data-op"));
    expect(names).toContain("rename_product");
    expect(names).not.toContain("create_pop");
    await user.click(
      screen.getAllByTestId("operation-item").find((b) => b.getAttribute("data-op") === "rename_product")!,
    );
    expect(onOpen).toHaveBeenCalledWith("rename_product");
  });

  it("every operation of the catalog is reachable through the filter", async () => {
    const user = userEvent.setup();
    const catalog = captured.catalog().body;
    render(<OperationsMenu catalog={catalog} onOpenOperation={vi.fn()} />);
    await user.type(screen.getByTestId("operations-filter"), "_");
    const names = screen.getAllByTestId("operation-item").map((b) => b.getAttribute("data-op"));
    expect(names.sort()).toEqual(catalog.operations.map((e) => e.name).sort());
  });

  it("says so when there is no catalog or no match", async () => {
    const user = userEvent.setup();
    const { rerender } = render(<OperationsMenu catalog={null} onOpenOperation={vi.fn()} />);
    expect(screen.getByTestId("operations-menu-empty")).toBeInTheDocument();
    rerender(<OperationsMenu catalog={captured.catalog().body} onOpenOperation={vi.fn()} />);
    await user.type(screen.getByTestId("operations-filter"), "zzzz");
    expect(screen.getByTestId("operations-none")).toBeInTheDocument();
  });
});

describe("KitMenu", () => {
  it("in Inspect names each kit and the party shape it creates, with no apply action", () => {
    render(<KitMenu catalog={catalogWithKit()} mode="inspect" onOpenOperation={vi.fn()} />);
    const item = screen.getByTestId("kit-item");
    expect(item).toHaveAttribute("data-kit", "kit_bank_pop");
    expect(item.textContent).toContain("Banked Pop");
    expect(item.textContent).toContain("custodian opening row");
    expect(screen.queryByTestId("kit-apply")).toBeNull();
  });

  it("in Edit a kit opens its form", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    render(<KitMenu catalog={catalogWithKit()} mode="edit" onOpenOperation={onOpen} />);
    await user.click(screen.getByTestId("kit-apply"));
    expect(onOpen).toHaveBeenCalledWith("kit_bank_pop");
  });

  it("says so when the catalog has no kits", () => {
    render(
      <KitMenu catalog={{ ...captured.catalog().body, kits: [] }} mode="inspect" onOpenOperation={vi.fn()} />,
    );
    expect(screen.getByTestId("kit-menu-empty")).toBeInTheDocument();
  });
});

describe("GraphActions", () => {
  const analysis = captured.openValid().body.analysis;

  it("is an Edit surface only", () => {
    const { container } = render(
      <GraphActions
        mode="inspect"
        catalog={captured.catalog().body}
        selectedNodeId={null}
        analysis={analysis}
        onOpenOperation={vi.fn()}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("offers the six graph actions of spec 97 when the catalog names their operations", () => {
    render(
      <GraphActions
        mode="edit"
        catalog={captured.catalog().body}
        selectedNodeId={null}
        analysis={analysis}
        onOpenOperation={vi.fn()}
      />,
    );
    expect(screen.getAllByTestId("graph-action").map((b) => b.getAttribute("data-op"))).toEqual([
      "create_vendor",
      "create_product",
      "create_pop",
      "create_product_link",
      "create_channel_link",
      "set_role_binding",
    ]);
  });

  it("prefills the ids of the selected node that the operation declares", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    const { rerender } = render(
      <GraphActions
        mode="edit"
        catalog={captured.catalog().body}
        selectedNodeId="product:vendor_alpha/prod_prepaid_alpha"
        analysis={analysis}
        onOpenOperation={onOpen}
      />,
    );
    const action = (op: string) =>
      screen.getAllByTestId("graph-action").find((b) => b.getAttribute("data-op") === op)!;
    await user.click(action("create_product_link"));
    expect(onOpen).toHaveBeenLastCalledWith("create_product_link", {
      vendor_id: "vendor_alpha",
      product_id: "prod_prepaid_alpha",
    });
    // A new product belongs to the selected product's vendor; its own id is new.
    await user.click(action("create_product"));
    expect(onOpen).toHaveBeenLastCalledWith("create_product", { vendor_id: "vendor_alpha" });
    await user.click(action("create_vendor"));
    expect(onOpen).toHaveBeenLastCalledWith("create_vendor", {});

    rerender(
      <GraphActions
        mode="edit"
        catalog={captured.catalog().body}
        selectedNodeId="pop:pop_main"
        analysis={analysis}
        onOpenOperation={onOpen}
      />,
    );
    await user.click(action("create_channel_link"));
    expect(onOpen).toHaveBeenLastCalledWith("create_channel_link", { pop_id: "pop_main" });
  });

  it("does not prefill from a node the graph does not have", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    render(
      <GraphActions
        mode="edit"
        catalog={captured.catalog().body}
        selectedNodeId="vendor:gone"
        analysis={analysis}
        onOpenOperation={onOpen}
      />,
    );
    await user.click(
      screen.getAllByTestId("graph-action").find((b) => b.getAttribute("data-op") === "create_product")!,
    );
    expect(onOpen).toHaveBeenLastCalledWith("create_product", {});
    expect(idsOfNode("pipeline_profile:p")).toEqual({});
  });
});

describe("DeleteDialog", () => {
  const refusal = captured.previewDeleteVendorRefused().body.refusal!;
  const operation = { op: "delete_vendor", args: { vendor_id: "vendor_merchants_row" } };

  it("offers remove dependents, cascade, rebind and cancel", async () => {
    const user = userEvent.setup();
    const onChoose = vi.fn();
    const onCancel = vi.fn();
    render(
      <DeleteDialog refusal={refusal} operation={operation} onChoose={onChoose} onCancel={onCancel} />,
    );
    expect(screen.getByTestId("delete-dialog").textContent).toContain("1 reference remain");
    await user.click(screen.getByTestId("delete-remove-dependents"));
    expect(onChoose).toHaveBeenLastCalledWith("remove_dependents");
    await user.click(screen.getByTestId("delete-cascade"));
    expect(onChoose).toHaveBeenLastCalledWith("cascade");
    await user.click(screen.getByTestId("delete-cancel"));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("sends the rebind map with rebind, built from one labeled picker per reference, and has no raw input", async () => {
    // A delete whose references can be rebound, with the catalog of its draft
    // (deleteHarness.ts): the vendor whose two products the Pop links to.
    const { deleteCaptured } = await import("./deleteHarness");
    const rebindable = deleteCaptured.vendorRefused().body.refusal!;
    const user = userEvent.setup();
    const onChoose = vi.fn();
    render(
      <DeleteDialog
        refusal={rebindable}
        operation={{ op: "delete_vendor", args: { vendor_id: "vendor_alpha" } }}
        catalog={deleteCaptured.catalog().body}
        onChoose={onChoose}
        onCancel={vi.fn()}
      />,
    );
    expect(screen.getByTestId("delete-rebind")).toBeDisabled();
    // No JSON is typed: there is no textarea, only the pickers.
    expect(screen.queryByTestId("delete-rebind-map")).toBeNull();
    expect(screen.getByTestId("delete-dialog").querySelector("textarea")).toBeNull();
    const pickers = screen.getAllByTestId("delete-rebind-target");
    const paths = pickers.map((input) => input.getAttribute("data-path")!);
    expect(paths).toEqual((rebindable.details.references as { path: string }[]).map((r) => r.path));
    pickers.forEach((input, i) => expect(screen.getByLabelText(`rebind ${paths[i]} to`)).toBe(input));
    // One target chosen from the entries of the draft, one typed.
    await user.click(pickers[0]);
    const list = document.getElementById(pickers[0].getAttribute("aria-controls")!)!;
    const offered = within(list).getAllByRole("option");
    expect(offered.map((o) => o.getAttribute("data-value"))).toEqual(["prod_card_acceptance"]);
    await user.click(offered[0]);
    await user.type(pickers[1], "prod_other");
    await user.click(screen.getByTestId("delete-rebind"));
    // The closed shape of rebind_map: path -> a group of id fields.
    expect(onChoose).toHaveBeenCalledWith("rebind", {
      [paths[0]]: { product_id: "prod_card_acceptance", vendor_id: "vendor_merchants_row" },
      [paths[1]]: { product_id: "prod_other" },
    });
  });
});

describe("DraftsDialog", () => {
  const drafts = captured.drafts().body.drafts as DraftListing[];

  it("lists label, saved-at and the valid flag, including drafts with hard errors", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    render(
      <DraftsDialog
        drafts={[...drafts, { ...drafts[0], draft_id: "draft_ok", label: "ready", valid: true, error_codes: [] }]}
        directory="/home/author/.payments-mogul/world-builder/drafts"
        onOpen={onOpen}
        onCancel={vi.fn()}
      />,
    );
    const rows = screen.getAllByTestId("draft-row");
    expect(rows).toHaveLength(drafts.length + 1);
    expect(rows[0]).toHaveAttribute("data-valid", "false");
    expect(rows[0].textContent).toContain("first steps");
    // The day the draft was saved, as the listing gives it.
    expect(drafts[0].saved_at).toMatch(/^\d{4}-\d{2}-\d{2}T/);
    expect(rows[0].textContent).toContain(drafts[0].saved_at.slice(0, 10));
    expect(within(rows[0]).getByTestId("draft-valid").textContent).toContain("INVALID");
    expect(within(rows[0]).getByTestId("draft-valid").textContent).toContain("E_WORLD_MISSING_POP");
    expect(within(rows[rows.length - 1]).getByTestId("draft-valid").textContent).toBe("VALID");
    await user.click(within(rows[0]).getByTestId("draft-open"));
    expect(onOpen).toHaveBeenCalledWith(drafts[0].draft_id);
    expect(screen.getByTestId("drafts-directory").textContent).toContain(".payments-mogul");
  });

  it("says so when nothing is saved", () => {
    render(<DraftsDialog drafts={[]} onOpen={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByTestId("drafts-empty")).toBeInTheDocument();
  });
});

describe("DirtyDialog", () => {
  it("asks save, discard or cancel; Escape is cancel", async () => {
    const user = userEvent.setup();
    const onChoose = vi.fn();
    render(<DirtyDialog label="first steps" onChoose={onChoose} />);
    await user.click(screen.getByTestId("dirty-save"));
    await user.click(screen.getByTestId("dirty-discard"));
    await user.click(screen.getByTestId("dirty-cancel"));
    await user.keyboard("{Escape}");
    expect(onChoose.mock.calls.map((c) => c[0])).toEqual(["save", "discard", "cancel", "cancel"]);
  });
});

describe("editor helpers", () => {
  it("collects the ids of the draft by the key they are authored under", () => {
    const doc = captured.openValid().body.document.parsed;
    const known = knownValuesByKey(doc);
    expect(known.vendor_id).toEqual(["vendor_alpha", "vendor_merchants_row"]);
    expect(known.pop_id).toEqual(["pop_main"]);
    expect(known.product_id).toContain("prod_prepaid_alpha");
    expect(knownValuesByKey(null)).toEqual({});
  });

  it("names the exported file after the draft", () => {
    expect(exportFileName("prototype_v0.yaml")).toBe("prototype_v0.yaml");
    expect(exportFileName("first steps")).toBe("first-steps.yaml");
    expect(exportFileName("")).toBe("world-config.yaml");
  });
});
