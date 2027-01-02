/**
 * The minimap of the graph canvas (chapter 104 §Minimap, ADR-0012 decision
 * 40, spec 74): a mark for every node shown, nodes outside the viewport
 * included; a rectangle for the viewport; a press or a drag moves the view.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  DEFAULT_KIND_COLOUR,
  KIND_COLOURS,
  MINIMAP_HEIGHT,
  MINIMAP_WIDTH,
  Minimap,
  kindColour,
} from "../components/Minimap";
import {
  boundsOfNodes,
  centerOnPoint,
  nodeRect,
  rectCenter,
  rectInside,
  viewportRect,
  type CameraNode,
  type Rect,
  type Viewport,
} from "../lib/camera";

function node(id: string, x: number, y: number, kind: string): CameraNode {
  return { id, position: { x, y }, data: { kind } };
}

const CANVAS = { width: 1280, height: 700 };

const NODES: CameraNode[] = [
  node("vendor:a", 600, 300, "vendor"),
  node("product:a/1", 400, 500, "product"),
  node("product:a/2", 800, 500, "product"),
  node("pipeline_profile:p", 0, 0, "pipeline_profile"),
  node("vendor:far", 3600, 300, "vendor"),
  node("pop:far", 3600, 2400, "pop"),
  node("scenario:s", 2000, 2000, "scenario"),
];

/** The viewport at zoom 1 over the vendor and its products. */
const NEAR: Viewport = { x: -70, y: -78, zoom: 1 };

function attrRect(el: Element): Rect {
  return {
    x: Number(el.getAttribute("x")),
    y: Number(el.getAttribute("y")),
    width: Number(el.getAttribute("width")),
    height: Number(el.getAttribute("height")),
  };
}

function marks(): HTMLElement[] {
  return screen.getAllByTestId("minimap-mark");
}

function markOf(id: string): HTMLElement {
  const found = marks().find((m) => m.getAttribute("data-node-id") === id);
  if (!found) throw new Error(`no mark for ${id}`);
  return found;
}

function renderMap(viewport: Viewport, nodes: CameraNode[] = NODES) {
  const onMove = vi.fn<(viewport: Viewport, phase: "move" | "end") => void>();
  const view = render(
    <Minimap nodes={nodes} viewport={viewport} canvas={CANVAS} onMoveViewport={onMove} />,
  );
  return { onMove, ...view };
}

describe("Minimap marks", () => {
  it("draws one mark for every node, with its id and kind", () => {
    renderMap(NEAR);
    expect(screen.getByTestId("graph-minimap")).toBeInTheDocument();
    expect(marks()).toHaveLength(NODES.length);
    expect(marks().map((m) => m.getAttribute("data-node-id")).sort()).toEqual(
      NODES.map((n) => n.id).sort(),
    );
    expect(markOf("pop:far").getAttribute("data-kind")).toBe("pop");
    expect(markOf("vendor:a").getAttribute("data-kind")).toBe("vendor");
  });

  it("draws the mark of a node outside the viewport, on the map and outside the rectangle", () => {
    renderMap(NEAR);
    const view = viewportRect(NEAR, CANVAS);
    const whole = { x: 0, y: 0, width: MINIMAP_WIDTH, height: MINIMAP_HEIGHT };
    const rectangle = attrRect(screen.getByTestId("minimap-viewport"));
    const outside = NODES.filter((n) => !rectInside(nodeRect(n), view));
    expect(outside.map((n) => n.id)).toEqual(
      expect.arrayContaining(["vendor:far", "pop:far", "pipeline_profile:p"]),
    );
    for (const n of outside) {
      const mark = attrRect(markOf(n.id));
      expect(mark.width).toBeGreaterThan(0);
      expect(mark.height).toBeGreaterThan(0);
      expect(rectInside(mark, whole)).toBe(true);
      expect(rectInside(mark, rectangle)).toBe(false);
    }
    // The nodes in the view have their marks inside the rectangle.
    for (const id of ["vendor:a", "product:a/1", "product:a/2"]) {
      expect(rectInside(attrRect(markOf(id)), rectangle)).toBe(true);
    }
    // The rectangle is a part of the map: the rest is the graph not in view.
    expect(rectangle.width).toBeLessThan(MINIMAP_WIDTH / 2);
  });

  it("keeps every mark when the viewport is panned off the graph", () => {
    renderMap({ x: 6000, y: 4000, zoom: 1 });
    const whole = { x: 0, y: 0, width: MINIMAP_WIDTH, height: MINIMAP_HEIGHT };
    const rectangle = attrRect(screen.getByTestId("minimap-viewport"));
    expect(marks()).toHaveLength(NODES.length);
    for (const m of marks()) {
      expect(rectInside(attrRect(m), whole)).toBe(true);
      expect(rectInside(attrRect(m), rectangle)).toBe(false);
    }
    expect(rectInside(rectangle, whole)).toBe(true);
  });

  it("after Fit the rectangle spans the map and every mark stays inside it", () => {
    // What Fit leaves: the graph centered, zoomed out until all of it shows.
    const bounds = boundsOfNodes(NODES)!;
    const fitted = centerOnPoint(rectCenter(bounds), 0.24, CANVAS);
    expect(rectInside(bounds, viewportRect(fitted, CANVAS))).toBe(true);
    renderMap(fitted);
    const rectangle = attrRect(screen.getByTestId("minimap-viewport"));
    expect(marks()).toHaveLength(NODES.length);
    for (const m of marks()) {
      const mark = attrRect(m);
      expect(mark.width).toBeGreaterThan(0);
      expect(rectInside(mark, rectangle)).toBe(true);
    }
    expect(rectangle.width).toBeGreaterThan(MINIMAP_WIDTH * 0.9);
  });

  it("never draws a mark too small to see", () => {
    const wide = [node("a", 0, 0, "vendor"), node("b", 400000, 0, "vendor")];
    renderMap({ x: 0, y: 0, zoom: 1 }, wide);
    for (const m of marks()) {
      expect(attrRect(m).width).toBeGreaterThanOrEqual(2);
      expect(attrRect(m).height).toBeGreaterThanOrEqual(2);
    }
  });

  it("draws the rectangle alone for a graph with no node", () => {
    renderMap({ x: 0, y: 0, zoom: 1 }, []);
    expect(screen.queryAllByTestId("minimap-mark")).toHaveLength(0);
    expect(screen.getByTestId("minimap-viewport")).toBeInTheDocument();
  });

  it("marks the focused node and the faded nodes", () => {
    render(
      <Minimap
        nodes={NODES}
        viewport={NEAR}
        canvas={CANVAS}
        focusedNodeId="pop:far"
        fadedNodeIds={new Set(["vendor:far"])}
        onMoveViewport={() => {}}
      />,
    );
    expect(markOf("pop:far").getAttribute("data-focused")).toBe("true");
    expect(markOf("vendor:a").getAttribute("data-focused")).toBeNull();
    expect(markOf("vendor:far").getAttribute("data-faded")).toBe("true");
  });
});

describe("Minimap kind colors", () => {
  it("fills each mark with the color of its kind", () => {
    renderMap(NEAR);
    expect(markOf("vendor:a").getAttribute("fill")).toBe("var(--wb-accent)");
    expect(markOf("product:a/1").getAttribute("fill")).toBe("var(--wb-ok)");
    expect(markOf("pop:far").getAttribute("fill")).toBe("var(--wb-warn)");
    expect(markOf("pipeline_profile:p").getAttribute("fill")).toBe("#d2a8ff");
    // A kind the canvas gives no color still gets a visible mark.
    expect(markOf("scenario:s").getAttribute("fill")).toBe(DEFAULT_KIND_COLOUR);
    expect(kindColour(undefined)).toBe(DEFAULT_KIND_COLOUR);
  });

  it("uses the colors the canvas gives the node kinds in styles.css", () => {
    // The canvas colors a node by the border of `.wb-node-<kind>`. The map
    // must use the same color for the same kind, and know every kind the
    // canvas colors.
    const css = readFileSync(resolve(__dirname, "../styles.css"), "utf8");
    const rule = /\.react-flow__node\.wb-node-([a-z_]+)\s*\{([^}]*)\}/g;
    const canvas: Record<string, string> = {};
    for (let m = rule.exec(css); m; m = rule.exec(css)) {
      const border = /border-color:\s*([^;]+);/.exec(m[2]);
      if (border) canvas[m[1]] = border[1].trim();
    }
    expect(Object.keys(canvas).length).toBeGreaterThanOrEqual(6);
    for (const kind of ["vendor", "product", "pop", "pipeline_profile"]) {
      expect(canvas[kind]).toBeDefined();
    }
    expect(KIND_COLOURS).toEqual(canvas);
  });
});

describe("Minimap moves the viewport", () => {
  it("a press centers the viewport on that place of the graph, zoom kept", () => {
    const { onMove } = renderMap(NEAR);
    const far = attrRect(markOf("pop:far"));
    const point = { clientX: far.x + far.width / 2, clientY: far.y + far.height / 2 };
    fireEvent.mouseDown(screen.getByTestId("graph-minimap"), { ...point, button: 0 });
    expect(onMove).toHaveBeenCalledTimes(1);
    const [asked, phase] = onMove.mock.calls[0];
    expect(phase).toBe("move");
    expect(asked.zoom).toBe(NEAR.zoom);
    const view = viewportRect(asked, CANVAS);
    const pop = nodeRect(NODES.find((n) => n.id === "pop:far")!);
    expect(rectInside(pop, view)).toBe(true);
    expect(view.x + view.width / 2).toBeCloseTo(pop.x + pop.width / 2, 3);
    expect(view.y + view.height / 2).toBeCloseTo(pop.y + pop.height / 2, 3);

    fireEvent.mouseUp(window);
    expect(onMove).toHaveBeenCalledTimes(2);
    expect(onMove.mock.calls[1][1]).toBe("end");
    expect(onMove.mock.calls[1][0]).toEqual(asked);
  });

  it("a drag keeps moving the viewport, on the map scale it started with", () => {
    const { onMove, rerender } = renderMap(NEAR);
    const start = attrRect(markOf("vendor:a"));
    const end = attrRect(markOf("vendor:far"));
    fireEvent.mouseDown(screen.getByTestId("graph-minimap"), {
      clientX: start.x,
      clientY: start.y,
      button: 0,
    });
    // The canvas follows: the map is drawn again with the viewport asked for.
    const first = onMove.mock.calls[0][0];
    rerender(<Minimap nodes={NODES} viewport={first} canvas={CANVAS} onMoveViewport={onMove} />);
    // The marks did not move under the pointer while the button is down.
    expect(attrRect(markOf("vendor:far"))).toEqual(end);

    fireEvent.mouseMove(window, { clientX: end.x, clientY: end.y });
    expect(onMove).toHaveBeenCalledTimes(2);
    const [asked, phase] = onMove.mock.calls[1];
    expect(phase).toBe("move");
    const view = viewportRect(asked, CANVAS);
    expect(view.x + view.width / 2).toBeCloseTo(3600, 3);
    expect(view.y + view.height / 2).toBeCloseTo(300, 3);

    fireEvent.mouseUp(window);
    expect(onMove.mock.calls[2][1]).toBe("end");
    // After the release a move of the mouse is not a drag.
    fireEvent.mouseMove(window, { clientX: 10, clientY: 10 });
    expect(onMove).toHaveBeenCalledTimes(3);
  });

  it("ignores the other mouse buttons", () => {
    const { onMove } = renderMap(NEAR);
    fireEvent.mouseDown(screen.getByTestId("graph-minimap"), { clientX: 50, clientY: 50, button: 2 });
    expect(onMove).not.toHaveBeenCalled();
  });

  it("a touch drag moves the viewport", () => {
    const { onMove } = renderMap(NEAR);
    const far = attrRect(markOf("pop:far"));
    const map = screen.getByTestId("graph-minimap");
    fireEvent.touchStart(map, { touches: [{ clientX: 20, clientY: 20 }] });
    fireEvent.touchMove(map, { touches: [{ clientX: far.x, clientY: far.y }] });
    fireEvent.touchEnd(map);
    expect(onMove.mock.calls.map((c) => c[1])).toEqual(["move", "move", "end"]);
    const view = viewportRect(onMove.mock.calls[2][0], CANVAS);
    expect(view.x + view.width / 2).toBeCloseTo(3600, 3);
    expect(view.y + view.height / 2).toBeCloseTo(2400, 3);
  });
});
