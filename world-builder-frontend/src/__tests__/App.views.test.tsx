/* The six views of the page (chapter 104 acceptance criteria 1, 2, 6, 7, 8,
 * 9 and 10; ADR-0012 decision 39), on the page itself with a mocked `fetch`.
 *
 * The world of these tests is the valid world the service answered for the
 * captured payloads (`open_valid`: two vendors with a product each and one
 * Pop, "Alpha Prepaid Card" among them). The shipped default world
 * (`prototype_v3_runtime_example`) is walked in a real browser; no payload of
 * it is captured for the page tests.
 *
 * jsdom lays nothing out. So these tests hold WHAT is on each view and what
 * is not, and which layout a view declares at a width (`data-layout`); that
 * the declared layout is the one drawn, and that the text can be read, is
 * what the browser check shows.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import type { CatalogEntry, SessionState } from "../lib/editorTypes";
import type { Diagnostic } from "../lib/types";
import {
  captured,
  fakeService,
  type Captured,
  type FakeServiceOptions,
  type RecordedCall,
} from "./editorHarness";
import { contract, popPayload, productPayload } from "./fixtures/inspectContract";
import kitCatalog from "./fixtures/kitCatalog.json";
import {
  VIEW_NAMES,
  checkRow,
  closeMenu,
  graphNodeIds,
  menuControl,
  openMenu,
  openView,
  openViewName,
  pasteYaml,
  pressGraphNode,
  selectParty,
  setMode,
  setPageWidth,
  worldItem,
  type ViewName,
} from "./viewHarness";

const SERVICE_KITS = (kitCatalog as unknown as { kits: CatalogEntry[] }).kits;
const PRODUCT_NODE = "product:vendor_alpha/prod_prepaid_alpha";
const POP_NODE = "pop:pop_main";
const NOT_GRAPH: ViewName[] = ["world", "kits", "checks", "assistant", "draft"];

const ok = <T,>(body: T): Captured<T> => ({ status: 200, body });

afterEach(() => {
  vi.restoreAllMocks();
  // The width other tests find: the one jsdom starts with.
  setPageWidth(1024);
});

/** The inspect route for the product and the Pop, a catalog with the kits of
 *  the service, and the assistant's status (not connected). */
function routes(extra?: FakeServiceOptions["extra"]) {
  return (call: RecordedCall): Captured | undefined => {
    const own = extra?.(call);
    if (own) return own;
    const [path, query = ""] = call.path.split("?");
    if (call.method === "GET" && /^\/session\/[^/]+\/inspect$/.test(path)) {
      const nodeId = new URLSearchParams(query).get("node_id") ?? "";
      if (nodeId === PRODUCT_NODE) return ok(contract(productPayload));
      if (nodeId === POP_NODE) return ok(contract(popPayload));
      return { status: 404, body: { ok: false, reason: "node_not_found", message: "no node" } };
    }
    if (call.method === "GET" && /^\/session\/[^/]+\/operations$/.test(path)) {
      return ok({ ...captured.catalog().body, kits: SERVICE_KITS });
    }
    if (call.method === "GET" && /^\/session\/[^/]+\/assistant$/.test(path)) {
      return ok({
        ok: true,
        connected: false,
        supported_provider_kinds: ["openai_compatible"],
      });
    }
    return undefined;
  };
}

/** The page with the valid world open as a draft. */
async function openWorld(options: FakeServiceOptions = {}) {
  const service = fakeService({ ...options, extra: routes(options.extra) });
  const user = userEvent.setup();
  render(<App />);
  pasteYaml("config_version: v0\n# the service is mocked\n");
  await waitFor(() => expect(screen.getByTestId("btn-open-text")).toBeEnabled());
  await user.click(screen.getByTestId("btn-open-text"));
  await screen.findByTestId("session-status");
  await waitFor(() => expect(service.callsTo("GET", "/operations")).toHaveLength(1));
  return { service, user };
}

/** The page attached to a draft the process already has open. */
async function attachTo(state: SessionState, options: FakeServiceOptions = {}) {
  const service = fakeService({
    ...options,
    current: state,
    extra: routes((call) => {
      const own = options.extra?.(call);
      if (own) return own;
      const path = call.path.split("?")[0];
      if (call.method === "GET" && /^\/session\/[^/]+$/.test(path)) return ok(state);
      return undefined;
    }),
  });
  const user = userEvent.setup();
  render(<App />);
  await screen.findByTestId("session-status");
  return { service, user };
}

const tabs = () => within(screen.getByTestId("view-tabs")).getAllByRole("tab");

/** The views that are in the document. */
const viewsInDocument = () =>
  VIEW_NAMES.filter((name) => screen.queryByTestId(`view-${name}`) !== null);

// ===========================================================================
describe("criterion 1: the page is six views, World opens, and the graph is on Graph alone", () => {
  it("lists World, Graph, Kits, Checks, Assistant and Draft as tabs, with World the one that opens", async () => {
    await openWorld();
    expect(screen.getByTestId("view-tabs")).toHaveAttribute("role", "tablist");
    expect(tabs().map((tab) => tab.textContent?.replace(/\d+$/, "").trim())).toEqual([
      "World",
      "Graph",
      "Kits",
      "Checks",
      "Assistant",
      "Draft",
    ]);
    expect(tabs().map((tab) => tab.getAttribute("data-testid"))).toEqual(
      VIEW_NAMES.map((name) => `view-tab-${name}`),
    );
    // The draft was opened from Draft; World is the view that opens with it.
    expect(openViewName()).toBe("world");
    expect(screen.getByTestId("view-tab-world")).toHaveAttribute("aria-selected", "true");
    expect(viewsInDocument()).toEqual(["world"]);
    expect(screen.getByTestId("view-world")).toHaveAttribute("role", "tabpanel");
  });

  it("one view is open at a time: the open view is the only one in the document", async () => {
    await openWorld();
    for (const name of VIEW_NAMES) {
      openView(name);
      expect(viewsInDocument()).toEqual([name]);
      expect(
        tabs()
          .filter((tab) => tab.getAttribute("aria-selected") === "true")
          .map((tab) => tab.getAttribute("data-testid")),
      ).toEqual([`view-tab-${name}`]);
      expect(screen.getByTestId("wb-app")).toHaveAttribute("data-view", name);
    }
  });

  it("the graph is absent from World, Kits, Checks, Assistant and Draft, and present on Graph", async () => {
    await openWorld();
    const graphParts = () => ({
      canvas: document.querySelectorAll(".react-flow").length,
      nodes: document.querySelectorAll(".react-flow__node").length,
      pane: screen.queryAllByTestId("graph-pane").length,
      minimap: screen.queryAllByTestId("graph-minimap").length,
      toolbar: screen.queryAllByTestId("graph-toolbar").length,
    });
    for (const name of NOT_GRAPH) {
      openView(name);
      expect(graphParts()).toEqual({ canvas: 0, nodes: 0, pane: 0, minimap: 0, toolbar: 0 });
    }
    openView("graph");
    const shown = graphParts();
    expect(shown.canvas).toBe(1);
    expect(shown.pane).toBe(1);
    expect(shown.toolbar).toBe(1);
    expect(shown.minimap).toBe(1);
    expect(shown.nodes).toBe(captured.openValid().body.analysis.graph.nodes.length);
    // And back: the canvas is taken off the page again.
    openView("world");
    expect(graphParts().canvas).toBe(0);
  });

  it("with no draft the page still has the six views; World says so and offers New world, a template and a YAML file", async () => {
    const service = fakeService();
    const user = userEvent.setup();
    render(<App />);
    expect(tabs()).toHaveLength(6);
    expect(openViewName()).toBe("world");
    const empty = screen.getByTestId("world-empty");
    expect(empty).toHaveTextContent("No draft is open");
    expect(within(empty).getByTestId("world-new-world")).toBeEnabled();
    expect(within(empty).getByTestId("world-file-input")).toHaveAttribute("type", "file");
    const select = within(empty).getByTestId("world-select-template") as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(select.options).map((o) => o.value)).toEqual([
        "",
        ...captured.templates().body.templates,
      ]),
    );
    // Every view opens and says what it needs.
    openView("kits");
    expect(screen.getByTestId("kits-no-draft")).toBeInTheDocument();
    openView("assistant");
    expect(screen.getByTestId("assistant-no-draft")).toBeInTheDocument();
    openView("checks");
    expect(screen.getByTestId("diagnostics-empty")).toBeInTheDocument();
    openView("graph");
    expect(screen.getByTestId("selection-none")).toHaveTextContent("No graph yet");
    openView("draft");
    expect(screen.getByTestId("yaml-input")).not.toHaveAttribute("readonly");

    // New world from World opens the blank template, on World.
    openView("world");
    await user.click(screen.getByTestId("world-new-world"));
    await screen.findByTestId("session-status");
    expect(service.callsTo("POST", "/session/open")[0].body).toEqual({ template: "blank_v3" });
    expect(openViewName()).toBe("world");
    expect(screen.queryByTestId("world-empty")).toBeNull();
  });

  it("a template chosen on World opens it, and Paste YAML on Draft opens Draft", async () => {
    const service = fakeService();
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByTestId("world-paste-yaml"));
    expect(openViewName()).toBe("draft");
    openView("world");
    const select = screen.getByTestId("world-select-template") as HTMLSelectElement;
    await waitFor(() => expect(select.options.length).toBeGreaterThan(1));
    await user.selectOptions(select, "blank_v3");
    await screen.findByTestId("session-status");
    expect(service.callsTo("POST", "/session/open")[0].body).toEqual({ template: "blank_v3" });
  });

  it("a draft opened while another view is open brings World up, and closing the draft returns to World", async () => {
    const { user } = await openWorld();
    openView("checks");
    await user.click(menuControl("btn-new-world"));
    await waitFor(() => expect(screen.getByTestId("session-label")).toHaveValue("blank_v3"));
    expect(openViewName()).toBe("world");

    openView("graph");
    await user.click(menuControl("btn-close-session"));
    await screen.findByTestId("session-none");
    expect(openViewName()).toBe("world");
  });

  it("the tabs follow the keyboard: Left and Right move to the next view, Home and End to the ends", async () => {
    await openWorld();
    const list = screen.getByTestId("view-tabs");
    fireEvent.keyDown(list, { key: "ArrowRight" });
    expect(openViewName()).toBe("graph");
    expect(screen.getByTestId("view-tab-graph")).toHaveFocus();
    fireEvent.keyDown(list, { key: "End" });
    expect(openViewName()).toBe("draft");
    fireEvent.keyDown(list, { key: "ArrowRight" });
    expect(openViewName()).toBe("world");
    fireEvent.keyDown(list, { key: "ArrowLeft" });
    expect(openViewName()).toBe("draft");
    fireEvent.keyDown(list, { key: "Home" });
    expect(openViewName()).toBe("world");
    // Only the open tab is a tab stop.
    expect(tabs().map((tab) => tab.tabIndex)).toEqual([0, -1, -1, -1, -1, -1]);
  });

  it("the selection stays while the author looks at another view", async () => {
    await openWorld();
    selectParty(PRODUCT_NODE);
    await screen.findByTestId("entity-title");
    for (const name of ["kits", "checks", "assistant", "draft", "graph"] as const) openView(name);
    // Graph names the party that was chosen in World.
    expect(screen.getByTestId("selection-id")).toHaveTextContent(PRODUCT_NODE);
    openView("world");
    expect(worldItem(PRODUCT_NODE)).toHaveAttribute("data-selected", "true");
    expect(await screen.findByTestId("entity-title")).toHaveTextContent("Alpha Prepaid Card");
  });

  it("Inspect and Edit use the same six views", async () => {
    await openWorld();
    setMode("edit");
    expect(tabs()).toHaveLength(6);
    for (const name of VIEW_NAMES) {
      openView(name);
      expect(viewsInDocument()).toEqual([name]);
    }
    expect(screen.getByTestId("wb-app")).toHaveAttribute("data-mode", "edit");
  });
});

// ===========================================================================
describe("criterion 2: World shows the list and the fields together, and stacks them below 1100 pixels", () => {
  it("lists the vendors with their products, the Pops and the config sections of spec 74", async () => {
    await openWorld();
    const list = within(screen.getByTestId("world-list"));
    const state = captured.openValid().body;
    // Every vendor, each with the products it owns under it.
    const vendors = list.getAllByTestId("world-vendor");
    expect(vendors.map((v) => v.getAttribute("data-node-id"))).toEqual(
      state.analysis.graph.nodes.filter((n) => n.kind === "vendor").map((n) => n.id),
    );
    const alpha = vendors.find((v) => v.getAttribute("data-node-id") === "vendor:vendor_alpha")!;
    expect(
      within(alpha)
        .getAllByTestId("world-item")
        .map((item) => [item.getAttribute("data-kind"), item.textContent]),
    ).toEqual([
      ["vendor", expect.stringContaining("Vendor Alpha")],
      ["product", expect.stringContaining("Alpha Prepaid Card")],
    ]);
    expect(
      within(list.getByTestId("world-pops"))
        .getAllByTestId("world-item")
        .map((item) => item.getAttribute("data-node-id")),
    ).toEqual([POP_NODE]);
    // The sections, so one opens without the graph.
    for (const section of [
      "scenario",
      "simulation",
      "money",
      "currency_catalog",
      "fx",
      "calendars",
      "regions",
      "pipeline",
      "world",
      "control_defaults",
    ]) {
      expect(list.getByTestId(`section-${section}`)).toBeInTheDocument();
    }
  });

  it("at 1280 the list and the labeled fields of the selected party are side by side", async () => {
    setPageWidth(1280);
    await openWorld();
    const view = screen.getByTestId("view-world");
    expect(view).toHaveAttribute("data-layout", "side");
    selectParty(PRODUCT_NODE);
    await screen.findByTestId("entity-title");
    // Both are on the view: the list, and the fields with their labels and values.
    expect(within(view).getByTestId("world-list")).toBeInTheDocument();
    const fields = within(within(view).getByTestId("world-fields")).getAllByTestId("entity-field");
    const label = fields.find((f) => f.getAttribute("data-key") === "product_label")!;
    expect(within(label).getByTestId("entity-field-label")).toHaveTextContent("Label");
    expect(within(label).getByTestId("entity-field-value")).toHaveTextContent("Alpha Prepaid Card");
    const cls = fields.find((f) => f.getAttribute("data-key") === "product_class")!;
    expect(within(cls).getByTestId("entity-field-label")).toHaveTextContent("Class");
    expect(within(cls).getByTestId("entity-field-value")).toHaveTextContent(
      "RetailPayment-Card-Prepaid",
    );
    // The raw analysis payload stays a collapsed secondary view.
    expect(screen.getByTestId("entity-raw")).not.toHaveAttribute("open");
  });

  it("at 1024 the list sits above the fields; the fields of the selection are still shown, and Back to list returns to the list", async () => {
    setPageWidth(1024);
    const { user } = await openWorld();
    const view = screen.getByTestId("view-world");
    expect(view).toHaveAttribute("data-layout", "stacked");
    // The list comes first in the view, the fields after it.
    const list = within(view).getByTestId("world-list");
    const fields = within(view).getByTestId("world-fields");
    expect(list.compareDocumentPosition(fields) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    selectParty(POP_NODE);
    expect(await screen.findByTestId("entity-title")).toHaveTextContent("Main Pop Segment");
    expect(within(fields).getAllByTestId("entity-field").length).toBeGreaterThan(3);
    // The list is still there, and the way back to it takes the focus there.
    await user.click(within(fields).getByTestId("back-to-list"));
    expect(list).toHaveFocus();
    expect(worldItem(POP_NODE)).toHaveAttribute("data-selected", "true");
  });

  it("the layout follows the width while the page is open", async () => {
    setPageWidth(1280);
    await openWorld();
    expect(screen.getByTestId("view-world")).toHaveAttribute("data-layout", "side");
    setPageWidth(1099);
    expect(screen.getByTestId("view-world")).toHaveAttribute("data-layout", "stacked");
    setPageWidth(1100);
    expect(screen.getByTestId("view-world")).toHaveAttribute("data-layout", "side");
    // Kits stacks at the same width.
    openView("kits");
    expect(screen.getByTestId("view-kits")).toHaveAttribute("data-layout", "side");
    setPageWidth(1024);
    expect(screen.getByTestId("view-kits")).toHaveAttribute("data-layout", "stacked");
  });

  it("the width that decides is the view's own, where the browser measures it", async () => {
    // A browser reports the width of the view through a ResizeObserver.
    const observers: { callback: ResizeObserverCallback; element: Element | null }[] = [];
    class FakeResizeObserver {
      private entry: { callback: ResizeObserverCallback; element: Element | null };
      constructor(callback: ResizeObserverCallback) {
        this.entry = { callback, element: null };
        observers.push(this.entry);
      }
      observe(element: Element) {
        this.entry.element = element;
      }
      unobserve() {}
      disconnect() {
        this.entry.element = null;
      }
    }
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);
    try {
      setPageWidth(1600);
      await openWorld();
      const view = screen.getByTestId("view-world");
      expect(view).toHaveAttribute("data-layout", "side");
      const observer = observers.find((o) => o.element === view)!;
      expect(observer).toBeDefined();
      const report = (width: number) =>
        act(() =>
          observer.callback(
            [{ contentRect: { width } } as ResizeObserverEntry],
            {} as ResizeObserver,
          ),
        );
      // The window is wide, the view is not: the view stacks.
      report(1000);
      expect(view).toHaveAttribute("data-layout", "stacked");
      report(1100);
      expect(view).toHaveAttribute("data-layout", "side");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("neither layout is a three-column page: the stylesheets have no such grid, and the layouts are keyed on data-layout", () => {
    const styles = readFileSync(resolve(__dirname, "..", "styles.css"), "utf8");
    const views = readFileSync(resolve(__dirname, "..", "views", "views.css"), "utf8");
    // The grid of the delivered page: 280px, the rest, 360px.
    for (const css of [styles, views]) {
      expect(css).not.toMatch(/grid-template-columns:\s*280px\s+1fr\s+360px/);
      expect(css).not.toMatch(/\.wb-pane-(left|right)\b/);
    }
    expect(styles).not.toMatch(/\.wb-main\s*\{/);
    // Side by side is a row, stacked is a column, of two parts.
    expect(views).toMatch(/\.wb-view-world\[data-state="world"\]\s*\{[^}]*flex-direction:\s*row/);
    expect(views).toMatch(
      /\.wb-view-world\[data-state="world"\]\[data-layout="stacked"\]\s*\{[^}]*flex-direction:\s*column/,
    );
    expect(views).toMatch(/\.wb-view-kits\[data-layout="stacked"\]\s*\{[^}]*flex-direction:\s*column/);
  });

  it("the second toolbar of the delivered page left nothing behind: no style and no element of it", async () => {
    // Chapter 104 §Chrome: "The second toolbar of the delivered page is retired."
    const sources = [
      readFileSync(resolve(__dirname, "..", "styles.css"), "utf8"),
      readFileSync(resolve(__dirname, "..", "views", "views.css"), "utf8"),
      readFileSync(resolve(__dirname, "..", "components", "chrome.css"), "utf8"),
      readFileSync(resolve(__dirname, "..", "App.tsx"), "utf8"),
      readFileSync(resolve(__dirname, "..", "components", "Chrome.tsx"), "utf8"),
    ];
    for (const source of sources) expect(source).not.toMatch(/wb-editor-toolbar/);
    await openWorld();
    for (const name of VIEW_NAMES) {
      openView(name);
      expect(document.querySelector(".wb-editor-toolbar")).toBeNull();
    }
  });

  it("the page has no side column beside the open view", async () => {
    await openWorld();
    const host = screen.getByTestId("view-host");
    for (const name of VIEW_NAMES) {
      openView(name);
      expect(Array.from(host.children).map((el) => el.getAttribute("data-testid"))).toEqual([
        `view-${name}`,
      ]);
    }
    expect(document.querySelector(".wb-main, .wb-pane-left, .wb-pane-right")).toBeNull();
  });

  it("a config section opens its labeled fields from the draft, without the graph; in Edit they are inputs that preview the section's operation", async () => {
    const { service, user } = await openWorld();
    const parsed = captured.openValid().body.document.parsed as Record<string, Record<string, unknown>>;
    await user.click(screen.getByTestId("section-simulation"));
    const pane = screen.getByTestId("section-fields");
    expect(pane).toHaveAttribute("data-section", "simulation");
    expect(within(pane).getByTestId("entity-title")).toHaveTextContent("Simulation");
    const fields = within(pane).getAllByTestId("entity-field");
    expect(fields.map((f) => f.getAttribute("data-key"))).toEqual(Object.keys(parsed.simulation));
    const tick = fields.find((f) => f.getAttribute("data-key") === "tick_wall_clock_base_ms")!;
    expect(within(tick).getByTestId("entity-field-label")).toHaveTextContent("Tick wall clock base ms");
    expect(within(tick).getByTestId("entity-field-value")).toHaveTextContent(
      String(parsed.simulation.tick_wall_clock_base_ms),
    );
    expect(tick).toHaveAttribute("data-path", "simulation.tick_wall_clock_base_ms");
    // Inspect is read-only, and nothing was asked of the inspect route.
    expect(pane.querySelectorAll("input, select, textarea")).toHaveLength(0);
    expect(service.calls.filter((c) => c.path.includes("/inspect"))).toHaveLength(0);
    expect(document.querySelector(".react-flow")).toBeNull();

    // In Edit a key the section's operation takes is an input.
    setMode("edit");
    const input = within(screen.getByTestId("section-fields")).getByTestId(
      "entity-input-tick_wall_clock_base_ms",
    );
    await user.clear(input);
    await user.type(input, "5000");
    await user.click(within(screen.getByTestId("section-fields")).getByTestId("entity-preview"));
    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(1));
    expect(service.callsTo("POST", "/preview")[0].body).toEqual({
      operations: [{ op: "set_simulation", args: { tick_wall_clock_base_ms: 5000 } }],
    });
    expect(await screen.findByTestId("preview-dialog")).toBeInTheDocument();
    // A key that is no argument of the operation stays as authored.
    await user.click(screen.getByTestId("preview-cancel"));
    const fixed = within(screen.getByTestId("section-fields"))
      .getAllByTestId("entity-field")
      .find((f) => f.getAttribute("data-key") === "agent_method_order")!;
    expect(fixed).toHaveAttribute("data-editable", "false");
  });

  it("the World section of a world with parties points at the list; it is not shown as authoring nothing, in Inspect or in Edit", async () => {
    const { user } = await openWorld();
    expect(screen.getAllByTestId("world-vendor").length).toBeGreaterThan(0);
    for (const mode of ["inspect", "edit"] as const) {
      setMode(mode);
      await user.click(screen.getByTestId("section-world"));
      const pane = screen.getByTestId("section-fields");
      expect(pane).toHaveAttribute("data-section", "world");
      expect(within(pane).getByTestId("section-no-fields")).toHaveTextContent(
        "The vendors, products and Pops of the world are the parties in the list.",
      );
      expect(pane).not.toHaveTextContent(/None authored/i);
      // No form with nothing in it.
      expect(within(pane).queryByTestId("entity-panel")).toBeNull();
      expect(within(pane).queryByTestId("entity-preview")).toBeNull();
    }
  });

  it("a section of entries that has none says so, and does not tell the author to choose one", async () => {
    const { user } = await openWorld();
    for (const section of ["calendars", "regions"]) {
      await user.click(screen.getByTestId(`section-${section}`));
      expect(screen.queryByTestId("section-entities")).toBeNull();
      const note = screen.getByTestId("section-no-fields");
      expect(note).toHaveTextContent(/^This world has no entry under (Calendars|Regions)\.$/);
      expect(note).not.toHaveTextContent(/choose one/);
    }
  });

  it("a section that the draft does not have says so, and a section of parties lists them", async () => {
    const { user } = await openWorld();
    await user.click(screen.getByTestId("section-money"));
    expect(screen.getByTestId("section-no-fields")).toHaveTextContent("The draft has no money section");
    await user.click(screen.getByTestId("section-all"));
    expect(screen.queryByTestId("section-fields")).toBeNull();
    expect(screen.getByTestId("world-nothing-selected")).toBeInTheDocument();
  });
});

// ===========================================================================
describe("criterion 6: Open fields from Graph, and Show on graph from World", () => {
  it("selecting Alpha Prepaid Card on Graph names it there, and Open fields shows its labeled fields in World", async () => {
    const { service, user } = await openWorld();
    openView("graph");
    expect(screen.getByTestId("selection-strip")).toHaveAttribute("data-selected", "none");
    expect(screen.queryByTestId("open-fields")).toBeNull();

    pressGraphNode(PRODUCT_NODE);
    const strip = within(screen.getByTestId("selection-strip"));
    expect(strip.getByTestId("selection-id")).toHaveTextContent(PRODUCT_NODE);
    expect(strip.getByTestId("selection-kind")).toHaveTextContent("product");
    expect(strip.getByTestId("selection-label")).toHaveTextContent("Alpha Prepaid Card");
    // The fields are not beside the graph, and the graph asked for none.
    expect(screen.queryByTestId("entity-panel")).toBeNull();
    expect(screen.queryByTestId("details-pane")).toBeNull();
    expect(service.calls.filter((c) => c.path.includes("/inspect"))).toHaveLength(0);

    await user.click(strip.getByTestId("open-fields"));
    expect(openViewName()).toBe("world");
    expect(await screen.findByTestId("entity-title")).toHaveTextContent("Alpha Prepaid Card");
    expect(screen.getByTestId("entity-kind")).toHaveTextContent("Product");
    const label = screen
      .getAllByTestId("entity-field")
      .find((f) => f.getAttribute("data-key") === "product_label")!;
    expect(within(label).getByTestId("entity-field-value")).toHaveTextContent("Alpha Prepaid Card");
    expect(worldItem(PRODUCT_NODE)).toHaveAttribute("data-selected", "true");
  });

  it("Show on graph from those fields returns to Graph with that product selected", async () => {
    const { user } = await openWorld();
    openView("graph");
    pressGraphNode(PRODUCT_NODE);
    await user.click(screen.getByTestId("open-fields"));
    await screen.findByTestId("entity-title");

    await user.click(within(screen.getByTestId("world-fields")).getByTestId("show-on-graph"));
    expect(openViewName()).toBe("graph");
    expect(screen.getByTestId("selection-id")).toHaveTextContent(PRODUCT_NODE);
    expect(screen.getByTestId("selection-label")).toHaveTextContent("Alpha Prepaid Card");
    expect(document.querySelector(`.react-flow__node[data-id="${PRODUCT_NODE}"]`)).toHaveClass(
      "wb-node-focused",
    );
  });

  it("a party chosen in the list of World is shown on Graph the same way, and World offers Show on graph only for a selection", async () => {
    const { user } = await openWorld();
    expect(screen.queryByTestId("show-on-graph")).toBeNull();
    selectParty(POP_NODE);
    await user.click(await screen.findByTestId("show-on-graph"));
    expect(openViewName()).toBe("graph");
    expect(screen.getByTestId("selection-id")).toHaveTextContent(POP_NODE);
    // A config section is no node of the graph.
    openView("world");
    await user.click(screen.getByTestId("section-scenario"));
    expect(screen.queryByTestId("show-on-graph")).toBeNull();
  });

  it("a selected edge is named on Graph and opens in World", async () => {
    const { user } = await openWorld();
    openView("world");
    selectParty(POP_NODE);
    await screen.findByTestId("entity-title");
    // A connection of the Pop, chosen in World.
    await user.click(screen.getAllByTestId("related-edge-row")[0]);
    openView("graph");
    const strip = within(screen.getByTestId("selection-strip"));
    expect(screen.getByTestId("selection-strip")).toHaveAttribute("data-selected", "edge");
    expect(strip.getByTestId("selection-id").textContent).toContain(POP_NODE);
    await user.click(strip.getByTestId("open-fields"));
    expect(openViewName()).toBe("world");
    expect(screen.getByTestId("details-pane")).toBeInTheDocument();
  });
});

// ===========================================================================
describe("criterion 7: Checks offers Open party and, with a graph target, Show on graph", () => {
  const AT_POP: Diagnostic = {
    code: "E_POP_COUNT_INVALID",
    message: "pop_count must be > 0",
    path: "world.pops[pop_main].pop_count",
    severity: "error",
    node_id: POP_NODE,
    graph_view: "topology",
    section: "world",
  };
  const NO_TARGET: Diagnostic = {
    code: "E_METHOD_ORDER_INVALID",
    message: "agent_method_order must be ['Onboard','Transact']",
    path: "simulation.agent_method_order",
    severity: "error",
    node_id: null,
    section: "simulation",
  };
  // A warning of the loader that names no party: the service gives it no
  // node, no path and no section (a warning whose message quotes the id of
  // one party comes with that party's node, like WITH_TARGET).
  const NAMES_NOTHING: Diagnostic = {
    code: "W_NO_PACING",
    message: "tick_wall_clock_base_ms=0 disables pacing; ticks will run as fast as possible",
    path: null,
    severity: "warning",
    node_id: null,
    section: null,
  };

  function invalidWorld(): SessionState {
    const state = captured.openValid().body;
    return {
      ...state,
      valid: false,
      validation: {
        ...state.validation,
        valid: false,
        errors: [AT_POP, NO_TARGET],
        warnings: [NAMES_NOTHING],
      },
      analysis: { ...state.analysis, warnings: [], errors: [], unresolved_refs: [] },
    };
  }

  it("lists every diagnostic with its code, message and location", async () => {
    await attachTo(invalidWorld());
    const row = checkRow("E_POP_COUNT_INVALID");
    expect(within(row).getByTestId("diagnostic-code")).toHaveTextContent("E_POP_COUNT_INVALID");
    expect(within(row).getByTestId("diagnostic-message")).toHaveTextContent("pop_count must be > 0");
    expect(within(row).getByTestId("diagnostic-location")).toHaveTextContent(
      "world.pops[pop_main].pop_count",
    );
    expect(screen.getByTestId("checks-summary")).toHaveAttribute("data-errors", "2");
    expect(screen.getByTestId("checks-summary")).toHaveAttribute("data-warnings", "1");
    // The tab says how many there are, on every view.
    expect(screen.getByTestId("view-tab-count-checks")).toHaveTextContent("3");
  });

  it("a diagnostic with a graph target offers both; Open party shows the named party in World", async () => {
    const { user } = await attachTo(invalidWorld());
    const row = checkRow("E_POP_COUNT_INVALID");
    expect(within(row).getByTestId("open-party")).toBeEnabled();
    expect(within(row).getByTestId("show-on-graph")).toBeInTheDocument();
    expect(within(row).queryByTestId("diagnostic-no-target")).toBeNull();

    await user.click(within(row).getByTestId("open-party"));
    expect(openViewName()).toBe("world");
    expect(await screen.findByTestId("entity-title")).toHaveTextContent("Main Pop Segment");
    expect(worldItem(POP_NODE)).toHaveAttribute("data-selected", "true");
    // Inspect: no field is opened.
    expect(screen.getByTestId("slot-entity")).toHaveAttribute("data-focus-path", "");
  });

  it("in Edit Open party also opens the field the diagnostic names", async () => {
    const { user } = await attachTo(invalidWorld());
    setMode("edit");
    await user.click(within(checkRow("E_POP_COUNT_INVALID")).getByTestId("open-party"));
    const slot = screen.getByTestId("slot-entity");
    expect(slot).toHaveAttribute("data-focus-node-id", POP_NODE);
    expect(slot).toHaveAttribute("data-focus-path", "world.pops[pop_main].pop_count");
  });

  it("Show on graph opens Graph on the target", async () => {
    const { user } = await attachTo(invalidWorld());
    await user.click(within(checkRow("E_POP_COUNT_INVALID")).getByTestId("show-on-graph"));
    expect(openViewName()).toBe("graph");
    expect(screen.getByTestId("selection-id")).toHaveTextContent(POP_NODE);
    expect(document.querySelector(`.react-flow__node[data-id="${POP_NODE}"]`)).toHaveClass(
      "wb-node-focused",
    );
  });

  it("a diagnostic with no graph target says so, offers no Show on graph, and Open party opens the config section it is about", async () => {
    const { user } = await attachTo(invalidWorld());
    const row = checkRow("E_METHOD_ORDER_INVALID");
    expect(row).toHaveAttribute("data-has-target", "false");
    expect(within(row).getByTestId("diagnostic-no-target")).toHaveTextContent("no graph target");
    expect(within(row).queryByTestId("show-on-graph")).toBeNull();
    setMode("edit");
    await user.click(within(checkRow("E_METHOD_ORDER_INVALID")).getByTestId("open-party"));
    expect(openViewName()).toBe("world");
    expect(screen.getByTestId("section-fields")).toHaveAttribute("data-section", "simulation");
    expect(screen.getByTestId("section-simulation")).toHaveAttribute("data-active", "true");
    // The field the diagnostic names is the one to open.
    expect(screen.getByTestId("slot-section")).toHaveAttribute(
      "data-focus-path",
      "simulation.agent_method_order",
    );
    // The section shows its own diagnostics.
    expect(
      within(screen.getByTestId("section-fields"))
        .getAllByTestId("diagnostic-row")
        .map((r) => r.getAttribute("data-code")),
    ).toEqual(["E_METHOD_ORDER_INVALID"]);
  });

  it("a diagnostic that names neither a party nor a section still offers Open party, disabled, and says why", async () => {
    await attachTo(invalidWorld());
    const row = checkRow("W_NO_PACING");
    expect(within(row).getByTestId("open-party")).toBeDisabled();
    expect(within(row).getByTestId("diagnostic-no-party")).toHaveTextContent("names no party");
    expect(within(row).getByTestId("diagnostic-no-target")).toBeInTheDocument();
  });

  it("the list is the draft's after every confirm and undo", async () => {
    const service = fakeService({ extra: routes() });
    const user = userEvent.setup();
    render(<App />);
    await user.click(menuControl("btn-new-world"));
    await screen.findByTestId("session-status");
    const codes = () => {
      openView("checks");
      return screen.queryAllByTestId("diagnostic-row").map((r) => r.getAttribute("data-code"));
    };
    expect(codes()).toEqual(["E_WORLD_MISSING_VENDOR"]);
    // A preview shows its own diagnostics and leaves the list as the draft is.
    setMode("edit");
    openView("world");
    await user.type(screen.getByTestId("operations-filter"), "set_scenario");
    await user.click(
      screen.getAllByTestId("operation-item").find((b) => b.getAttribute("data-op") === "set_scenario")!,
    );
    await user.click(await screen.findByTestId("operation-form-submit"));
    await screen.findByTestId("preview-dialog");
    expect(codes()).toEqual(["E_WORLD_MISSING_VENDOR"]);
    await user.click(screen.getByTestId("preview-confirm"));
    await waitFor(() => expect(service.callsTo("POST", "/apply")).toHaveLength(1));
    await waitFor(() => expect(codes()).toEqual(["E_WORLD_MISSING_POP"]));
    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() => expect(codes()).toEqual(["E_WORLD_MISSING_VENDOR"]));
  });
});

// ===========================================================================
describe("criterion 8: Kits, Assistant and Draft each have the view to themselves", () => {
  it("a kit is chosen on Kits and previewed from there; the form is in the view, the preview is the dialog", async () => {
    const { service, user } = await openWorld();
    openView("kits");
    // Inspect: the catalogue, each kit with the shape it creates; no form.
    const catalogue = within(screen.getByTestId("slot-kits"));
    expect(catalogue.getAllByTestId("kit-item")).toHaveLength(SERVICE_KITS.length);
    expect(
      catalogue.getAllByTestId("kit-shape").map((el) => el.textContent),
    ).toEqual(SERVICE_KITS.map((kit) => kit.shape));
    expect(screen.getByTestId("kit-form-inspect")).toBeInTheDocument();
    expect(catalogue.queryByTestId("kit-apply")).toBeNull();
    // Switch to Edit from the view itself.
    await user.click(screen.getByTestId("kits-switch-to-edit"));
    expect(screen.getByTestId("mode-indicator")).toHaveAttribute("data-mode", "edit");
    expect(screen.getByTestId("kit-form-empty")).toBeInTheDocument();

    const kit = "kit_attach_channel";
    await user.click(
      catalogue.getAllByTestId("kit-apply").find((b) => b.getAttribute("data-kit") === kit)!,
    );
    const form = await screen.findByTestId("operation-form");
    expect(screen.getByTestId("view-kits").contains(form)).toBe(true);
    expect(form).toHaveAttribute("data-presentation", "inline");
    expect(screen.queryByTestId("operation-form-dialog")).toBeNull();
    expect(screen.getByTestId("view-kits")).toHaveAttribute("data-form-open", "true");
    expect(
      catalogue.getAllByTestId("kit-item").find((li) => li.getAttribute("data-kit") === kit),
    ).toHaveAttribute("data-chosen", "true");

    // Preview from Kits: the ordinary preview dialog, and nothing is applied.
    await user.type(screen.getByTestId("arg-pop_id"), "pop_main");
    await user.type(screen.getByTestId("arg-product_id"), "prod_card_acceptance");
    await user.type(screen.getByTestId("arg-spend_share"), "0.5");
    await user.click(screen.getByTestId("operation-form-submit"));
    expect(await screen.findByTestId("preview-dialog")).toBeInTheDocument();
    const sent = service.callsTo("POST", "/preview");
    expect(sent).toHaveLength(1);
    expect(sent[0].body.operations).toHaveLength(1);
    expect(sent[0].body.operations[0].op).toBe(kit);
    expect(sent[0].body.operations[0].args).toMatchObject({ pop_id: "pop_main", spend_share: 0.5 });
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(openViewName()).toBe("kits");
    // Edit arguments brings the kit's form back in the Kits view, with what was sent.
    await user.click(screen.getByTestId("preview-edit"));
    const again = await screen.findByTestId("operation-form");
    expect(again).toHaveAttribute("data-presentation", "inline");
    expect(screen.getByTestId("arg-pop_id")).toHaveValue("pop_main");
  });

  it("what is typed in a kit's form is kept while the author looks at another view", async () => {
    const { user } = await openWorld();
    setMode("edit");
    openView("kits");
    await user.click(
      screen.getAllByTestId("kit-apply").find((b) => b.getAttribute("data-kit") === "kit_attach_channel")!,
    );
    await user.type(await screen.findByTestId("arg-pop_id"), "pop_main");
    await user.type(screen.getByTestId("arg-spend_share"), "0.25");
    // The id to give is looked up in World.
    openView("world");
    expect(screen.queryByTestId("operation-form")).toBeNull();
    openView("kits");
    expect(screen.getByTestId("operation-form")).toHaveAttribute("data-op", "kit_attach_channel");
    expect(screen.getByTestId("arg-pop_id")).toHaveValue("pop_main");
    expect(screen.getByTestId("arg-spend_share")).toHaveValue("0.25");
    // Cancel closes it; the next form of that kit starts empty.
    await user.click(screen.getByTestId("operation-form-cancel"));
    expect(screen.queryByTestId("operation-form")).toBeNull();
    await user.click(
      screen.getAllByTestId("kit-apply").find((b) => b.getAttribute("data-kit") === "kit_attach_channel")!,
    );
    expect(await screen.findByTestId("arg-pop_id")).toHaveValue("");
  });

  it("Kits stacks the catalogue above the form below 1100 pixels, with a way back to the catalogue", async () => {
    setPageWidth(1024);
    const { user } = await openWorld();
    setMode("edit");
    openView("kits");
    const view = screen.getByTestId("view-kits");
    expect(view).toHaveAttribute("data-layout", "stacked");
    const catalogue = screen.getByTestId("slot-kits");
    const form = screen.getByTestId("kit-form");
    expect(catalogue.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await user.click(within(form).getByTestId("back-to-catalogue"));
    expect(catalogue).toHaveFocus();
  });

  it("the assistant's connection fields are on Assistant, and nowhere else", async () => {
    await openWorld();
    for (const name of ["world", "graph", "kits", "checks", "draft"] as const) {
      openView(name);
      expect(screen.queryByTestId("assistant-panel")).toBeNull();
      expect(screen.queryByTestId("assistant-form")).toBeNull();
    }
    openView("assistant");
    const slot = within(await screen.findByTestId("slot-assistant"));
    await slot.findByTestId("assistant-form");
    for (const id of [
      "assistant-provider",
      "assistant-base-url",
      "assistant-api-key",
      "assistant-model",
      "assistant-connect",
    ]) {
      expect(slot.getByTestId(id)).toBeInTheDocument();
    }
    expect(screen.getByTestId("view-assistant").contains(slot.getByTestId("assistant-form"))).toBe(
      true,
    );
  });

  it("the draft YAML and Validate are on Draft, with Normalize, Analyze and the normalized preview", async () => {
    const { user } = await openWorld({
      extra: (call) => {
        if (call.method !== "POST") return undefined;
        if (call.path === "/analyze") return ok(captured.openValid().body.analysis);
        if (call.path === "/normalize") {
          return ok({
            valid: true,
            errors: [],
            warnings: [],
            normalized_yaml: "config_version: v0\nnormalized: true\n",
            normalized_json: {},
            revalidates: true,
          });
        }
        return undefined;
      },
    });
    for (const name of ["world", "graph", "kits", "checks", "assistant"] as const) {
      openView(name);
      for (const id of ["yaml-input", "btn-validate", "btn-normalize", "btn-analyze"]) {
        expect(screen.queryByTestId(id)).toBeNull();
      }
    }
    const view = within(openView("draft"));
    const yaml = view.getByTestId("yaml-input") as HTMLTextAreaElement;
    expect(yaml.value).toBe(captured.openValid().body.document.yaml_text);
    // The text of an open draft changes through operations only.
    expect(yaml).toHaveAttribute("readonly");
    expect(view.getByTestId("yaml-readonly-hint")).toBeInTheDocument();
    for (const id of ["btn-validate", "btn-normalize", "btn-analyze", "btn-download", "file-input"]) {
      expect(view.getByTestId(id)).toBeInTheDocument();
    }
    expect(view.queryByTestId("normalized-preview")).toBeNull();
    await user.click(view.getByTestId("btn-normalize"));
    expect(await view.findByTestId("normalized-preview")).toHaveTextContent("normalized: true");
    expect(view.getByTestId("btn-download")).toBeEnabled();
  });
});

// ===========================================================================
describe("criterion 9: the chrome and the hard-error banner are on every view", () => {
  it("Undo, Save draft, Export and the validity badge are on the chrome whatever view is open", async () => {
    await openWorld();
    for (const name of VIEW_NAMES) {
      openView(name);
      const chrome = within(screen.getByTestId("chrome"));
      for (const id of ["btn-undo", "btn-save-draft", "btn-export", "valid-badge"]) {
        expect(chrome.getByTestId(id)).toBeInTheDocument();
      }
      expect(chrome.getByTestId("valid-badge")).toHaveTextContent("VALID");
      // The draft name and whether it is saved.
      expect(chrome.getByTestId("session-label")).toHaveValue("prototype_v0.yaml");
      expect(chrome.getByTestId("session-dirty")).toHaveTextContent("saved");
      // None of it is inside the view.
      expect(within(screen.getByTestId(`view-${name}`)).queryByTestId("btn-undo")).toBeNull();
    }
  });

  it("the bar shows the draft name whole: the field is as wide as the name, and its title carries it", async () => {
    const { user } = await openWorld();
    const label = captured.openValid().body.label;
    const field = screen.getByTestId("session-label") as HTMLInputElement;
    expect(field).toHaveValue(label);
    // The name is reached without moving the caret in the field: in its title.
    expect(field.title.split("\n")[0]).toBe(label);
    // The field sits in a cell that takes its width from the name it holds.
    const cell = screen.getByTestId("session-name");
    expect(cell).toContainElement(field);
    expect(cell).toHaveAttribute("data-name", label);
    expect(within(screen.getByTestId("chrome")).getByTestId("session-name")).toBe(cell);
    await user.clear(field);
    await user.type(field, "a longer name than the field was wide enough for");
    expect(cell).toHaveAttribute("data-name", "a longer name than the field was wide enough for");
    expect(field.title.split("\n")[0]).toBe("a longer name than the field was wide enough for");

    // The stylesheets: the cell is sized by the copy of the name, counts
    // for its least width on the bar and grows no wider than the name; the
    // field fills the cell. No rule gives the field a width in pixels.
    const chrome = readFileSync(resolve(__dirname, "..", "components", "chrome.css"), "utf8");
    const styles = readFileSync(resolve(__dirname, "..", "styles.css"), "utf8");
    const rule = (css: string, selector: string) =>
      new RegExp(`${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? "";
    expect(rule(chrome, ".wb-chrome .wb-session-name::after")).toMatch(/content:\s*attr\(data-name\)/);
    const cellRule = rule(chrome, ".wb-chrome .wb-session-name");
    expect(cellRule).toMatch(/display:\s*grid/);
    expect(cellRule).toMatch(/flex:\s*1 1 \d+px/);
    expect(cellRule).toMatch(/max-width:\s*max-content/);
    expect(rule(chrome, ".wb-chrome .wb-session-label")).toMatch(/width:\s*100%/);
    for (const css of [chrome, styles]) {
      expect(css).not.toMatch(/\.wb-session-label\s*\{[^}]*\bwidth:\s*\d+px/);
    }
  });

  it("a draft with hard errors keeps its banner on every view, and the actions work from each", async () => {
    const service = fakeService({ extra: routes() });
    const user = userEvent.setup();
    render(<App />);
    await user.click(menuControl("btn-new-world"));
    await screen.findByTestId("session-status");
    for (const name of VIEW_NAMES) {
      openView(name);
      const banner = screen.getByTestId("draft-banner");
      expect(banner).toHaveTextContent("cannot be exported");
      expect(screen.getByTestId(`view-${name}`).contains(banner)).toBe(false);
      expect(screen.getByTestId("valid-badge")).toHaveTextContent("INVALID");
    }
    // Export is refused from a view that is not World, and says so there.
    openView("kits");
    await user.click(screen.getByTestId("btn-export"));
    expect(await screen.findByTestId("export-refusal")).toHaveAttribute("data-reason", "export_refused");
    expect(openViewName()).toBe("kits");
    // Save draft from Checks.
    openView("checks");
    await user.click(screen.getByTestId("btn-save-draft"));
    expect(await screen.findByTestId("save-result")).toBeInTheDocument();
    expect(service.callsTo("POST", "/save")).toHaveLength(1);
    expect(openViewName()).toBe("checks");
  });

  it("Undo is reached from every view and the view stays", async () => {
    const service = fakeService({ extra: routes() });
    const user = userEvent.setup();
    render(<App />);
    await user.click(menuControl("btn-new-world"));
    await screen.findByTestId("session-status");
    setMode("edit");
    await user.type(screen.getByTestId("operations-filter"), "set_scenario");
    await user.click(
      screen.getAllByTestId("operation-item").find((b) => b.getAttribute("data-op") === "set_scenario")!,
    );
    await user.click(await screen.findByTestId("operation-form-submit"));
    await user.click(await screen.findByTestId("preview-confirm"));
    await waitFor(() => expect(screen.getByTestId("btn-undo")).toBeEnabled());
    openView("draft");
    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() => expect(service.callsTo("POST", "/undo")).toHaveLength(1));
    expect(openViewName()).toBe("draft");
    await waitFor(() => expect(screen.getByTestId("btn-undo")).toBeDisabled());
  });
});

// ===========================================================================
describe("the menu of the chrome", () => {
  const MENU_ITEMS = [
    "btn-new-world",
    "select-template",
    "menu-file-input",
    "btn-reopen-draft",
    "btn-close-session",
    "btn-redo",
    "mode-inspect",
    "mode-edit",
  ];

  it("holds New world, Open a template, Open YAML, Reopen draft, Close, Redo and the Inspect / Edit switch, and only while it is open", async () => {
    await openWorld();
    const button = screen.getByTestId("chrome-menu-button");
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByTestId("chrome-menu")).toHaveAttribute("data-open", "false");
    for (const id of MENU_ITEMS) expect(screen.queryByTestId(id)).toBeNull();

    const items = within(openMenu());
    expect(button).toHaveAttribute("aria-expanded", "true");
    for (const id of MENU_ITEMS) expect(items.getByTestId(id)).toBeInTheDocument();
    // Undo, Save draft and Export are not folded into it.
    for (const id of ["btn-undo", "btn-save-draft", "btn-export"]) {
      expect(items.queryByTestId(id)).toBeNull();
    }
    closeMenu();
    for (const id of MENU_ITEMS) expect(screen.queryByTestId(id)).toBeNull();
  });

  it("closes on Escape, giving the focus back to its button, and on a press outside it", async () => {
    await openWorld();
    openMenu();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("chrome-menu-items")).toBeNull();
    expect(screen.getByTestId("chrome-menu-button")).toHaveFocus();

    openMenu();
    fireEvent.mouseDown(screen.getByTestId("view-world"));
    expect(screen.queryByTestId("chrome-menu-items")).toBeNull();
    // A press inside it leaves it open.
    const items = openMenu();
    fireEvent.mouseDown(items);
    expect(screen.getByTestId("chrome-menu-items")).toBeInTheDocument();
  });

  it("closes when an item is chosen; the Inspect / Edit switch changes the mode the chrome shows", async () => {
    await openWorld();
    expect(screen.getByTestId("mode-indicator")).toHaveTextContent("Inspect");
    fireEvent.click(menuControl("mode-edit"));
    expect(screen.queryByTestId("chrome-menu-items")).toBeNull();
    expect(screen.getByTestId("mode-indicator")).toHaveAttribute("data-mode", "edit");
    expect(screen.getByTestId("mode-indicator")).toHaveTextContent("Edit");
    expect(menuControl("mode-edit")).toHaveAttribute("aria-pressed", "true");
    expect(menuControl("mode-inspect")).toHaveAttribute("aria-pressed", "false");
  });

  it("Open YAML in the menu opens the chosen file as a draft", async () => {
    const service = fakeService({ extra: routes() });
    render(<App />);
    const text = "config_version: v0\n# from the menu\n";
    const file = { name: "from-menu.yaml", text: () => Promise.resolve(text) };
    fireEvent.change(menuControl("menu-file-input"), { target: { files: [file] } });
    await screen.findByTestId("session-status");
    expect(service.callsTo("POST", "/session/open")[0].body).toEqual({
      yaml_text: text,
      label: "from-menu.yaml",
    });
    expect(screen.queryByTestId("chrome-menu-items")).toBeNull();
    expect(openViewName()).toBe("world");
  });
});

// ===========================================================================
describe("criterion 10: the viewer of spec 74 still loads, validates, visualizes and exports", () => {
  const NORMALIZED = "config_version: v0\nscenario:\n  id: prototype_vendor_pop_v1\n";

  function viewerService() {
    const valid = captured.openValid().body;
    return fakeService({
      extra: (call) => {
        if (call.method !== "POST") return undefined;
        if (call.path === "/analyze") return ok(valid.analysis);
        if (call.path === "/validate") return ok(valid.validation);
        if (call.path === "/normalize") {
          return ok({
            valid: true,
            errors: [],
            warnings: [],
            normalized_yaml: NORMALIZED,
            normalized_json: {},
            revalidates: true,
          });
        }
        return undefined;
      },
    });
  }

  beforeEach(() => {
    delete (URL as unknown as Record<string, unknown>).createObjectURL;
    delete (URL as unknown as Record<string, unknown>).revokeObjectURL;
  });

  it("paste, Validate, Analyze and Normalize with no session: the world of the run is what World, Graph and Checks show", async () => {
    const service = viewerService();
    const user = userEvent.setup();
    render(<App />);
    const text = "config_version: v0\n# a pasted world\n";
    pasteYaml(text);

    await user.click(screen.getByTestId("btn-validate"));
    await waitFor(() => expect(screen.getByTestId("valid-badge")).toHaveTextContent("VALID"));
    expect(service.callsTo("POST", "/validate")[0].body).toEqual({ yaml_text: text });
    expect(screen.getByTestId("draft-run-summary")).toHaveAttribute("data-mode", "validate");

    await user.click(screen.getByTestId("btn-analyze"));
    await waitFor(() =>
      expect(screen.getByTestId("draft-run-summary")).toHaveAttribute("data-mode", "analyze"),
    );
    // The page stays on Draft; the run names where its world is shown.
    expect(openViewName()).toBe("draft");
    await user.click(screen.getByTestId("draft-open-world"));
    expect(openViewName()).toBe("world");
    expect(worldItem(PRODUCT_NODE)).toHaveTextContent("Alpha Prepaid Card");
    // Selecting shows the viewer's own labeled details: no session is asked.
    selectParty(PRODUCT_NODE);
    expect(screen.getByTestId("details-id")).toHaveTextContent(PRODUCT_NODE);
    expect(screen.getByTestId("details-label")).toHaveTextContent("Alpha Prepaid Card");
    expect(graphNodeIds()).toEqual(
      expect.arrayContaining([PRODUCT_NODE, POP_NODE, "vendor:vendor_alpha"]),
    );
    expect(checkRow("W_INSTRUMENT_NO_BALANCE_CONTAINER")).toBeInTheDocument();

    // No editor session was opened by any of it.
    expect(screen.getByTestId("session-none")).toBeInTheDocument();
    expect(service.callsTo("POST", "/session/open")).toHaveLength(0);
    expect(service.calls.filter((c) => c.path.includes("/inspect"))).toHaveLength(0);
  });

  it("Normalize shows the normalized YAML, and Download normalized exports it unchanged", async () => {
    viewerService();
    const user = userEvent.setup();
    render(<App />);
    pasteYaml("config_version: v0\n");
    expect(screen.getByTestId("btn-download")).toBeDisabled();
    await user.click(screen.getByTestId("btn-normalize"));
    expect(await screen.findByTestId("normalized-preview")).toHaveTextContent(
      "id: prototype_vendor_pop_v1",
    );

    const blobs: Blob[] = [];
    const names: string[] = [];
    Object.assign(URL, {
      createObjectURL: vi.fn((blob: Blob) => {
        blobs.push(blob);
        return "blob:viewer";
      }),
      revokeObjectURL: vi.fn(),
    });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      names.push(this.download);
    });
    await user.click(screen.getByTestId("btn-download"));
    expect(names).toEqual(["world-config.normalized.yaml"]);
    expect(blobs).toHaveLength(1);
    expect(blobs[0].size).toBe(new Blob([NORMALIZED]).size);
  });

  it("the text of a closed draft stays on Draft for the viewer", async () => {
    const { user } = await openWorld();
    const text = captured.openValid().body.document.yaml_text;
    await user.click(menuControl("btn-close-session"));
    await screen.findByTestId("session-none");
    openView("draft");
    const yaml = screen.getByTestId("yaml-input") as HTMLTextAreaElement;
    expect(yaml.value).toBe(text);
    expect(yaml).not.toHaveAttribute("readonly");
  });
});
