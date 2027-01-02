/* The labeled fields of World and the kit catalogue of Kits (spec 97 §Editor
 * UI; chapter 104; ADR-0012 decisions 21 and 39; acceptance criteria 17 and
 * 18). A party is chosen in the list of World, or on Graph and opened with
 * Open fields. The service is the mocked `fetch` of editorHarness; the inspect route answers
 * with a payload in the shape of its contract, and the catalog carries the
 * kits captured from the running service.
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import App from "../App";
import type { CatalogEntry } from "../lib/editorTypes";
import { captured, fakeService, type Captured, type RecordedCall } from "./editorHarness";
import { contract, popPayload, productPayload } from "./fixtures/inspectContract";
import kitCatalog from "./fixtures/kitCatalog.json";
import {
  menuControl,
  openFieldsFromGraph,
  openView,
  pasteYaml,
  selectParty,
  setMode,
  worldItem,
} from "./viewHarness";

const SERVICE_KITS = (kitCatalog as unknown as { kits: CatalogEntry[] }).kits;
const PRODUCT_NODE = "product:vendor_alpha/prod_prepaid_alpha";
const POP_NODE = "pop:pop_main";

/** Inspect answers by node id, and a catalog that carries the kits. */
function routes(inspect: Record<string, Captured>) {
  return (call: RecordedCall): Captured | undefined => {
    const [path, query = ""] = call.path.split("?");
    if (call.method === "GET" && /^\/session\/[^/]+\/inspect$/.test(path)) {
      const nodeId = new URLSearchParams(query).get("node_id") ?? "";
      return inspect[nodeId] ?? { status: 404, body: { ok: false, reason: "node_not_found", message: "no node" } };
    }
    if (call.method === "GET" && /^\/session\/[^/]+\/operations$/.test(path)) {
      const catalog = captured.catalog();
      return { status: 200, body: { ...catalog.body, kits: SERVICE_KITS } };
    }
    return undefined;
  };
}

async function openWorld(inspect: Record<string, Captured>) {
  const service = fakeService({ extra: routes(inspect) });
  const user = userEvent.setup();
  render(<App />);
  pasteYaml("config_version: v0\n# the service is mocked\n");
  await waitFor(() => expect(screen.getByTestId("btn-open-text")).toBeEnabled());
  await user.click(screen.getByTestId("btn-open-text"));
  await screen.findByTestId("session-status");
  // World opens with the draft and lists its parties.
  await waitFor(() => expect(worldItem(PRODUCT_NODE)).toBeInTheDocument());
  return { service, user };
}

/** Choose a party in the list of World. */
const selectNode = selectParty;

const panelInputs = () =>
  screen.getByTestId("entity-panel").querySelectorAll("input, select, textarea");

describe("the details pane on the page (criterion 17)", () => {
  it("selecting a product in Inspect shows labeled fields; the raw payload is collapsed", async () => {
    const { service } = await openWorld({
      [PRODUCT_NODE]: { status: 200, body: contract(productPayload) },
    });
    // Nothing selected: the pane asks for nothing.
    expect(service.calls.filter((c) => c.path.includes("/inspect"))).toHaveLength(0);
    // Selected on Graph, and opened in World with Open fields.
    openFieldsFromGraph(PRODUCT_NODE);
    expect(screen.getByTestId("view-world")).toBeInTheDocument();
    const panel = await screen.findByTestId("entity-header");
    expect(within(panel).getByTestId("entity-title")).toHaveTextContent("Alpha Prepaid Card");
    expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-mode", "inspect");
    expect(screen.getByTestId("entity-shape")).toHaveTextContent("Prepaid issuer · kit_prepaid_issuer");

    const fields = screen.getAllByTestId("entity-field");
    expect(fields.length).toBeGreaterThan(5);
    const label = fields.find((f) => f.getAttribute("data-key") === "product_label")!;
    expect(within(label).getByTestId("entity-field-label")).toHaveTextContent("Label");
    expect(within(label).getByTestId("entity-field-value")).toHaveTextContent("Alpha Prepaid Card");
    expect(label).toBeVisible();
    // Inspect is read-only.
    expect(panelInputs()).toHaveLength(0);
    expect(screen.queryByTestId("entity-action")).toBeNull();

    // Every raw payload in the pane is a collapsed secondary view.
    const raw = screen.getByTestId("entity-raw");
    expect(raw).not.toHaveAttribute("open");
    expect(screen.getByTestId("entity-raw-json")).not.toBeVisible();
    for (const attrs of screen.queryAllByTestId("details-attrs")) {
      expect(attrs.closest("details")).not.toBeNull();
      expect(attrs.closest("details")).not.toHaveAttribute("open");
      expect(attrs).not.toBeVisible();
    }
    // The connections of the node are still listed.
    expect(screen.getAllByTestId("related-edge-row").length).toBeGreaterThan(0);
  });

  it("selecting a Pop shows its fields and its links, and another selection replaces them", async () => {
    await openWorld({
      [PRODUCT_NODE]: { status: 200, body: contract(productPayload) },
      [POP_NODE]: { status: 200, body: contract(popPayload) },
    });
    selectNode(POP_NODE);
    await waitFor(() => expect(screen.getByTestId("entity-title")).toHaveTextContent("Main Pop Segment"));
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("Pop");
    expect(
      screen.getAllByTestId("entity-section").map((s) => s.getAttribute("data-title")),
    ).toEqual(popPayload.sections.map((s) => s.title));
    expect(screen.getAllByTestId("entity-row").length).toBe(6);
    selectNode(PRODUCT_NODE);
    await waitFor(() => expect(screen.getByTestId("entity-title")).toHaveTextContent("Alpha Prepaid Card"));
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("Product");
  });

  it("in Edit the pane is a form whose changes are previewed as one batch; nothing is written before Confirm", async () => {
    const { service, user } = await openWorld({
      [PRODUCT_NODE]: { status: 200, body: contract(productPayload) },
    });
    selectNode(PRODUCT_NODE);
    await screen.findByTestId("entity-header");
    setMode("edit");
    const input = await screen.findByTestId("entity-input-product_label");
    await user.clear(input);
    await user.type(input, "Alpha Card");
    await user.selectOptions(
      screen.getByTestId("entity-input-pipeline_profile_id"),
      "funding_rail_pipeline",
    );
    expect(service.callsTo("POST", "/preview")).toHaveLength(0);
    await user.click(screen.getByTestId("entity-preview"));
    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(1));
    expect(service.callsTo("POST", "/preview")[0].body).toEqual({
      operations: [
        {
          op: "update_product",
          args: { vendor_id: "vendor_alpha", product_id: "prod_prepaid_alpha", product_label: "Alpha Card" },
        },
        {
          op: "bind_pipeline_profile",
          args: {
            vendor_id: "vendor_alpha",
            product_id: "prod_prepaid_alpha",
            pipeline_profile_id: "funding_rail_pipeline",
          },
        },
      ],
    });
    // The preview dialog opens; the draft is not changed by the form.
    expect(await screen.findByTestId("preview-dialog")).toBeInTheDocument();
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
  });

  it("in Edit an object of the entity is edited through the generated controls of the session's catalog, not as JSON", async () => {
    // ADR-0012 decision 26: structured at every depth. The page hands the
    // pane the catalog it read from `GET /session/{id}/operations`.
    const { service, user } = await openWorld({
      [PRODUCT_NODE]: { status: 200, body: contract(productPayload) },
    });
    expect(captured.catalog().body.operations.some((entry) => entry.name === "update_product")).toBe(true);
    selectNode(PRODUCT_NODE);
    await screen.findByTestId("entity-header");
    setMode("edit");
    const friction = await screen.findByTestId("entity-input-onboarding_friction");
    expect(friction).toHaveAttribute("data-control", "structured");
    expect(document.querySelectorAll("[data-testid='entity-panel'] textarea")).toHaveLength(0);
    const max = within(friction).getByLabelText("onboarding_friction.max") as HTMLInputElement;
    expect([max.type, max.getAttribute("inputmode")]).toEqual(["text", "decimal"]);
    await user.clear(max);
    await user.type(max, "0.4");
    await user.click(screen.getByTestId("entity-preview"));
    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(1));
    expect(service.callsTo("POST", "/preview")[0].body).toEqual({
      operations: [
        {
          op: "update_product",
          args: {
            vendor_id: "vendor_alpha",
            product_id: "prod_prepaid_alpha",
            onboarding_friction: { min: 0.1, max: 0.4 },
          },
        },
      ],
    });
  });

  it("an action of the entity opens the operation form with its ids", async () => {
    const { user } = await openWorld({
      [PRODUCT_NODE]: { status: 200, body: contract(productPayload) },
    });
    selectNode(PRODUCT_NODE);
    await screen.findByTestId("entity-header");
    setMode("edit");
    const rename = (await screen.findAllByTestId("entity-action")).find(
      (b) => b.getAttribute("data-op") === "rename_product",
    )!;
    await user.click(rename);
    const form = await screen.findByTestId("operation-form");
    expect(form).toHaveAttribute("data-op", "rename_product");
    expect((within(form).getByTestId("arg-product_id") as HTMLInputElement).value).toBe(
      "prod_prepaid_alpha",
    );
  });

  it("when the service has no labeled fields the pane shows the node's own, and the page stays up", async () => {
    await openWorld({});
    selectNode(PRODUCT_NODE);
    const note = await screen.findByTestId("entity-fallback");
    expect(note).toHaveAttribute("data-status", "404");
    expect(screen.getByTestId("entity-title")).toHaveTextContent("Alpha Prepaid Card");
    expect(screen.getAllByTestId("entity-field").length).toBeGreaterThan(0);
    expect(screen.getByTestId("entity-raw")).not.toHaveAttribute("open");
  });
});

describe("the kit catalogue on the page (criterion 18)", () => {
  it("Inspect shows the catalogue; Apply appears in Edit and opens the kit's form", async () => {
    const { user } = await openWorld({});
    openView("kits");
    const slot = screen.getByTestId("slot-kits");
    await waitFor(() => expect(within(slot).getAllByTestId("kit-item")).toHaveLength(SERVICE_KITS.length));
    expect(menuControl("mode-switch")).toHaveAttribute("data-mode", "inspect");
    const first = within(slot).getAllByTestId("kit-item")[0];
    expect(within(first).getByTestId("kit-shape")).toHaveTextContent(SERVICE_KITS[0].shape as string);
    expect(within(first).getByTestId("kit-authors").textContent).toContain(SERVICE_KITS[0].authors as string);
    expect(within(slot).queryByTestId("kit-apply")).toBeNull();

    setMode("edit");
    const apply = within(slot).getAllByTestId("kit-apply");
    expect(apply).toHaveLength(SERVICE_KITS.length);
    await user.click(apply[0]);
    // The kit's form opens in the Kits view, beside the catalogue: no dialog.
    const form = await screen.findByTestId("operation-form");
    expect(form).toHaveAttribute("data-op", SERVICE_KITS[0].name);
    expect(screen.getByTestId("kit-form").contains(form)).toBe(true);
    expect(screen.queryByTestId("operation-form-dialog")).toBeNull();

    // Back in Inspect the catalogue stays and Apply is gone.
    await user.click(screen.getByTestId("operation-form-cancel"));
    setMode("inspect");
    expect(within(slot).getAllByTestId("kit-item")).toHaveLength(SERVICE_KITS.length);
    expect(within(slot).queryByTestId("kit-apply")).toBeNull();
  });
});
