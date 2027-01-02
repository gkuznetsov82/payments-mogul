/**
 * Camera and minimap geometry of the graph canvas (chapter 104 §Graph and
 * §Minimap, ADR-0012 decision 40). Pure functions: nothing here reads the
 * DOM or React Flow, so every rule can be tested without a browser.
 *
 * Two coordinate systems are used:
 * - graph coordinates: where the layout places nodes (`node.position`);
 * - screen coordinates: CSS pixels of the canvas, origin at its top left.
 * A viewport `{x, y, zoom}` maps graph to screen: `screen = graph * zoom + (x, y)`.
 */

/** The same shape as React Flow's `Viewport`. */
export interface Viewport {
  x: number;
  y: number;
  zoom: number;
}

export interface Point {
  x: number;
  y: number;
}

export interface Size {
  width: number;
  height: number;
}

export interface Rect extends Point, Size {}

/** What the geometry reads of a node: its id, its position and, when the
 *  caller knows them, its dimensions. A React Flow `Node` satisfies it. */
export interface CameraNode {
  id: string;
  position: Point;
  width?: number | null;
  height?: number | null;
  initialWidth?: number | null;
  initialHeight?: number | null;
  measured?: { width?: number | null; height?: number | null } | null;
  data?: unknown;
}

/** What the geometry reads of an edge. A React Flow `Edge` satisfies it. */
export interface CameraEdge {
  source: string;
  target: string;
}

/** The box the layout reserves for a node. The same values as `NODE_WIDTH`
 *  and `NODE_HEIGHT` of `lib/layout.ts`; they are repeated here so that this
 *  module imports no layout engine (`camera.test.ts` holds the two equal). */
export const NODE_WIDTH = 220;
export const NODE_HEIGHT = 56;

/** The zoom the graph opens at: node labels are drawn at their CSS size. */
export const OPENING_ZOOM = 1;

/** Free screen space kept around the opening neighborhood, in CSS pixels. */
export const OPENING_MARGIN = 24;

/** The size of a node in graph coordinates: what was measured or authored
 *  when the node carries it, else the box the layout reserves. */
export function nodeSize(node: CameraNode): Size {
  return {
    width: node.measured?.width ?? node.width ?? node.initialWidth ?? NODE_WIDTH,
    height: node.measured?.height ?? node.height ?? node.initialHeight ?? NODE_HEIGHT,
  };
}

export function nodeRect(node: CameraNode): Rect {
  const size = nodeSize(node);
  return { x: node.position.x, y: node.position.y, width: size.width, height: size.height };
}

export function rectCenter(rect: Rect): Point {
  return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
}

/** The smallest rectangle that holds both. */
export function unionRect(a: Rect, b: Rect): Rect {
  const x = Math.min(a.x, b.x);
  const y = Math.min(a.y, b.y);
  const right = Math.max(a.x + a.width, b.x + b.width);
  const bottom = Math.max(a.y + a.height, b.y + b.height);
  return { x, y, width: right - x, height: bottom - y };
}

/** True when `inner` lies wholly inside `outer` (edges may touch). */
export function rectInside(inner: Rect, outer: Rect, epsilon = 1e-6): boolean {
  return (
    inner.x >= outer.x - epsilon &&
    inner.y >= outer.y - epsilon &&
    inner.x + inner.width <= outer.x + outer.width + epsilon &&
    inner.y + inner.height <= outer.y + outer.height + epsilon
  );
}

/** The rectangle that holds every node, in graph coordinates; `null` for an
 *  empty graph. */
export function boundsOfNodes(nodes: readonly CameraNode[]): Rect | null {
  let bounds: Rect | null = null;
  for (const node of nodes) {
    const rect = nodeRect(node);
    bounds = bounds ? unionRect(bounds, rect) : rect;
  }
  return bounds;
}

/** The part of the graph inside the viewport, in graph coordinates. */
export function viewportRect(viewport: Viewport, canvas: Size): Rect {
  const zoom = viewport.zoom || 1;
  return {
    x: (0 - viewport.x) / zoom,
    y: (0 - viewport.y) / zoom,
    width: canvas.width / zoom,
    height: canvas.height / zoom,
  };
}

/** The viewport that puts the graph point at the center of the canvas. */
export function centerOnPoint(point: Point, zoom: number, canvas: Size): Viewport {
  return {
    x: canvas.width / 2 - point.x * zoom,
    y: canvas.height / 2 - point.y * zoom,
    zoom,
  };
}

export function sameViewport(a: Viewport, b: Viewport, epsilon = 0.01): boolean {
  return (
    Math.abs(a.x - b.x) <= epsilon &&
    Math.abs(a.y - b.y) <= epsilon &&
    Math.abs(a.zoom - b.zoom) <= epsilon / 100
  );
}

function kindOf(node: CameraNode): string | null {
  const data = node.data;
  if (data && typeof data === "object" && "kind" in data) {
    const kind = (data as { kind?: unknown }).kind;
    return typeof kind === "string" ? kind : null;
  }
  return null;
}

/** The node the opening camera is about: the one asked for when the graph
 *  shows it, else the first vendor, else the first node. */
export function openingTarget<N extends CameraNode>(
  nodes: readonly N[],
  openOnNodeId: string | null | undefined,
): N | null {
  if (openOnNodeId) {
    const asked = nodes.find((n) => n.id === openOnNodeId);
    if (asked) return asked;
  }
  return nodes.find((n) => kindOf(n) === "vendor") ?? nodes[0] ?? null;
}

/** The node and the nodes one edge away from it, either direction. */
export function directNeighborhood<N extends CameraNode>(
  nodes: readonly N[],
  edges: readonly CameraEdge[],
  nodeId: string,
): N[] {
  const ids = new Set<string>([nodeId]);
  for (const edge of edges) {
    if (edge.source === nodeId) ids.add(edge.target);
    if (edge.target === nodeId) ids.add(edge.source);
  }
  return nodes.filter((n) => ids.has(n.id));
}

/**
 * The camera Graph opens with (chapter 104 §Graph): zoom 1, so labels are
 * readable, centered on the target node and its direct neighbors when they
 * fit the canvas at that zoom, else on the target node alone. It is never a
 * fit of the whole graph. `null` for an empty graph.
 */
export function openingCamera(
  nodes: readonly CameraNode[],
  edges: readonly CameraEdge[],
  openOnNodeId: string | null | undefined,
  canvas: Size,
): Viewport | null {
  const target = openingTarget(nodes, openOnNodeId);
  if (!target) return null;
  const around = boundsOfNodes(directNeighborhood(nodes, edges, target.id));
  const fits =
    around !== null &&
    around.width * OPENING_ZOOM + 2 * OPENING_MARGIN <= canvas.width &&
    around.height * OPENING_ZOOM + 2 * OPENING_MARGIN <= canvas.height;
  const center = rectCenter(fits && around ? around : nodeRect(target));
  return centerOnPoint(center, OPENING_ZOOM, canvas);
}

/** The camera that brings one node to the middle of the view. The zoom is
 *  kept when it is 1 or more, and raised to 1 when it is less, so the label
 *  of the node can be read. */
export function focusCamera(node: CameraNode, current: Viewport, canvas: Size): Viewport {
  const zoom = Math.max(OPENING_ZOOM, current.zoom || OPENING_ZOOM);
  return centerOnPoint(rectCenter(nodeRect(node)), zoom, canvas);
}

/** How the minimap draws graph coordinates: `map = graph * scale + (x, y)`,
 *  in CSS pixels of the map. */
export interface MapTransform {
  scale: number;
  x: number;
  y: number;
}

/**
 * The transform of the minimap. The map shows the whole graph and the whole
 * viewport: the union of the node bounds and the viewport rectangle, scaled
 * to the map and centered in it. So a node outside the viewport is always on
 * the map, and when the whole graph is inside the viewport the viewport
 * rectangle is the shown area.
 */
export function minimapTransform(
  bounds: Rect | null,
  view: Rect,
  map: Size,
  padding = 0,
): MapTransform {
  const shown = bounds ? unionRect(bounds, view) : view;
  const innerWidth = Math.max(map.width - 2 * padding, 1);
  const innerHeight = Math.max(map.height - 2 * padding, 1);
  const scale = Math.min(
    innerWidth / Math.max(shown.width, 1),
    innerHeight / Math.max(shown.height, 1),
  );
  return {
    scale,
    x: padding + (innerWidth - shown.width * scale) / 2 - shown.x * scale,
    y: padding + (innerHeight - shown.height * scale) / 2 - shown.y * scale,
  };
}

/** A graph rectangle in map pixels. */
export function rectToMap(rect: Rect, transform: MapTransform): Rect {
  return {
    x: rect.x * transform.scale + transform.x,
    y: rect.y * transform.scale + transform.y,
    width: rect.width * transform.scale,
    height: rect.height * transform.scale,
  };
}

/** A point of the map in graph coordinates. */
export function mapPointToGraph(point: Point, transform: MapTransform): Point {
  return {
    x: (point.x - transform.x) / transform.scale,
    y: (point.y - transform.y) / transform.scale,
  };
}
