/* Graph actions (spec 97 §Editor UI): add vendor, add product, add Pop,
 * connect a product link, connect a channel link, bind a role, and Rename and
 * Delete of the selected entity. Each opens the form of its operation with
 * the arguments the selection answers; Delete previews the delete, so the
 * guided dialog appears while references remain.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { GraphActions, selectionOf, type GraphActionsProps } from "../components/GraphActions";
import type { Catalog } from "../lib/editorTypes";
import type { AnalysisReport, AnalyzeNode } from "../lib/types";
import { deleteCaptured } from "./deleteHarness";
import { captured } from "./editorHarness";

const catalog = deleteCaptured.catalog().body;
const analysis = deleteCaptured.open().body.analysis;

function setup(props: Partial<GraphActionsProps> = {}) {
  const onOpenOperation = vi.fn();
  const onPreview = vi.fn();
  const user = userEvent.setup();
  const view = render(
    <GraphActions
      mode="edit"
      catalog={catalog}
      selectedNodeId={null}
      analysis={analysis}
      onOpenOperation={onOpenOperation}
      onPreview={onPreview}
      {...props}
    />,
  );
  const action = (op: string) => {
    const found = screen.getAllByTestId("graph-action").find((b) => b.getAttribute("data-op") === op);
    if (!found) throw new Error(`no graph action for '${op}'`);
    return found;
  };
  return { onOpenOperation, onPreview, user, action, ...view };
}

function ops(): string[] {
  return screen.getAllByTestId("graph-action").map((b) => b.getAttribute("data-op") ?? "");
}

const CREATE_OPS = [
  "create_vendor",
  "create_product",
  "create_pop",
  "create_product_link",
  "create_channel_link",
  "set_role_binding",
];

describe("GraphActions", () => {
  it("is hidden in Inspect", () => {
    const { container } = setup({ mode: "inspect", selectedNodeId: "vendor:vendor_alpha" });
    expect(container).toBeEmptyDOMElement();
    expect(screen.queryByTestId("graph-actions")).toBeNull();
  });

  it("with nothing selected offers the six actions, each opening its form with no argument", async () => {
    const { onOpenOperation, user, action } = setup();
    expect(ops()).toEqual(CREATE_OPS);
    expect(screen.queryByTestId("graph-selection-actions")).toBeNull();
    for (const op of CREATE_OPS) {
      await user.click(action(op));
      expect(onOpenOperation).toHaveBeenLastCalledWith(op, {});
    }
  });

  it("for a selected vendor prefills vendor_id, and offers Rename and Delete of the vendor", async () => {
    const { onOpenOperation, onPreview, user, action } = setup({
      selectedNodeId: "vendor:vendor_alpha",
    });
    expect(screen.getByTestId("graph-actions")).toHaveAttribute("data-selected-kind", "vendor");
    expect(ops()).toEqual([...CREATE_OPS, "rename_vendor", "delete_vendor"]);

    await user.click(action("create_product"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("create_product", { vendor_id: "vendor_alpha" });
    await user.click(action("set_role_binding"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("set_role_binding", { vendor_id: "vendor_alpha" });
    await user.click(action("create_product_link"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("create_product_link", {
      vendor_id: "vendor_alpha",
    });
    // A new vendor and a new Pop take nothing from the selection.
    await user.click(action("create_vendor"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("create_vendor", {});
    await user.click(action("create_pop"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("create_pop", {});

    await user.click(action("rename_vendor"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("rename_vendor", { vendor_id: "vendor_alpha" });

    // Delete previews the delete with the default on_reference: the service
    // refuses while references remain, and the guided dialog takes over.
    expect(onPreview).not.toHaveBeenCalled();
    await user.click(action("delete_vendor"));
    expect(onPreview).toHaveBeenCalledWith([
      { op: "delete_vendor", args: { vendor_id: "vendor_alpha" } },
    ]);
  });

  it("for a selected product prefills its vendor_id and product_id", async () => {
    const { onOpenOperation, onPreview, user, action } = setup({
      selectedNodeId: "product:vendor_alpha/prod_gift_alpha",
    });
    const ids = { vendor_id: "vendor_alpha", product_id: "prod_gift_alpha" };
    expect(screen.getByTestId("graph-selection-actions")).toHaveAttribute("data-kind", "product");
    expect(screen.getByTestId("graph-selection-actions").textContent).toContain("Alpha Gift Card");

    await user.click(action("create_product_link"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("create_product_link", ids);
    await user.click(action("create_channel_link"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("create_channel_link", ids);
    await user.click(action("set_role_binding"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("set_role_binding", ids);
    // A new product belongs to the selected product's vendor; its own id is new.
    await user.click(action("create_product"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("create_product", { vendor_id: "vendor_alpha" });

    await user.click(action("rename_product"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("rename_product", ids);
    await user.click(action("delete_product"));
    expect(onPreview).toHaveBeenCalledWith([{ op: "delete_product", args: ids }]);
    expect(onPreview.mock.calls[0][0][0].args).not.toHaveProperty("on_reference");
  });

  it("for a selected Pop prefills pop_id", async () => {
    const { onOpenOperation, onPreview, user, action } = setup({ selectedNodeId: "pop:pop_main" });
    await user.click(action("create_product_link"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("create_product_link", { pop_id: "pop_main" });
    await user.click(action("create_channel_link"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("create_channel_link", { pop_id: "pop_main" });
    // Nothing of a Pop addresses a product or a role binding.
    await user.click(action("create_product"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("create_product", {});
    await user.click(action("set_role_binding"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("set_role_binding", {});

    await user.click(action("rename_pop"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("rename_pop", { pop_id: "pop_main" });
    await user.click(action("delete_pop"));
    expect(onPreview).toHaveBeenCalledWith([{ op: "delete_pop", args: { pop_id: "pop_main" } }]);
  });

  it("offers Rename and Delete for a selected profile, and Delete for a region and a calendar", async () => {
    // A world with a profile node (the vendor + product + profile of the shell's captures).
    const withProfile = captured.applyVendor().body.analysis;
    const first = setup({ analysis: withProfile, selectedNodeId: "pipeline_profile:profile_1" });
    expect(ops()).toEqual([...CREATE_OPS, "rename_profile", "delete_profile"]);
    await first.user.click(first.action("rename_profile"));
    expect(first.onOpenOperation).toHaveBeenLastCalledWith("rename_profile", {
      pipeline_profile_id: "profile_1",
    });
    await first.user.click(first.action("delete_profile"));
    expect(first.onPreview).toHaveBeenCalledWith([
      { op: "delete_profile", args: { pipeline_profile_id: "profile_1" } },
    ]);
    first.unmount();

    const region = setup({ selectedNodeId: "region:region_home" });
    expect(ops()).toEqual([...CREATE_OPS, "delete_region"]);
    await region.user.click(region.action("delete_region"));
    expect(region.onPreview).toHaveBeenCalledWith([
      { op: "delete_region", args: { region_id: "region_home" } },
    ]);
    region.unmount();

    const calendar = setup({ selectedNodeId: "calendar:cal_main" });
    await calendar.user.click(calendar.action("delete_calendar"));
    expect(calendar.onPreview).toHaveBeenCalledWith([
      { op: "delete_calendar", args: { calendar_id: "cal_main" } },
    ]);
  });

  it("shows an action only when the catalog names its operation", () => {
    const fewer: Catalog = {
      ...catalog,
      operations: catalog.operations.filter(
        (e) => !["create_pop", "set_role_binding", "delete_vendor"].includes(e.name),
      ),
    };
    setup({ catalog: fewer, selectedNodeId: "vendor:vendor_alpha" });
    expect(ops()).toEqual([
      "create_vendor",
      "create_product",
      "create_product_link",
      "create_channel_link",
      "rename_vendor",
    ]);
  });

  it("shows nothing without a catalog, and acts on no node the graph does not have", async () => {
    const none = setup({ catalog: null });
    expect(none.container).toBeEmptyDOMElement();
    none.unmount();
    const gone = setup({ selectedNodeId: "vendor:gone" });
    expect(ops()).toEqual(CREATE_OPS);
    await gone.user.click(gone.action("create_product"));
    expect(gone.onOpenOperation).toHaveBeenLastCalledWith("create_product", {});
  });

  it("without a preview handler Delete opens the delete operation's form", async () => {
    const { onOpenOperation, user, action } = setup({
      selectedNodeId: "pop:pop_main",
      onPreview: undefined,
    });
    await user.click(action("delete_pop"));
    expect(onOpenOperation).toHaveBeenLastCalledWith("delete_pop", { pop_id: "pop_main" });
  });
});

describe("selectionOf", () => {
  const node = (id: string, kind: string, attrs: Record<string, unknown> = {}): AnalyzeNode =>
    ({ id, kind, label: id, attrs }) as AnalyzeNode;

  it("reads the ids off the node's kind, attributes and id", () => {
    expect(selectionOf(node("vendor:v1", "vendor"))?.ids).toEqual({ vendor_id: "v1" });
    expect(selectionOf(node("pop:p1", "pop"))?.ids).toEqual({ pop_id: "p1" });
    expect(selectionOf(node("pipeline_profile:pp", "pipeline_profile"))?.ids).toEqual({
      pipeline_profile_id: "pp",
    });
    expect(selectionOf(node("product:v1/p1", "product", { vendor_id: "v1" }))?.ids).toEqual({
      vendor_id: "v1",
      product_id: "p1",
    });
    // The node's own vendor_id decides where the product id starts.
    expect(selectionOf(node("product:a/b/c", "product", { vendor_id: "a/b" }))?.ids).toEqual({
      vendor_id: "a/b",
      product_id: "c",
    });
  });

  it("is null for a node that is no authored entity", () => {
    expect(selectionOf(null)).toBeNull();
    expect(selectionOf(node("pv:profile_1:intent:Spend", "pv_intent"))).toBeNull();
    expect(selectionOf(node("pv_super:profile_1", "pv_super"))).toBeNull();
    expect(selectionOf(node("vendor:", "vendor"))).toBeNull();
  });

  it("every node of the captured graph that is an entity gives its ids", () => {
    const graph = (analysis as AnalysisReport).graph.nodes;
    const kinds = new Set(graph.map((n) => n.kind));
    expect([...kinds].sort()).toEqual(["calendar", "pop", "product", "region", "vendor"]);
    for (const n of graph) expect(selectionOf(n)).not.toBeNull();
  });
});
