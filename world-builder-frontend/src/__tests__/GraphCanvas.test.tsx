/**
 * The canvas contract of the Graph view (chapter 104 §Graph and §Minimap,
 * criteria 3, 4 and 5; ADR-0012 decision 40): the opening camera, the
 * restored viewport, the viewport reports, focus, Fit and the minimap.
 *
 * jsdom lays nothing out, so the canvas is given a size by stubbing
 * `offsetWidth` / `offsetHeight` (what React Flow reads). What a browser
 * alone can show is checked by hand and listed in the release notes: nodes
 * measured and painted, a pan or a wheel zoom by pointer, the colors of the
 * theme.
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { Edge, Node } from "@xyflow/react";
import { createRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  GraphCanvas,
  type GraphCanvasHandle,
  type GraphCanvasProps,
  type Viewport,
} from "../components/GraphCanvas";
import {
  boundsOfNodes,
  nodeRect,
  openingCamera,
  rectInside,
  viewportRect,
  type Rect,
} from "../lib/camera";

const CANVAS = { width: 1280, height: 700 };

function node(id: string, x: number, y: number, kind: string): Node {
  return {
    id,
    type: "default",
    position: { x, y },
    data: { label: id, kind },
    className: `wb-node wb-node-${kind}`,
  };
}

const NODES: Node[] = [
  node("pipeline_profile:p", 0, 0, "pipeline_profile"),
  node("vendor:a", 600, 300, "vendor"),
  node("product:a/1", 400, 500, "product"),
  node("product:a/2", 800, 500, "product"),
  node("vendor:far", 3600, 300, "vendor"),
  node("pop:far", 3600, 2400, "pop"),
];
const EDGES: Edge[] = [
  { id: "e1", source: "vendor:a", target: "product:a/1" },
  { id: "e2", source: "vendor:a", target: "product:a/2" },
  { id: "e3", source: "vendor:far", target: "pop:far" },
];

let restoreSize: (() => void) | null = null;

/** Gives the canvas a size and every node element the size of a node box:
 *  React Flow reads `offsetWidth` / `offsetHeight`. */
function stubCanvasSize(width: number, height: number) {
  const w = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "offsetWidth");
  const h = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "offsetHeight");
  const isNode = (el: HTMLElement) => el.classList.contains("react-flow__node");
  Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get(this: HTMLElement) {
      return isNode(this) ? 220 : width;
    },
  });
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: HTMLElement) {
      return isNode(this) ? 56 : height;
    },
  });
  restoreSize = () => {
    if (w) Object.defineProperty(HTMLElement.prototype, "offsetWidth", w);
    if (h) Object.defineProperty(HTMLElement.prototype, "offsetHeight", h);
  };
}

/** A ResizeObserver that reports each element once, when it is observed, so
 *  React Flow measures its nodes. With `deferred` the reports wait for
 *  `flush()`, which is the order of a browser: the canvas mounts, then the
 *  nodes are measured. A fit on mount (React Flow's `fitView` prop) runs
 *  when the nodes are measured, so that order is the one that shows it. */
class MeasuringResizeObserver {
  static deferred = false;
  static waiting: Array<() => void> = [];
  static flush() {
    const run = MeasuringResizeObserver.waiting;
    MeasuringResizeObserver.waiting = [];
    run.forEach((report) => report());
  }
  constructor(private readonly callback: ResizeObserverCallback) {}
  observe(target: Element) {
    const report = () =>
      this.callback([{ target } as ResizeObserverEntry], this as unknown as ResizeObserver);
    if (MeasuringResizeObserver.deferred) MeasuringResizeObserver.waiting.push(report);
    else report();
  }
  unobserve() {}
  disconnect() {}
}

/** React Flow reads the zoom of the drawn viewport through this class when
 *  it measures nodes; jsdom has none (the recipe of React Flow's test docs). */
class DOMMatrixReadOnlyStub {
  m22: number;
  constructor(transform?: string) {
    const scale = transform?.match(/scale\(([0-9.]+)\)/)?.[1];
    this.m22 = scale !== undefined ? Number(scale) : 1;
  }
}

beforeEach(() => {
  stubCanvasSize(CANVAS.width, CANVAS.height);
  vi.stubGlobal("ResizeObserver", MeasuringResizeObserver);
  vi.stubGlobal("DOMMatrixReadOnly", DOMMatrixReadOnlyStub);
});
afterEach(() => {
  restoreSize?.();
  restoreSize = null;
  MeasuringResizeObserver.deferred = false;
  MeasuringResizeObserver.waiting = [];
  vi.unstubAllGlobals();
});

interface Mounted {
  handle: React.RefObject<GraphCanvasHandle>;
  reports: Viewport[];
  onSelectNode: ReturnType<typeof vi.fn>;
  update: (next: Partial<GraphCanvasProps>) => void;
  unmount: () => void;
}

function mount(overrides: Partial<GraphCanvasProps> = {}): Mounted {
  const handle = createRef<GraphCanvasHandle>();
  const reports: Viewport[] = [];
  const onSelectNode = vi.fn();
  let props: GraphCanvasProps = {
    nodes: NODES,
    edges: EDGES,
    focusedNodeId: null,
    fadedNodeIds: new Set(),
    onSelectNode,
    onSelectEdge: () => {},
    onViewportChange: (v) => reports.push(v),
    ...overrides,
  };
  const ui = () => (
    <div style={{ width: CANVAS.width, height: CANVAS.height }}>
      <GraphCanvas ref={handle} {...props} />
    </div>
  );
  const view = render(ui());
  return {
    handle,
    reports,
    onSelectNode,
    update: (next) => {
      props = { ...props, ...next };
      view.rerender(ui());
    },
    unmount: view.unmount,
  };
}

function viewport(m: Mounted): Viewport {
  return m.handle.current!.getViewport();
}

function inView(m: Mounted, id: string, nodes: Node[] = NODES): boolean {
  const n = nodes.find((k) => k.id === id)!;
  return rectInside(nodeRect(n), viewportRect(viewport(m), CANVAS));
}

/** The transform React Flow writes on the element that holds the graph. */
function drawnTransform(): string {
  const el = document.querySelector<HTMLElement>(".react-flow__viewport");
  return (el?.style.transform ?? "").replace(/\s+/g, "");
}

function attrRect(el: Element): Rect {
  return {
    x: Number(el.getAttribute("x")),
    y: Number(el.getAttribute("y")),
    width: Number(el.getAttribute("width")),
    height: Number(el.getAttribute("height")),
  };
}

async function opened(m: Mounted): Promise<void> {
  await waitFor(() => expect(m.reports.length).toBeGreaterThan(0));
}

/** The author's Fit: React Flow's fit of the measured nodes, which lands a
 *  moment after the call. */
async function fit(m: Mounted): Promise<Viewport> {
  act(() => m.handle.current!.fitView());
  await waitFor(() =>
    expect(rectInside(boundsOfNodes(NODES)!, viewportRect(viewport(m), CANVAS))).toBe(true),
  );
  await act(async () => {
    await new Promise((r) => setTimeout(r, 10));
  });
  return viewport(m);
}

describe("GraphCanvas opening camera", () => {
  it("opens at zoom 1 on the neighborhood of the first vendor, and does not fit the graph", async () => {
    // As in a browser: the canvas mounts and opens, then React Flow measures
    // the nodes. A fit on mount would run at that moment.
    MeasuringResizeObserver.deferred = true;
    const m = mount();
    await opened(m);
    const far = () => document.querySelector<HTMLElement>('.react-flow__node[data-id="pop:far"]');
    expect(far()?.style.visibility).toBe("hidden");
    act(() => MeasuringResizeObserver.flush());
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(far()?.style.visibility).toBe("visible");
    const vp = viewport(m);
    expect(vp.zoom).toBe(1);
    expect(vp).toEqual(openingCamera(NODES, EDGES, null, CANVAS));
    // The vendor and its products are in the view; the far parties are not:
    // a fit of this world would have shown them, at about a quarter size.
    for (const id of ["vendor:a", "product:a/1", "product:a/2"]) expect(inView(m, id)).toBe(true);
    expect(inView(m, "pop:far")).toBe(false);
    expect(inView(m, "vendor:far")).toBe(false);
    expect(rectInside(boundsOfNodes(NODES)!, viewportRect(vp, CANVAS))).toBe(false);
    // React Flow draws with that viewport.
    expect(drawnTransform()).toContain("scale(1)");
    expect(drawnTransform()).toContain(`translate(${vp.x}px,${vp.y}px)`);
    // The opening camera is reported, so the page can save it.
    expect(m.reports).toEqual([vp]);
  });

  it("opens on the node named by openOnNodeId", async () => {
    const m = mount({ openOnNodeId: "pop:far" });
    await opened(m);
    expect(viewport(m).zoom).toBe(1);
    expect(inView(m, "pop:far")).toBe(true);
    expect(inView(m, "vendor:a")).toBe(false);
  });

  it("restores initialViewport instead, and does not report it back", async () => {
    const saved = { x: -3000, y: -2000, zoom: 0.7 };
    const m = mount({ initialViewport: saved, openOnNodeId: "vendor:a", focusedNodeId: "vendor:a" });
    await waitFor(() => expect(drawnTransform()).toContain("scale(0.7)"));
    expect(viewport(m)).toEqual(saved);
    expect(drawnTransform()).toContain("translate(-3000px,-2000px)");
    // Neither the opening camera nor the focused node the canvas mounts with
    // moves a restored viewport.
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(viewport(m)).toEqual(saved);
    expect(m.reports).toEqual([]);
    // A later value of the prop is not a request to move.
    m.update({ initialViewport: { x: 0, y: 0, zoom: 2 } });
    expect(viewport(m)).toEqual(saved);
  });

  it("follows a new layout of the same graph until the author touches the canvas", async () => {
    const m = mount();
    await opened(m);
    const first = viewport(m);
    // The async layout pass moves every node 500 to the right.
    const moved = NODES.map((n) => ({ ...n, position: { x: n.position.x + 500, y: n.position.y } }));
    m.update({ nodes: moved });
    expect(viewport(m)).toEqual({ ...first, x: first.x - 500 });
    expect(inView(m, "vendor:a", moved)).toBe(true);

    // After Fit the author decides where the view is: a new layout leaves it.
    const fitted = await fit(m);
    m.update({ nodes: NODES });
    expect(viewport(m)).toEqual(fitted);
  });

  it("does not move the view when the author selects a node", async () => {
    const m = mount();
    await opened(m);
    const first = viewport(m);
    fireEvent.click(document.querySelector('.react-flow__node[data-id="product:a/2"]')!);
    expect(m.onSelectNode).toHaveBeenCalledWith("product:a/2");
    // The page now names the selection as the node to open on, and lays the
    // graph out again: the author is already looking at the graph.
    m.update({
      openOnNodeId: "pop:far",
      nodes: NODES.map((n) => ({ ...n, position: { x: n.position.x + 40, y: n.position.y } })),
    });
    expect(viewport(m)).toEqual(first);
  });

  it("opens again when another graph replaces the one shown", async () => {
    const m = mount();
    await opened(m);
    await fit(m);
    const pipeline = [node("pv_intent:x", 9000, 9000, "pv_intent"), node("pv_fee:y", 9300, 9200, "pv_fee")];
    m.update({ nodes: pipeline, edges: [] });
    expect(viewport(m).zoom).toBe(1);
    expect(inView(m, "pv_intent:x", pipeline)).toBe(true);
  });
});

describe("GraphCanvas focus and Fit", () => {
  it("focusNode brings a node that is outside the view inside it, at zoom 1 or more", async () => {
    const m = mount();
    await opened(m);
    expect(inView(m, "pop:far")).toBe(false);
    act(() => m.handle.current!.focusNode("pop:far"));
    expect(inView(m, "pop:far")).toBe(true);
    expect(viewport(m).zoom).toBeGreaterThanOrEqual(1);
    expect(m.reports[m.reports.length - 1]).toEqual(viewport(m));
  });

  it("focusNode raises a fitted zoom to 1 so the label can be read", async () => {
    const m = mount();
    await opened(m);
    await fit(m);
    expect(viewport(m).zoom).toBeLessThan(0.4);
    act(() => m.handle.current!.focusNode("vendor:far"));
    expect(viewport(m).zoom).toBe(1);
    expect(inView(m, "vendor:far")).toBe(true);
  });

  it("revealAny goes to the first of the nodes when none of them is wholly in view", async () => {
    const m = mount();
    await opened(m);
    expect(inView(m, "pop:far")).toBe(false);
    expect(inView(m, "vendor:far")).toBe(false);
    act(() => m.handle.current!.revealAny(["pop:far", "vendor:far"]));
    expect(inView(m, "pop:far")).toBe(true);
    expect(viewport(m).zoom).toBeGreaterThanOrEqual(1);
    expect(m.reports[m.reports.length - 1]).toEqual(viewport(m));
  });

  it("revealAny leaves the view where it is when one of the nodes is wholly in view", async () => {
    const m = mount();
    await opened(m);
    const before = viewport(m);
    expect(inView(m, "vendor:a")).toBe(true);
    act(() => m.handle.current!.revealAny(["pop:far", "vendor:a"]));
    expect(viewport(m)).toEqual(before);
    // Ids the graph does not draw ask for nothing.
    act(() => m.handle.current!.revealAny(["vendor:unknown"]));
    act(() => m.handle.current!.revealAny([]));
    expect(viewport(m)).toEqual(before);
  });

  it("fitView brings the whole graph into the view and reports the viewport", async () => {
    const m = mount();
    await opened(m);
    const vp = await fit(m);
    expect(rectInside(boundsOfNodes(NODES)!, viewportRect(vp, CANVAS))).toBe(true);
    expect(vp.zoom).toBeLessThan(1);
    expect(m.reports[m.reports.length - 1]).toEqual(vp);
    expect(drawnTransform()).toContain(`scale(${vp.zoom})`);
    // One report for the fit, not one per step of it.
    expect(m.reports.filter((r) => r.zoom === vp.zoom)).toHaveLength(1);
  });

  it("a changed focusedNodeId moves the view to that node", async () => {
    const m = mount();
    await opened(m);
    m.update({ focusedNodeId: "pop:far" });
    expect(inView(m, "pop:far")).toBe(true);
    expect(viewport(m).zoom).toBeGreaterThanOrEqual(1);
    expect(m.reports[m.reports.length - 1]).toEqual(viewport(m));
  });

  it("keeps a focusNode call made before the node is drawn", async () => {
    const m = mount();
    await opened(m);
    act(() => m.handle.current!.focusNode("pv_fee:late"));
    const before = viewport(m);
    const late = [...NODES, node("pv_fee:late", 7000, 5000, "pv_fee")];
    m.update({ nodes: late });
    expect(viewport(m)).not.toEqual(before);
    expect(inView(m, "pv_fee:late", late)).toBe(true);
  });

  it("drops a waiting focus when nothing is focused any more, or when the author acts", async () => {
    const late = [...NODES, node("pv_fee:late", 7000, 5000, "pv_fee")];
    const m = mount();
    await opened(m);
    const first = viewport(m);
    // The page focuses a node the graph does not show, then clears the focus.
    m.update({ focusedNodeId: "pv_fee:late" });
    m.update({ focusedNodeId: null });
    m.update({ nodes: late });
    expect(viewport(m)).toEqual(first);
    // A focus asked through the handle waits, until the author selects a node.
    m.update({ nodes: NODES });
    act(() => m.handle.current!.focusNode("pv_fee:late"));
    fireEvent.click(document.querySelector('.react-flow__node[data-id="vendor:a"]')!);
    m.update({ nodes: late });
    expect(viewport(m)).toEqual(first);
  });

  it("keeps a focusNode call made as the canvas mounts, over the restored viewport", async () => {
    const m = mount({ initialViewport: { x: 10, y: 10, zoom: 0.5 } });
    // Right after the first render, before React Flow can move.
    act(() => m.handle.current!.focusNode("pop:far"));
    await waitFor(() => expect(inView(m, "pop:far")).toBe(true));
    expect(viewport(m).zoom).toBe(1);
  });
});

describe("GraphCanvas in a page test that gives the canvas no size", () => {
  // jsdom lays nothing out; React Flow then takes the canvas for 500 by 500.
  // A page test that does not stub a size sees the canvas behave for that
  // size: it opens, focuses and draws its minimap all the same.
  it("opens and focuses for a canvas of 500 by 500", async () => {
    restoreSize?.();
    stubCanvasSize(0, 0);
    const fallback = { width: 500, height: 500 };
    const m = mount();
    await opened(m);
    expect(viewport(m)).toEqual(openingCamera(NODES, EDGES, null, fallback));
    expect(viewport(m).zoom).toBe(1);
    act(() => m.handle.current!.focusNode("pop:far"));
    expect(rectInside(nodeRect(NODES[5]), viewportRect(viewport(m), fallback))).toBe(true);
    expect(m.reports[m.reports.length - 1]).toEqual(viewport(m));
    expect(screen.getAllByTestId("minimap-mark")).toHaveLength(NODES.length);
  });
});

describe("GraphCanvas minimap", () => {
  it("draws a mark for every node, the ones outside the viewport included", async () => {
    const m = mount();
    await opened(m);
    expect(document.querySelector(".react-flow__minimap")).toBeNull();
    const map = screen.getByTestId("graph-minimap");
    const marks = screen.getAllByTestId("minimap-mark");
    expect(marks.map((k) => k.getAttribute("data-node-id")).sort()).toEqual(NODES.map((n) => n.id).sort());
    expect(map.contains(marks[0])).toBe(true);
    const rectangle = attrRect(screen.getByTestId("minimap-viewport"));
    const far = marks.find((k) => k.getAttribute("data-node-id") === "pop:far")!;
    expect(far.getAttribute("data-kind")).toBe("pop");
    expect(far.getAttribute("fill")).toBe("var(--wb-warn)");
    expect(attrRect(far).width).toBeGreaterThan(0);
    expect(rectInside(attrRect(far), rectangle)).toBe(false);
    const near = marks.find((k) => k.getAttribute("data-node-id") === "vendor:a")!;
    expect(rectInside(attrRect(near), rectangle)).toBe(true);
  });

  it("the rectangle follows the viewport", async () => {
    const m = mount();
    await opened(m);
    const before = attrRect(screen.getByTestId("minimap-viewport"));
    act(() => m.handle.current!.focusNode("pop:far"));
    const after = attrRect(screen.getByTestId("minimap-viewport"));
    expect(after).not.toEqual(before);
    const far = screen.getAllByTestId("minimap-mark").find((k) => k.getAttribute("data-node-id") === "pop:far")!;
    expect(rectInside(attrRect(far), after)).toBe(true);
  });

  it("after Fit every mark is inside the rectangle", async () => {
    const m = mount();
    await opened(m);
    await fit(m);
    const rectangle = attrRect(screen.getByTestId("minimap-viewport"));
    const marks = screen.getAllByTestId("minimap-mark");
    expect(marks).toHaveLength(NODES.length);
    for (const k of marks) expect(rectInside(attrRect(k), rectangle)).toBe(true);
  });

  it("a press on the minimap moves the viewport there and reports it on release", async () => {
    const m = mount();
    await opened(m);
    const zoom = viewport(m).zoom;
    const far = screen.getAllByTestId("minimap-mark").find((k) => k.getAttribute("data-node-id") === "pop:far")!;
    const at = attrRect(far);
    const count = m.reports.length;
    fireEvent.mouseDown(screen.getByTestId("graph-minimap"), {
      clientX: at.x + at.width / 2,
      clientY: at.y + at.height / 2,
      button: 0,
    });
    expect(inView(m, "pop:far")).toBe(true);
    expect(viewport(m).zoom).toBe(zoom);
    // Not reported while the button is down…
    expect(m.reports.length).toBe(count);
    fireEvent.mouseUp(window);
    // …and once when it is released.
    expect(m.reports.length).toBe(count + 1);
    expect(m.reports[count]).toEqual(viewport(m));
  });
});
