/**
 * Geometry of the graph camera and the minimap (chapter 104 §Graph and
 * §Minimap, ADR-0012 decision 40). Pure functions, no DOM.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import {
  NODE_HEIGHT,
  NODE_WIDTH,
  OPENING_ZOOM,
  boundsOfNodes,
  centerOnPoint,
  directNeighborhood,
  focusCamera,
  mapPointToGraph,
  minimapTransform,
  nodeRect,
  nodeSize,
  openingCamera,
  openingTarget,
  rectCenter,
  rectInside,
  rectToMap,
  sameViewport,
  unionRect,
  viewportRect,
  type CameraEdge,
  type CameraNode,
} from "../lib/camera";

function node(id: string, x: number, y: number, kind = "product"): CameraNode {
  return { id, position: { x, y }, data: { kind } };
}

const CANVAS = { width: 1280, height: 700 };

/** A world wider than the canvas: a vendor with two products close by, and
 *  parties far to the right and far below. */
const NODES: CameraNode[] = [
  node("profile:a", 0, 0, "pipeline_profile"),
  node("vendor:a", 600, 300, "vendor"),
  node("product:a/1", 400, 500),
  node("product:a/2", 800, 500),
  node("vendor:far", 3600, 300, "vendor"),
  node("pop:far", 3600, 2400, "pop"),
];
const EDGES: CameraEdge[] = [
  { source: "vendor:a", target: "product:a/1" },
  { source: "vendor:a", target: "product:a/2" },
  { source: "pop:far", target: "product:a/1" },
  { source: "vendor:far", target: "pop:far" },
];

describe("node boxes and bounds", () => {
  it("uses the box the layout reserves when a node carries no size", () => {
    expect(nodeSize(node("n", 0, 0))).toEqual({ width: NODE_WIDTH, height: NODE_HEIGHT });
    expect(nodeRect(node("n", 10, 20))).toEqual({ x: 10, y: 20, width: 220, height: 56 });
  });

  it("keeps the node box equal to the one of lib/layout.ts", () => {
    // camera.ts repeats the constants of layout.ts (it imports no layout
    // engine); the minimap marks and the cameras must use the same box the
    // layout spaces nodes by.
    const layout = readFileSync(resolve(__dirname, "../lib/layout.ts"), "utf8");
    const width = /NODE_WIDTH\s*=\s*(\d+)/.exec(layout);
    const height = /NODE_HEIGHT\s*=\s*(\d+)/.exec(layout);
    expect(Number(width?.[1])).toBe(NODE_WIDTH);
    expect(Number(height?.[1])).toBe(NODE_HEIGHT);
  });

  it("prefers a measured size, then an authored one", () => {
    expect(
      nodeSize({ id: "n", position: { x: 0, y: 0 }, width: 300, height: 90, measured: { width: 240, height: 28 } }),
    ).toEqual({ width: 240, height: 28 });
    expect(nodeSize({ id: "n", position: { x: 0, y: 0 }, width: 300, height: 90 })).toEqual({
      width: 300,
      height: 90,
    });
    expect(nodeSize({ id: "n", position: { x: 0, y: 0 }, initialWidth: 100, initialHeight: 40 })).toEqual({
      width: 100,
      height: 40,
    });
  });

  it("bounds every node, and an empty graph has no bounds", () => {
    expect(boundsOfNodes([])).toBeNull();
    expect(boundsOfNodes(NODES)).toEqual({ x: 0, y: 0, width: 3820, height: 2456 });
    expect(boundsOfNodes([node("n", -50, 70)])).toEqual({ x: -50, y: 70, width: 220, height: 56 });
  });

  it("unions and tests containment", () => {
    const a = { x: 0, y: 0, width: 10, height: 10 };
    const b = { x: 20, y: -5, width: 10, height: 10 };
    expect(unionRect(a, b)).toEqual({ x: 0, y: -5, width: 30, height: 15 });
    expect(rectInside(a, unionRect(a, b))).toBe(true);
    expect(rectInside(unionRect(a, b), a)).toBe(false);
    expect(rectInside(a, a)).toBe(true);
  });
});

describe("viewport rectangle", () => {
  it("is the part of the graph inside the canvas", () => {
    expect(viewportRect({ x: 0, y: 0, zoom: 1 }, CANVAS)).toEqual({ x: 0, y: 0, width: 1280, height: 700 });
    // Panned 200 right / 100 down on screen: the graph origin moved, so the
    // view starts at negative graph coordinates.
    expect(viewportRect({ x: 200, y: 100, zoom: 1 }, CANVAS)).toEqual({
      x: -200,
      y: -100,
      width: 1280,
      height: 700,
    });
    // Zoomed out to one half: twice the graph in the same canvas.
    expect(viewportRect({ x: -100, y: 50, zoom: 0.5 }, CANVAS)).toEqual({
      x: 200,
      y: -100,
      width: 2560,
      height: 1400,
    });
  });

  it("centerOnPoint puts the point in the middle of the view", () => {
    const vp = centerOnPoint({ x: 1000, y: 400 }, 2, CANVAS);
    const view = viewportRect(vp, CANVAS);
    expect(view.x + view.width / 2).toBeCloseTo(1000);
    expect(view.y + view.height / 2).toBeCloseTo(400);
    expect(vp.zoom).toBe(2);
  });

  it("compares viewports with a tolerance", () => {
    expect(sameViewport({ x: 1, y: 2, zoom: 1 }, { x: 1.001, y: 2, zoom: 1 })).toBe(true);
    expect(sameViewport({ x: 1, y: 2, zoom: 1 }, { x: 2, y: 2, zoom: 1 })).toBe(false);
    expect(sameViewport({ x: 1, y: 2, zoom: 1 }, { x: 1, y: 2, zoom: 1.01 })).toBe(false);
  });
});

describe("opening camera", () => {
  it("targets the node asked for, else the first vendor, else the first node", () => {
    expect(openingTarget(NODES, "pop:far")?.id).toBe("pop:far");
    expect(openingTarget(NODES, null)?.id).toBe("vendor:a");
    expect(openingTarget(NODES, "gone")?.id).toBe("vendor:a");
    expect(openingTarget([node("pv:1", 0, 0, "pv_intent"), node("pv:2", 9, 9, "pv_fee")], null)?.id).toBe(
      "pv:1",
    );
    expect(openingTarget([], "x")).toBeNull();
  });

  it("takes the direct neighbors in both directions", () => {
    expect(directNeighborhood(NODES, EDGES, "product:a/1").map((n) => n.id)).toEqual([
      "vendor:a",
      "product:a/1",
      "pop:far",
    ]);
  });

  it("opens at zoom 1 on the node and its direct neighbors when they fit", () => {
    const vp = openingCamera(NODES, EDGES, "vendor:a", CANVAS)!;
    expect(vp.zoom).toBe(OPENING_ZOOM);
    const view = viewportRect(vp, CANVAS);
    // The vendor and its two products: x 400..1020, y 300..556.
    for (const id of ["vendor:a", "product:a/1", "product:a/2"]) {
      expect(rectInside(nodeRect(NODES.find((n) => n.id === id)!), view)).toBe(true);
    }
    expect(view.x + view.width / 2).toBeCloseTo(710);
    expect(view.y + view.height / 2).toBeCloseTo(428);
  });

  it("is not a fit: a world larger than the canvas keeps nodes outside the view", () => {
    const vp = openingCamera(NODES, EDGES, null, CANVAS)!;
    const view = viewportRect(vp, CANVAS);
    expect(vp.zoom).toBe(1);
    expect(rectInside(nodeRect(NODES.find((n) => n.id === "pop:far")!), view)).toBe(false);
    expect(rectInside(nodeRect(NODES.find((n) => n.id === "vendor:far")!), view)).toBe(false);
    // The whole world does not fit this canvas at the opening zoom.
    const bounds = boundsOfNodes(NODES)!;
    expect(bounds.width).toBeGreaterThan(CANVAS.width);
    expect(rectInside(bounds, view)).toBe(false);
  });

  it("centers on the node alone when its neighborhood does not fit at zoom 1", () => {
    // product:a/1 is linked to pop:far, 3200 to the right and 1900 below.
    const vp = openingCamera(NODES, EDGES, "product:a/1", CANVAS)!;
    const view = viewportRect(vp, CANVAS);
    expect(vp.zoom).toBe(1);
    expect(view.x + view.width / 2).toBeCloseTo(400 + 110);
    expect(view.y + view.height / 2).toBeCloseTo(500 + 28);
  });

  it("has no camera for an empty graph", () => {
    expect(openingCamera([], [], null, CANVAS)).toBeNull();
  });
});

describe("focus camera", () => {
  it("focus centers the node and raises a small zoom to 1", () => {
    const pop = NODES.find((n) => n.id === "pop:far")!;
    const vp = focusCamera(pop, { x: 0, y: 0, zoom: 0.2 }, CANVAS);
    expect(vp.zoom).toBe(1);
    expect(rectInside(nodeRect(pop), viewportRect(vp, CANVAS))).toBe(true);
    const view = viewportRect(vp, CANVAS);
    expect(view.x + view.width / 2).toBeCloseTo(3600 + 110);
    expect(view.y + view.height / 2).toBeCloseTo(2400 + 28);
  });

  it("focus keeps a zoom above 1", () => {
    const pop = NODES.find((n) => n.id === "pop:far")!;
    const vp = focusCamera(pop, { x: 0, y: 0, zoom: 1.8 }, CANVAS);
    expect(vp.zoom).toBe(1.8);
    expect(rectInside(nodeRect(pop), viewportRect(vp, CANVAS))).toBe(true);
  });

});

describe("minimap transform", () => {
  const MAP = { width: 200, height: 150 };

  it("shows the whole graph when the viewport is a part of it", () => {
    const bounds = boundsOfNodes(NODES)!;
    const view = viewportRect({ x: -400, y: -200, zoom: 1 }, CANVAS);
    const t = minimapTransform(bounds, view, MAP, 6);
    const shown = rectToMap(bounds, t);
    // Every node lies on the map, inside the padding.
    expect(shown.x).toBeGreaterThanOrEqual(6 - 1e-9);
    expect(shown.y).toBeGreaterThanOrEqual(6 - 1e-9);
    expect(shown.x + shown.width).toBeLessThanOrEqual(194 + 1e-9);
    expect(shown.y + shown.height).toBeLessThanOrEqual(144 + 1e-9);
    // The viewport rectangle is a part of the map, not the whole of it.
    const rectangle = rectToMap(view, t);
    expect(rectangle.width).toBeLessThan(shown.width);
    expect(rectInside(rectangle, shown)).toBe(true);
    // A node outside the viewport is on the map and outside the rectangle.
    const far = rectToMap(nodeRect(NODES.find((n) => n.id === "pop:far")!), t);
    expect(rectInside(far, { x: 0, y: 0, width: 200, height: 150 })).toBe(true);
    expect(rectInside(far, rectangle)).toBe(false);
  });

  it("keeps the viewport on the map when it is panned off the graph", () => {
    const bounds = boundsOfNodes(NODES)!;
    const view = viewportRect({ x: 5000, y: 3000, zoom: 1 }, CANVAS);
    const t = minimapTransform(bounds, view, MAP, 6);
    const whole = { x: 0, y: 0, width: 200, height: 150 };
    expect(rectInside(rectToMap(view, t), whole)).toBe(true);
    expect(rectInside(rectToMap(bounds, t), whole)).toBe(true);
  });

  it("when the whole graph is inside the viewport the rectangle is the shown area", () => {
    const bounds = boundsOfNodes(NODES)!;
    // What Fit leaves: the graph centered, zoomed out until all of it shows.
    const view = viewportRect(centerOnPoint(rectCenter(bounds), 0.24, CANVAS), CANVAS);
    expect(rectInside(bounds, view)).toBe(true);
    const t = minimapTransform(bounds, view, MAP, 6);
    const rectangle = rectToMap(view, t);
    // It spans the map in the direction that limits the scale…
    expect(Math.max(rectangle.width / 188, rectangle.height / 138)).toBeCloseTo(1);
    // …and every mark is inside it.
    for (const n of NODES) {
      expect(rectInside(rectToMap(nodeRect(n), t), rectangle)).toBe(true);
    }
  });

  it("maps a point of the map back to the graph", () => {
    const bounds = boundsOfNodes(NODES)!;
    const view = viewportRect({ x: 0, y: 0, zoom: 1 }, CANVAS);
    const t = minimapTransform(bounds, view, MAP, 6);
    const mark = rectToMap(nodeRect(NODES[5]), t);
    const back = mapPointToGraph({ x: mark.x, y: mark.y }, t);
    expect(back.x).toBeCloseTo(3600);
    expect(back.y).toBeCloseTo(2400);
  });

  it("draws the viewport alone for an empty graph", () => {
    const view = viewportRect({ x: 0, y: 0, zoom: 1 }, CANVAS);
    const t = minimapTransform(null, view, MAP, 0);
    const rectangle = rectToMap(view, t);
    expect(rectangle.width).toBeCloseTo(200);
    expect(Number.isFinite(t.scale)).toBe(true);
    // A canvas with no size (jsdom) still gives finite numbers.
    const empty = minimapTransform(null, viewportRect({ x: 0, y: 0, zoom: 1 }, { width: 0, height: 0 }), MAP);
    expect(Number.isFinite(empty.scale) && Number.isFinite(empty.x) && Number.isFinite(empty.y)).toBe(true);
  });
});
