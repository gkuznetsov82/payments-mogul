/* Chapter 104 (World Builder views), acceptance criteria 1-10, on the page
 * itself with a mocked `fetch`. Written from the text of the chapter by
 * someone who did not build the page; every test is named after the
 * criterion it holds.
 *
 * WHAT THESE TESTS CAN SHOW. jsdom lays nothing out: no element has a size,
 * nothing is "beside" or "above" anything, no text is readable or cut off,
 * and React Flow measures no node. So these tests hold
 *   - what is on each view and what is not (criteria 1, 2, 3, 8, 9);
 *   - which layout World declares at a window width (`data-layout`, the
 *     attribute the page writes for that purpose) (criterion 2);
 *   - the camera of the graph as the page states it: the zoom of the
 *     canvas, and the minimap, whose marks and viewport rectangle are SVG
 *     attributes and so exist without layout. A mark inside the rectangle is
 *     the page's own statement that the node is inside the view (3, 4, 5);
 *   - the walks between views: Open fields, Show on graph, Open party (6, 7);
 *   - the requests the page sends: preview of a kit, export, and the viewer's
 *     validate / normalize / analyze (8, 9, 10).
 * What only a browser shows is in tools/wb_views_browser_check.cjs: the two
 * viewport sizes, side by side against stacked as drawn, font size and cut
 * text, that Graph fills the view, that a node is really inside the canvas
 * after Find, a click or Fit, that a mark is really painted, and the width
 * Kits, Assistant and Draft use.
 *
 * THE WORLD. The chapter names the shipped default world. No payload of it
 * is captured for the page tests; these use the valid world the service
 * answered for the captured payloads (`open_valid`: two vendors with a
 * product each, one Pop, "Alpha Prepaid Card" among them, three warnings
 * that each name a party) and the blank world (`open_blank`: one hard error
 * that names no party). The default world itself is walked by the browser
 * check.
 */

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import type { CatalogEntry, InspectPayload } from "../lib/editorTypes";
import {
  captured,
  fakeService,
  type Captured,
  type FakeServiceOptions,
  type RecordedCall,
} from "./editorHarness";
import { contract, popPayload, productPayload } from "./fixtures/inspectContract";
import kitCatalog from "./fixtures/kitCatalog.json";
import { setPageWidth } from "./viewHarness";

// ---------------------------------------------------------------------------
// The world of these tests, read from the captured answer of the service
// ---------------------------------------------------------------------------
const VALID = captured.openValid().body;
const NODES = VALID.analysis!.graph.nodes;
const PARTIES = NODES.filter((n) => ["vendor", "product", "pop"].includes(n.kind));
const DIAGNOSTICS = [...VALID.validation.errors, ...VALID.validation.warnings];
const PRODUCT = NODES.find((n) => n.label === "Alpha Prepaid Card")!;
const KITS = (kitCatalog as unknown as { kits: CatalogEntry[] }).kits;

const VIEWS = ["World", "Graph", "Kits", "Checks", "Assistant", "Draft"] as const;
type View = (typeof VIEWS)[number];
const NOT_GRAPH = VIEWS.filter((v) => v !== "Graph");

const ok = <T,>(body: T): Captured<T> => ({ status: 200, body });

afterEach(() => {
  vi.restoreAllMocks();
  setPageWidth(1024); // the width jsdom starts with, for the next file
});

// ---------------------------------------------------------------------------
// The service, as far as the page asks it here
// ---------------------------------------------------------------------------
/** Inspect payloads by node, the catalog with the kits of the service, and
 *  the assistant's status (not connected). */
function routes(extra?: FakeServiceOptions["extra"]) {
  return (call: RecordedCall): Captured | undefined => {
    const own = extra?.(call);
    if (own) return own;
    const [path, query = ""] = call.path.split("?");
    if (call.method === "GET" && /^\/session\/[^/]+\/inspect$/.test(path)) {
      const nodeId = new URLSearchParams(query).get("node_id") ?? "";
      if (nodeId === productPayload.node_id) return ok(contract(productPayload));
      if (nodeId === popPayload.node_id) return ok(contract(popPayload));
      return { status: 404, body: { ok: false, reason: "node_not_found", message: "no node" } };
    }
    if (call.method === "GET" && /^\/session\/[^/]+\/operations$/.test(path)) {
      return ok({ ...captured.catalog().body, kits: KITS });
    }
    if (call.method === "GET" && /^\/session\/[^/]+\/assistant$/.test(path)) {
      return ok({ ok: true, connected: false, supported_provider_kinds: ["openai_compatible"] });
    }
    return undefined;
  };
}

// ---------------------------------------------------------------------------
// The page, as an author uses it
// ---------------------------------------------------------------------------
const tabs = () => within(screen.getByRole("tablist")).getAllByRole("tab");
/** A tab's name without the count a tab may carry. */
const tabName = (tab: HTMLElement) => (tab.textContent ?? "").replace(/[\s\d]+$/, "").trim();
const tab = (view: View) => {
  const found = tabs().find((t) => tabName(t) === view);
  if (!found) throw new Error(`no view named ${view}`);
  return found;
};
const openViewName = () => {
  const selected = tabs().filter((t) => t.getAttribute("aria-selected") === "true");
  expect(selected).toHaveLength(1);
  return tabName(selected[0]);
};
const viewRoot = (view: View) => screen.queryByTestId(`view-${view.toLowerCase()}`);
/** Open a view by its tab; its root. */
function open(view: View): HTMLElement {
  fireEvent.click(tab(view));
  expect(openViewName()).toBe(view);
  const root = viewRoot(view);
  expect(root).not.toBeNull();
  return root!;
}
const bar = () => screen.getByTestId("chrome");
/** A control of the menu on the bar (the menu is opened for it). */
function menuItem(name: string | RegExp): HTMLElement {
  if (!screen.queryByTestId("chrome-menu-items")) {
    fireEvent.click(within(bar()).getByRole("button", { name: /^Menu/ }));
  }
  return within(screen.getByTestId("chrome-menu-items")).getByRole("button", { name });
}

/** The page with the valid world opened as a draft FROM Draft: the author
 *  pastes YAML there and opens it. */
async function openWorldFromDraft(options: FakeServiceOptions = {}) {
  const service = fakeService({ ...options, extra: routes(options.extra) });
  const user = userEvent.setup();
  render(<App />);
  const draft = open("Draft");
  fireEvent.change(within(draft).getByRole("textbox"), {
    target: { value: 'config_version: "v0"\n# the service is mocked\n' },
  });
  const openIt = within(draft).getByTestId("btn-open-text");
  await waitFor(() => expect(openIt).toBeEnabled());
  await user.click(openIt);
  await screen.findByTestId("session-status");
  await waitFor(() => expect(service.callsTo("GET", "/operations")).toHaveLength(1));
  return { service, user };
}

/** The page with the blank world (one hard error) opened through New world. */
async function openBlankWorld(options: FakeServiceOptions = {}) {
  const service = fakeService({ ...options, extra: routes(options.extra) });
  const user = userEvent.setup();
  render(<App />);
  await user.click(menuItem("New world"));
  await screen.findByTestId("session-status");
  await waitFor(() => expect(service.callsTo("GET", "/operations")).toHaveLength(1));
  expect(service.state?.valid).toBe(false);
  return { service, user };
}

// --- the graph, as the page states it --------------------------------------
const canvases = () => document.querySelectorAll(".react-flow");
const graphNodes = () => Array.from(document.querySelectorAll<HTMLElement>(".react-flow__node"));
const graphNode = (id: string) => {
  const node = graphNodes().find((n) => n.getAttribute("data-id") === id);
  if (!node) throw new Error(`Graph draws no node ${id}`);
  return node;
};
/** The camera of the canvas: the transform React Flow writes. */
const camera = () => {
  const el = document.querySelector<HTMLElement>(".react-flow__viewport");
  if (!el) throw new Error("no canvas");
  return el.style.transform;
};
const zoomOf = (transform: string) => Number(/scale\(([^)]+)\)/.exec(transform)?.[1] ?? NaN);

interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}
const boxOf = (el: Element): Box => ({
  x: Number(el.getAttribute("x")),
  y: Number(el.getAttribute("y")),
  w: Number(el.getAttribute("width")),
  h: Number(el.getAttribute("height")),
});
const within1 = (inner: Box, outer: Box) =>
  inner.x >= outer.x - 0.5 &&
  inner.y >= outer.y - 0.5 &&
  inner.x + inner.w <= outer.x + outer.w + 0.5 &&
  inner.y + inner.h <= outer.y + outer.h + 0.5;
const apart = (a: Box, b: Box) =>
  a.x >= b.x + b.w || a.x + a.w <= b.x || a.y >= b.y + b.h || a.y + a.h <= b.y;
const marks = () => within(screen.getByTestId("graph-minimap")).getAllByTestId("minimap-mark");
const markOf = (id: string) => {
  const mark = marks().find((m) => m.getAttribute("data-node-id") === id);
  if (!mark) throw new Error(`the minimap has no mark for ${id}`);
  return mark;
};
const viewportRectangle = () => boxOf(within(screen.getByTestId("graph-minimap")).getByTestId("minimap-viewport"));
/** The nodes the minimap shows outside the viewport rectangle. */
const idsOutsideTheViewport = () =>
  marks()
    .filter((m) => apart(boxOf(m), viewportRectangle()))
    .map((m) => m.getAttribute("data-node-id") ?? "");

/** What Graph says outside its canvas: the toolbar and the selection. */
function besideTheCanvas(): string {
  const root = viewRoot("Graph");
  if (!root) throw new Error("Graph is not open");
  const parts: string[] = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const text = (n.nodeValue ?? "").trim();
    if (text && !(n.parentElement as HTMLElement).closest(".react-flow")) parts.push(text);
  }
  return parts.join(" | ");
}

/** The labeled fields World shows: label text -> value text, per row. */
function shownFields(): { label: string; value: string }[] {
  const fields = screen.getByTestId("world-fields");
  return within(fields)
    .queryAllByTestId("entity-field")
    .map((row) => ({
      label: within(row).queryByTestId("entity-field-label")?.textContent?.trim() ?? "",
      value: within(row).queryByTestId("entity-field-value")?.textContent?.trim() ?? "",
    }));
}
/** The plain (text or number) fields of the first section of a payload. */
const plainFields = (payload: InspectPayload) =>
  payload.sections[0].fields.filter((f) => typeof f.value === "string" || typeof f.value === "number");

async function expectFieldsOf(payload: InspectPayload) {
  await waitFor(() => expect(shownFields().length).toBeGreaterThanOrEqual(3));
  const fields = screen.getByTestId("world-fields");
  expect(fields).toHaveTextContent(payload.title);
  const shown = shownFields();
  for (const f of plainFields(payload)) {
    const row = shown.find((r) => r.label === f.label);
    expect(row, `the field labelled "${f.label}"`).toBeDefined();
    expect(row!.value).toContain(String(f.value));
  }
  // Every field that is shown has a label and a value.
  for (const row of shown) expect(row.label).not.toBe("");
}

// ===========================================================================
describe("criterion 1", () => {
  it("criterion 1: the page shows the six views World, Graph, Kits, Checks, Assistant and Draft, and World is the view that opens", async () => {
    await openWorldFromDraft();
    expect(tabs().map(tabName)).toEqual([...VIEWS]);
    // The draft was opened from Draft; World is what opened.
    expect(openViewName()).toBe("World");
    expect(viewRoot("World")).not.toBeNull();
    // One view is open at a time.
    for (const other of VIEWS.filter((v) => v !== "World")) expect(viewRoot(other)).toBeNull();
    for (const view of VIEWS) {
      open(view);
      for (const other of VIEWS.filter((v) => v !== view)) expect(viewRoot(other)).toBeNull();
    }
  });

  it("criterion 1: the graph is absent from World, Kits, Checks, Assistant and Draft, and it is on Graph", async () => {
    await openWorldFromDraft();
    for (const view of NOT_GRAPH) {
      open(view);
      expect(canvases(), `canvas on ${view}`).toHaveLength(0);
      expect(graphNodes(), `graph nodes on ${view}`).toHaveLength(0);
      expect(screen.queryByTestId("graph-minimap"), `minimap on ${view}`).toBeNull();
      expect(document.querySelector(".react-flow__edge"), `graph edge on ${view}`).toBeNull();
    }
    const graph = open("Graph");
    expect(graph.querySelectorAll(".react-flow")).toHaveLength(1);
    expect(graphNodes().map((n) => n.getAttribute("data-id")).sort()).toEqual(NODES.map((n) => n.id).sort());
  });

  it("criterion 1: the six views are there with no draft open, and closing a draft returns the page to World", async () => {
    const { user } = await openWorldFromDraft();
    open("Checks");
    await user.click(menuItem("Close"));
    await waitFor(() => expect(screen.queryByTestId("session-status")).toBeNull());
    expect(tabs().map(tabName)).toEqual([...VIEWS]);
    expect(openViewName()).toBe("World");
    expect(canvases()).toHaveLength(0);
  });
});

// ===========================================================================
describe("criterion 2", () => {
  it("criterion 2: World lists the parties and the config sections, and shows the labeled fields of the selected party together with the list", async () => {
    const { service, user } = await openWorldFromDraft();
    const world = viewRoot("World")!;
    const list = within(world).getByTestId("world-list");
    for (const party of PARTIES) expect(list).toHaveTextContent(party.label);
    // The sections chapter 74 names can be opened from World.
    for (const section of ["Scenario", "Simulation", "World", "Pipeline", "Money", "FX", "Calendars", "Regions"]) {
      expect(within(world).getByRole("button", { name: new RegExp(`^${section}`) })).toBeInTheDocument();
    }

    await user.click(within(list).getByText(PRODUCT.label));
    await expectFieldsOf(productPayload);
    expect(service.calls.some((c) => c.path.includes("/inspect") && c.path.includes(encodeURIComponent(PRODUCT.id)))).toBe(true);
    // Together: the list is still there, and the fields are not inside it.
    expect(within(world).getByTestId("world-list")).toHaveTextContent(PARTIES[0].label);
    expect(list.contains(screen.getByTestId("world-fields"))).toBe(false);
    expect(world.contains(screen.getByTestId("world-fields"))).toBe(true);
  });

  it("criterion 2: at 1280 CSS pixels World declares the list and the fields side by side, at 1024 it declares them stacked, and the selected party's fields stay shown", async () => {
    setPageWidth(1280);
    const { user } = await openWorldFromDraft();
    const world = () => viewRoot("World")!;
    await user.click(within(world()).getByText(PRODUCT.label));
    await expectFieldsOf(productPayload);
    expect(world()).toHaveAttribute("data-layout", "side");

    setPageWidth(1024);
    expect(world()).toHaveAttribute("data-layout", "stacked");
    await expectFieldsOf(productPayload);
    expect(within(world()).getByTestId("world-list")).toHaveTextContent(PRODUCT.label);
    // Stacked, the author can return to the list.
    expect(within(world()).getByRole("button", { name: /list/i })).toBeEnabled();

    // The rule is the chapter's: narrower than 1100 stacks, 1100 does not.
    setPageWidth(1099);
    expect(world()).toHaveAttribute("data-layout", "stacked");
    setPageWidth(1100);
    expect(world()).toHaveAttribute("data-layout", "side");

    // Selecting another party while stacked still shows its fields.
    setPageWidth(1024);
    await user.click(within(world()).getByText("Main Pop Segment"));
    await expectFieldsOf(popPayload);
  });

  it("criterion 2: neither size uses a three-column page: World holds the list and the fields and none of the other jobs", async () => {
    const { user } = await openWorldFromDraft();
    await user.click(within(viewRoot("World")!).getByText(PRODUCT.label));
    await expectFieldsOf(productPayload);
    for (const width of [1280, 1024]) {
      setPageWidth(width);
      const page = within(screen.getByTestId("wb-app"));
      expect(page.getAllByTestId("world-list")).toHaveLength(1);
      expect(page.getAllByTestId("world-fields")).toHaveLength(1);
      // What the three-column page put beside the graph is on its own view now.
      expect(canvases(), `graph at ${width}`).toHaveLength(0);
      expect(page.queryByTestId("kit-menu"), `kit catalogue at ${width}`).toBeNull();
      expect(page.queryByTestId("diagnostics-list"), `diagnostics at ${width}`).toBeNull();
      expect(page.queryByTestId("yaml-input"), `draft YAML at ${width}`).toBeNull();
      expect(page.queryByTestId("assistant-panel"), `assistant at ${width}`).toBeNull();
    }
  });
});

// ===========================================================================
describe("criterion 3", () => {
  it("criterion 3: Graph holds the graph and nothing of the other views", async () => {
    await openWorldFromDraft();
    const graph = within(open("Graph"));
    expect(canvases()).toHaveLength(1);
    const page = within(screen.getByTestId("wb-app"));
    expect(page.queryByTestId("world-list")).toBeNull();
    expect(page.queryByTestId("world-fields")).toBeNull();
    expect(page.queryByTestId("kit-menu")).toBeNull();
    expect(page.queryByTestId("diagnostics-list")).toBeNull();
    expect(page.queryByTestId("yaml-input")).toBeNull();
    expect(page.queryByTestId("assistant-panel")).toBeNull();
    // Validate, Normalize and Analyze belong to Draft, not to Graph.
    for (const name of ["Validate", "Normalize", "Analyze"]) {
      expect(graph.queryByRole("button", { name })).toBeNull();
    }
    // The graph tools of the retired second toolbar are on Graph.
    for (const name of ["Topology", "Pipeline", "Fit"]) {
      expect(graph.getByRole("button", { name })).toBeInTheDocument();
    }
    expect(graph.getByPlaceholderText(/find a node/i)).toBeInTheDocument();
  });

  it("criterion 3: Graph opens at zoom 1 with part of the world outside the viewport; Fit is offered and is not the opening camera", async () => {
    await openWorldFromDraft();
    const graph = within(open("Graph"));
    // Readable: the labels are drawn at their own size, not shrunk to fit.
    expect(zoomOf(camera())).toBe(1);
    // Not Fit: the page itself shows nodes outside the viewport when it opens.
    expect(idsOutsideTheViewport().length).toBeGreaterThan(0);
    expect(graph.getByRole("button", { name: "Fit" })).toBeEnabled();
    // The same camera when the author comes back: opening does not fit later either.
    const opening = camera();
    open("World");
    open("Graph");
    expect(camera()).toBe(opening);
  });
});

// ===========================================================================
describe("criterion 4", () => {
  it("criterion 4: the minimap shows a mark for every node, a node outside the viewport included, in its kind color, and a rectangle for the viewport", async () => {
    await openWorldFromDraft();
    open("Graph");
    expect(marks().map((m) => m.getAttribute("data-node-id")).sort()).toEqual(NODES.map((n) => n.id).sort());
    const rectangle = viewportRectangle();
    expect(rectangle.w).toBeGreaterThan(0);
    expect(rectangle.h).toBeGreaterThan(0);
    // A node outside the viewport has a mark, drawn with a size of its own.
    const outside = idsOutsideTheViewport();
    expect(outside.length).toBeGreaterThan(0);
    for (const id of outside) {
      const box = boxOf(markOf(id));
      expect(box.w).toBeGreaterThan(0);
      expect(box.h).toBeGreaterThan(0);
    }
    // One color per kind, and different kinds apart.
    const colourOfKind = new Map<string, Set<string>>();
    for (const node of NODES) {
      const fill = markOf(node.id).getAttribute("fill") ?? "";
      expect(fill).not.toBe("");
      expect(fill).not.toBe("none");
      colourOfKind.set(node.kind, (colourOfKind.get(node.kind) ?? new Set()).add(fill));
    }
    for (const fills of colourOfKind.values()) expect(fills.size).toBe(1);
    const distinct = new Set([...colourOfKind.values()].map((s) => [...s][0]));
    expect(distinct.size).toBe(colourOfKind.size);
  });

  it("criterion 4: a click on the minimap moves the viewport to the place clicked", async () => {
    await openWorldFromDraft();
    open("Graph");
    const target = idsOutsideTheViewport()[0];
    expect(target).toBeDefined();
    const before = camera();
    const at = boxOf(markOf(target));
    // jsdom places the map at the origin, so map coordinates are client coordinates.
    fireEvent.mouseDown(screen.getByTestId("graph-minimap"), {
      button: 0,
      clientX: at.x + at.w / 2,
      clientY: at.y + at.h / 2,
    });
    fireEvent.mouseUp(window);
    await waitFor(() => expect(camera()).not.toBe(before));
    // The zoom is kept, and the node clicked on is now inside the viewport.
    expect(zoomOf(camera())).toBe(zoomOf(before));
    await waitFor(() => expect(idsOutsideTheViewport()).not.toContain(target));
    // Every node still has its mark.
    expect(marks()).toHaveLength(NODES.length);
  });

  it("criterion 4: after Fit every node still has its mark and the viewport rectangle is still drawn", async () => {
    const { user } = await openWorldFromDraft();
    const graph = within(open("Graph"));
    await user.click(graph.getByRole("button", { name: "Fit" }));
    expect(marks().map((m) => m.getAttribute("data-node-id")).sort()).toEqual(NODES.map((n) => n.id).sort());
    for (const mark of marks()) {
      expect(boxOf(mark).w).toBeGreaterThan(0);
      expect(mark.getAttribute("fill")).not.toBe("none");
    }
    expect(viewportRectangle().w).toBeGreaterThan(0);
    // Whether the marks then lie inside the rectangle needs measured nodes:
    // the browser check holds it.
  });
});

// ===========================================================================
describe("criterion 5", () => {
  it("criterion 5: Find a node moves the viewport so the matching node is inside the view", async () => {
    const { user } = await openWorldFromDraft();
    const graph = within(open("Graph"));
    // A node the page shows outside the viewport, found by its name.
    const targetId = idsOutsideTheViewport().find((id) => {
      const label = NODES.find((n) => n.id === id)!.label;
      return NODES.filter((n) => n.label.includes(label)).length === 1;
    });
    expect(targetId).toBeDefined();
    const label = NODES.find((n) => n.id === targetId)!.label;
    const before = camera();

    const find = graph.getByPlaceholderText(/find a node/i);
    await user.type(find, label);
    await user.keyboard("{Enter}");

    await waitFor(() => expect(camera()).not.toBe(before));
    // Inside the view: its mark lies inside the viewport rectangle.
    await waitFor(() => expect(within1(boxOf(markOf(targetId!)), viewportRectangle())).toBe(true));
    // At a zoom that can be read, and not hidden: fading the others with the
    // match left off screen is what the chapter rules out.
    expect(zoomOf(camera())).toBeGreaterThanOrEqual(1);
    expect(graphNode(targetId!).className).not.toMatch(/faded|hidden/);
  });
});

describe("criterion 5, the name only typed", () => {
  it("criterion 5: typing the name, with nothing pressed, brings the match inside the view and does not leave it faded off screen", async () => {
    const { user } = await openWorldFromDraft();
    const graph = within(open("Graph"));
    const targetId = idsOutsideTheViewport().find((id) => {
      const label = NODES.find((n) => n.id === id)!.label;
      return NODES.filter((n) => n.label.includes(label)).length === 1;
    });
    expect(targetId).toBeDefined();
    const label = NODES.find((n) => n.id === targetId)!.label;
    const before = camera();

    await user.type(graph.getByPlaceholderText(/find a node/i), label);

    await waitFor(() => expect(camera()).not.toBe(before));
    await waitFor(() => expect(within1(boxOf(markOf(targetId!)), viewportRectangle())).toBe(true));
    expect(zoomOf(camera())).toBeGreaterThanOrEqual(1);
    expect(graphNode(targetId!).className).not.toMatch(/faded|hidden/);
  });
});

// ===========================================================================
describe("criterion 6", () => {
  it("criterion 6: Alpha Prepaid Card selected on Graph, Open fields shows its labeled fields in World, and Show on graph returns to Graph with it selected", async () => {
    const { service, user } = await openWorldFromDraft();
    open("Graph");
    expect(besideTheCanvas()).not.toContain(PRODUCT.label);

    // Selecting the node shows its id, kind and label on Graph.
    fireEvent.click(graphNode(PRODUCT.id));
    await waitFor(() => expect(besideTheCanvas()).toContain(PRODUCT.label));
    const said = besideTheCanvas().split(" | ");
    expect(said).toContain(PRODUCT.label);
    expect(said).toContain(PRODUCT.id);
    expect(said.map((s) => s.toLowerCase())).toContain(PRODUCT.kind);
    // No pane of fields opens beside the graph.
    expect(screen.queryByTestId("world-fields")).toBeNull();
    expect(screen.queryByTestId("entity-field")).toBeNull();

    // Open fields: that product's labeled fields, in World.
    await user.click(within(viewRoot("Graph")!).getByRole("button", { name: "Open fields" }));
    expect(openViewName()).toBe("World");
    expect(canvases()).toHaveLength(0);
    await expectFieldsOf(productPayload);
    expect(service.calls.some((c) => c.path.includes("/inspect") && c.path.includes(encodeURIComponent(PRODUCT.id)))).toBe(true);

    // Show on graph, from those fields: back on Graph with the product selected.
    await user.click(within(screen.getByTestId("world-fields")).getByRole("button", { name: "Show on graph" }));
    expect(openViewName()).toBe("Graph");
    expect(canvases()).toHaveLength(1);
    const again = besideTheCanvas().split(" | ");
    expect(again).toContain(PRODUCT.label);
    expect(again).toContain(PRODUCT.id);
    // And the viewport is on it: the minimap shows its mark inside the rectangle.
    await waitFor(() => expect(within1(boxOf(markOf(PRODUCT.id)), viewportRectangle())).toBe(true));
  });

  it("criterion 6: the selection and the graph viewport stay while the author switches views", async () => {
    await openWorldFromDraft();
    open("Graph");
    fireEvent.click(graphNode(PRODUCT.id));
    await waitFor(() => expect(besideTheCanvas()).toContain(PRODUCT.label));
    const target = idsOutsideTheViewport()[0];
    const at = boxOf(markOf(target));
    const opening = camera();
    fireEvent.mouseDown(screen.getByTestId("graph-minimap"), { button: 0, clientX: at.x, clientY: at.y });
    fireEvent.mouseUp(window);
    await waitFor(() => expect(camera()).not.toBe(opening));
    const moved = camera();

    for (const view of NOT_GRAPH) open(view);
    open("Graph");
    expect(camera()).toBe(moved);
    expect(besideTheCanvas().split(" | ")).toContain(PRODUCT.label);
    // The same selection is what World shows.
    open("World");
    await expectFieldsOf(productPayload);
  });
});

// ===========================================================================
describe("criterion 7", () => {
  const rows = () => within(viewRoot("Checks")!).getAllByTestId("diagnostic-row");
  const rowOf = (code: string) => {
    const row = rows().find((r) => (r.textContent ?? "").includes(code));
    if (!row) throw new Error(`Checks lists no ${code}`);
    return row;
  };

  it("criterion 7: every diagnostic on Checks has its code and message and offers Open party, and Show on graph when it has a graph target", async () => {
    await openWorldFromDraft();
    open("Checks");
    expect(DIAGNOSTICS.length).toBeGreaterThan(0);
    expect(rows()).toHaveLength(DIAGNOSTICS.length);
    for (const d of DIAGNOSTICS) {
      const row = rows().find((r) => (r.textContent ?? "").includes(d.message));
      expect(row, d.code).toBeDefined();
      expect(row!).toHaveTextContent(d.code);
      expect(within(row!).getByRole("button", { name: "Open party" })).toBeEnabled();
      // Each of these names a node, so each has a graph target.
      expect(d.node_id).toBeTruthy();
      expect(within(row!).getByRole("button", { name: "Show on graph" })).toBeEnabled();
    }
  });

  it("criterion 7: Open party shows the party the diagnostic names in World", async () => {
    const { service, user } = await openWorldFromDraft();
    open("Checks");
    const aboutThePop = DIAGNOSTICS.find((d) => d.node_id === popPayload.node_id)!;
    await user.click(within(rowOf(aboutThePop.code)).getByRole("button", { name: "Open party" }));
    expect(openViewName()).toBe("World");
    await expectFieldsOf(popPayload);
    expect(service.calls.some((c) => c.path.includes("/inspect") && c.path.includes(encodeURIComponent(popPayload.node_id)))).toBe(true);

    // And for the diagnostic that names the product.
    open("Checks");
    const aboutTheProduct = DIAGNOSTICS.find((d) => d.node_id === PRODUCT.id)!;
    await user.click(within(rowOf(aboutTheProduct.code)).getByRole("button", { name: "Open party" }));
    expect(openViewName()).toBe("World");
    await expectFieldsOf(productPayload);
  });

  it("criterion 7: Show on graph of a diagnostic opens Graph with its target selected and inside the view", async () => {
    const { user } = await openWorldFromDraft();
    open("Checks");
    const aboutThePop = DIAGNOSTICS.find((d) => d.node_id === popPayload.node_id)!;
    await user.click(within(rowOf(aboutThePop.code)).getByRole("button", { name: "Show on graph" }));
    expect(openViewName()).toBe("Graph");
    expect(besideTheCanvas().split(" | ")).toContain(popPayload.node_id);
    await waitFor(() => expect(within1(boxOf(markOf(popPayload.node_id)), viewportRectangle())).toBe(true));
  });

  it("criterion 7: a diagnostic with no graph target says so and offers no Show on graph", async () => {
    const { service } = await openBlankWorld();
    const errors = service.state!.validation.errors;
    expect(errors.length).toBeGreaterThan(0);
    expect(errors.every((e) => !e.node_id && !e.edge_id)).toBe(true);
    open("Checks");
    expect(rows()).toHaveLength(errors.length + service.state!.validation.warnings.length);
    for (const e of errors) {
      const row = rowOf(e.code);
      expect(row).toHaveTextContent(e.message);
      expect(within(row).queryByRole("button", { name: "Show on graph" })).toBeNull();
      expect(row).toHaveTextContent(/no graph target/i);
      // Open party is still the action the row shows.
      expect(within(row).getByRole("button", { name: "Open party" })).toBeInTheDocument();
    }
  });
});

// ===========================================================================
describe("criterion 8", () => {
  const KIT = "kit_custodian_bank";

  it("criterion 8: a kit can be chosen on Kits, its form opens in the same view, and it is previewed from there", async () => {
    const { service, user } = await openWorldFromDraft();
    await user.click(menuItem("Edit"));
    const kits = open("Kits");
    // The catalogue lists each kit.
    for (const kit of KITS) expect(kits).toHaveTextContent(kit.name);

    const entry = within(kits)
      .getAllByTestId("kit-item")
      .find((el) => /kit_[a-z_]+/.exec(el.textContent ?? "")?.[0] === KIT)!;
    expect(entry).toBeDefined();
    await user.click(within(entry).getAllByRole("button")[0]);

    // The form of the chosen kit is in Kits: no dialog, the catalogue still there.
    expect(openViewName()).toBe("Kits");
    expect(screen.queryByRole("dialog")).toBeNull();
    const form = viewRoot("Kits")!.querySelector("form")!;
    expect(form).not.toBeNull();
    expect(form).toHaveTextContent(KIT);
    expect(within(viewRoot("Kits")!).getAllByTestId("kit-item")).toHaveLength(KITS.length);

    // Fill what the kit requires, then preview.
    const kit = KITS.find((k) => k.name === KIT)!;
    const schema = kit.arguments as { required?: string[]; properties: Record<string, { type?: string }> };
    for (const name of schema.required ?? []) {
      const input = within(form).getByLabelText(name, { exact: true });
      const numeric = ["number", "integer"].includes(schema.properties[name]?.type ?? "");
      await user.type(input, numeric ? "1000" : `${name}_of_the_test`);
    }
    await user.click(within(form).getByRole("button", { name: "Preview" }));

    await waitFor(() => expect(service.callsTo("POST", "/preview")).toHaveLength(1));
    const sent = service.callsTo("POST", "/preview")[0].body.operations;
    expect(sent).toHaveLength(1);
    expect(sent[0].op).toBe(KIT);
    for (const name of schema.required ?? []) expect(sent[0].args[name]).toBeDefined();

    // The preview of spec 97: it waits for the author's confirm; nothing is applied.
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: /confirm/i })).toBeInTheDocument();
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);
    expect(openViewName()).toBe("Kits");
  });

  it("criterion 8: in Inspect, Kits lists each kit and the party shape it creates, read-only", async () => {
    await openWorldFromDraft();
    const kits = open("Kits");
    const entries = within(kits).getAllByTestId("kit-item");
    expect(entries).toHaveLength(KITS.length);
    for (const kit of KITS) {
      const entry = entries.find((el) => /kit_[a-z_]+/.exec(el.textContent ?? "")?.[0] === kit.name);
      expect(entry, kit.name).toBeDefined();
    }
    // Nothing to fill in while the page is in Inspect.
    expect(kits.querySelector("form")).toBeNull();
  });

  it("criterion 8: the assistant connection fields are on Assistant, and on no other view", async () => {
    await openWorldFromDraft();
    const assistant = within(open("Assistant"));
    await assistant.findByTestId("assistant-form");
    expect(assistant.getByLabelText(/base url/i)).toBeInTheDocument();
    expect(assistant.getByLabelText(/api key/i)).toHaveAttribute("type", "password");
    expect(assistant.getByLabelText(/^model/i)).toBeInTheDocument();
    expect(assistant.getByRole("button", { name: "Connect" })).toBeInTheDocument();
    for (const view of VIEWS.filter((v) => v !== "Assistant")) {
      open(view);
      expect(screen.queryByTestId("assistant-form"), `assistant on ${view}`).toBeNull();
      expect(screen.queryByLabelText(/api key/i), `API key on ${view}`).toBeNull();
    }
  });

  it("criterion 8: the draft YAML and Validate are on Draft, and on no other view", async () => {
    const { service } = await openWorldFromDraft();
    const draft = within(open("Draft"));
    expect((draft.getByRole("textbox") as HTMLTextAreaElement).value).toBe(service.state!.document.yaml_text);
    for (const name of ["Validate", "Normalize", "Analyze"]) {
      expect(draft.getByRole("button", { name })).toBeInTheDocument();
    }
    for (const view of VIEWS.filter((v) => v !== "Draft")) {
      const other = within(open(view));
      expect(other.queryByRole("button", { name: "Validate" }), `Validate on ${view}`).toBeNull();
      expect(screen.queryByTestId("yaml-input"), `draft YAML on ${view}`).toBeNull();
    }
  });
});

// ===========================================================================
describe("criterion 9", () => {
  it("criterion 9: Undo, Save draft, Export and the validity badge are on the bar on every view", async () => {
    await openWorldFromDraft();
    for (const view of VIEWS) {
      const root = open(view);
      const chrome = within(bar());
      for (const name of ["Undo", "Save draft", "Export"]) {
        const control = chrome.getByRole("button", { name });
        expect(control, `${name} on ${view}`).toBeVisible();
        // On the bar, not inside the view that happens to be open.
        expect(root.contains(control)).toBe(false);
      }
      expect(chrome.getByRole("button", { name: "Save draft" })).toBeEnabled();
      expect(chrome.getByRole("button", { name: "Export" })).toBeEnabled();
      const badge = chrome.getByTestId("valid-badge");
      expect(badge, `badge on ${view}`).toBeVisible();
      expect(badge).toHaveTextContent(/^\s*valid/i);
      // The bar also shows the draft name and whether it is saved.
      expect(chrome.getByDisplayValue(VALID.label!)).toBeInTheDocument();
      expect(bar()).toHaveTextContent(/saved/i);
      // No hard-error banner on a valid draft.
      expect(screen.queryByTestId("draft-banner")).toBeNull();
    }
  });

  it("criterion 9: a draft with hard errors keeps its banner, the badge and the three actions on every view", async () => {
    const { service } = await openBlankWorld();
    const errors = service.state!.validation.errors;
    for (const view of VIEWS) {
      const root = open(view);
      const banner = screen.getByTestId("draft-banner");
      expect(banner, `banner on ${view}`).toBeVisible();
      expect(banner).toHaveTextContent(/hard error/i);
      expect(banner).toHaveTextContent(/export/i);
      expect(root.contains(banner)).toBe(false);
      const chrome = within(bar());
      expect(chrome.getByTestId("valid-badge")).toHaveTextContent(/invalid/i);
      for (const name of ["Undo", "Save draft", "Export"]) {
        expect(chrome.getByRole("button", { name }), `${name} on ${view}`).toBeVisible();
      }
      // It can still be saved.
      expect(chrome.getByRole("button", { name: "Save draft" })).toBeEnabled();
    }
    expect(errors.length).toBeGreaterThan(0);
  });

  it("criterion 9: Export of a draft with hard errors is refused from a view other than World, and the refusal is shown there", async () => {
    const { service, user } = await openBlankWorld();
    open("Assistant");
    await user.click(within(bar()).getByRole("button", { name: "Export" }));
    await waitFor(() => expect(service.callsTo("POST", "/export")).toHaveLength(1));
    const refusal = await screen.findByTestId("export-refusal");
    expect(refusal).toHaveTextContent(captured.exportRefused().body.message ?? "no message captured");
    expect(openViewName()).toBe("Assistant");
    // The banner stays.
    expect(screen.getByTestId("draft-banner")).toBeVisible();
  });

  it("criterion 9: Save draft works from a view other than World", async () => {
    const { service, user } = await openBlankWorld();
    open("Kits");
    await user.click(within(bar()).getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(service.callsTo("POST", "/save")).toHaveLength(1));
    expect(openViewName()).toBe("Kits");
  });
});

// ===========================================================================
describe("criterion 10", () => {
  const TEXT = VALID.document.yaml_text;
  const NORMALIZED = "config_version: v0\n# normalized by the mocked service\n";

  /** The viewer routes of chapter 74, answered for the valid world. */
  function viewerRoutes(call: RecordedCall): Captured | undefined {
    if (call.method !== "POST") return undefined;
    if (call.path === "/validate") return ok(VALID.validation);
    if (call.path === "/analyze") return ok(VALID.analysis);
    if (call.path === "/normalize") {
      return ok({
        valid: true,
        errors: [],
        warnings: VALID.validation.warnings,
        normalized_yaml: NORMALIZED,
        normalized_json: {},
        revalidates: true,
      });
    }
    return undefined;
  }

  /** The page with no draft, and the document pasted into Draft. */
  async function viewerWithText() {
    const service = fakeService({ extra: routes(viewerRoutes) });
    const user = userEvent.setup();
    render(<App />);
    const draft = within(open("Draft"));
    const yaml = draft.getByRole("textbox") as HTMLTextAreaElement;
    expect(yaml).not.toHaveAttribute("readonly");
    fireEvent.change(yaml, { target: { value: TEXT } });
    expect(yaml.value).toBe(TEXT);
    return { service, user };
  }

  it("criterion 10: with no draft open, Validate sends the pasted document and the page reports it valid", async () => {
    const { service, user } = await viewerWithText();
    await user.click(within(viewRoot("Draft")!).getByRole("button", { name: "Validate" }));
    await waitFor(() => expect(service.callsTo("POST", "/validate")).toHaveLength(1));
    expect(service.callsTo("POST", "/validate")[0].body).toEqual({ yaml_text: TEXT });
    await waitFor(() => expect(within(bar()).getByTestId("valid-badge")).toHaveTextContent(/^\s*valid/i));
    // The viewer opens no draft.
    expect(service.callsTo("POST", "/session/open")).toHaveLength(0);
    expect(screen.queryByTestId("session-status")).toBeNull();
    // The text is still the author's to edit.
    expect(within(viewRoot("Draft")!).getByRole("textbox")).toHaveValue(TEXT);
  });

  it("criterion 10: with no draft open, Analyze visualizes the document: Graph draws it, World lists its parties, Checks its diagnostics", async () => {
    const { service, user } = await viewerWithText();
    await user.click(within(viewRoot("Draft")!).getByRole("button", { name: "Analyze" }));
    await waitFor(() => expect(service.callsTo("POST", "/analyze")).toHaveLength(1));
    expect(service.callsTo("POST", "/analyze")[0].body).toEqual({ yaml_text: TEXT });
    expect(service.callsTo("POST", "/session/open")).toHaveLength(0);

    await waitFor(() => {
      open("Graph");
      expect(graphNodes()).toHaveLength(NODES.length);
    });
    expect(marks()).toHaveLength(NODES.length);
    const list = within(open("World")).getByTestId("world-list");
    for (const party of PARTIES) expect(list).toHaveTextContent(party.label);
    const checks = within(open("Checks"));
    const shown = checks.getAllByTestId("diagnostic-row");
    expect(shown).toHaveLength(DIAGNOSTICS.length);
    for (const d of DIAGNOSTICS) expect(viewRoot("Checks")!).toHaveTextContent(d.code);
    // The pasted text is still on Draft.
    expect(within(open("Draft")).getByRole("textbox")).toHaveValue(TEXT);
  });

  it("criterion 10: with no draft open, Normalize shows the normalized preview on Draft and it can be downloaded", async () => {
    const { service, user } = await viewerWithText();
    const draft = within(viewRoot("Draft")!);
    await user.click(draft.getByRole("button", { name: "Normalize" }));
    await waitFor(() => expect(service.callsTo("POST", "/normalize")).toHaveLength(1));
    expect(service.callsTo("POST", "/normalize")[0].body).toEqual({ yaml_text: TEXT });
    const preview = await draft.findByTestId("normalized-preview");
    expect(preview).toHaveTextContent("normalized by the mocked service");
    expect(draft.getByRole("button", { name: /download/i })).toBeEnabled();
    // Normalizing does not rewrite what the author pasted.
    expect(draft.getByRole("textbox")).toHaveValue(TEXT);
  });

  it("criterion 10: Export of an unchanged open document downloads the normalized YAML the service answers, and changes nothing", async () => {
    const blobs: Blob[] = [];
    const createObjectURL = vi.fn((blob: Blob) => {
      blobs.push(blob);
      return "blob:criteria104";
    });
    Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    try {
      const { service, user } = await openWorldFromDraft();
      const revision = service.state!.revision;
      await user.click(within(bar()).getByRole("button", { name: "Export" }));
      await waitFor(() => expect(service.callsTo("POST", "/export")).toHaveLength(1));
      await waitFor(() => expect(createObjectURL).toHaveBeenCalledTimes(1));
      const text = await new Promise<string>((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.readAsText(blobs[0]);
      });
      expect(text).toBe(captured.exportOk().body.normalized_yaml);
      // Nothing was previewed, applied or saved to get there.
      expect(service.callsTo("POST", "/preview")).toHaveLength(0);
      expect(service.callsTo("POST", "/apply")).toHaveLength(0);
      expect(service.state!.revision).toBe(revision);
      expect(screen.queryByTestId("export-refusal")).toBeNull();
    } finally {
      delete (URL as unknown as Record<string, unknown>).createObjectURL;
      delete (URL as unknown as Record<string, unknown>).revokeObjectURL;
    }
  });
});
