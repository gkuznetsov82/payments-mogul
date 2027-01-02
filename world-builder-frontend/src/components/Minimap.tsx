import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  boundsOfNodes,
  centerOnPoint,
  mapPointToGraph,
  minimapTransform,
  nodeRect,
  rectToMap,
  viewportRect,
  type CameraNode,
  type MapTransform,
  type Point,
  type Size,
  type Viewport,
} from "../lib/camera";

import "./minimap.css";

/**
 * The minimap of the graph canvas (chapter 104 §Minimap, ADR-0012 decision
 * 40, spec 74 §Canvas): one mark for every node of the graph shown, nodes
 * outside the viewport included, and a rectangle for the part of the graph
 * inside the viewport.
 *
 * It is drawn from the `nodes` it is given and the viewport. It reads no
 * measured DOM node: React Flow's own `<MiniMap>` draws a mark only for a
 * node object that carries dimensions, and the page's node objects carry
 * none, which is why the delivered map showed the rectangle alone.
 */

/** The color of each node kind: the border color the canvas gives that kind
 *  (`.react-flow__node.wb-node-<kind>` in `styles.css`; the Minimap test
 *  reads that file and holds the two together). */
export const KIND_COLOURS: Readonly<Record<string, string>> = {
  vendor: "var(--wb-accent)",
  product: "var(--wb-ok)",
  pop: "var(--wb-warn)",
  pipeline_profile: "#d2a8ff",
  region: "#ffa657",
  calendar: "#79c0ff",
  pv_intent: "var(--wb-accent)",
  pv_destination: "#79c0ff",
  pv_outgoing_intent: "#d2a8ff",
  pv_ledger: "var(--wb-ok)",
  pv_container: "#ffa657",
  pv_posting: "#c5c5c5",
  pv_transfer: "#ffa657",
  pv_fee: "var(--wb-warn)",
  pv_settlement_demand: "var(--wb-error)",
  pv_settlement_policy: "#d2a8ff",
  pv_super: "var(--wb-accent)",
};

/** A kind the canvas gives no color of its own is drawn with the muted
 *  foreground: its canvas border is the panel border, which would not show
 *  on the map. */
export const DEFAULT_KIND_COLOUR = "var(--wb-muted)";

export function kindColour(kind: string | null | undefined): string {
  return (kind && KIND_COLOURS[kind]) || DEFAULT_KIND_COLOUR;
}

export const MINIMAP_WIDTH = 200;
export const MINIMAP_HEIGHT = 150;
/** Map pixels kept free around the shown area. */
export const MINIMAP_PADDING = 6;
/** A mark is never drawn smaller than this, so a node of a very large graph
 *  stays a visible mark. */
export const MINIMAP_MIN_MARK = 2;

export interface MinimapProps {
  /** The nodes of the graph shown. One mark is drawn for each. */
  nodes: readonly CameraNode[];
  viewport: Viewport;
  /** The size of the canvas the viewport belongs to, in CSS pixels. */
  canvas: Size;
  focusedNodeId?: string | null;
  fadedNodeIds?: ReadonlySet<string>;
  /** The viewport a press or a drag on the map asks for (zoom kept).
   *  `phase` is `"move"` while the button is down and `"end"` on release. */
  onMoveViewport: (viewport: Viewport, phase: "move" | "end") => void;
  width?: number;
  height?: number;
}

function kindOf(node: CameraNode): string {
  const data = node.data;
  if (data && typeof data === "object" && "kind" in data) {
    const kind = (data as { kind?: unknown }).kind;
    if (typeof kind === "string") return kind;
  }
  return "";
}

export function Minimap(props: MinimapProps) {
  const width = props.width ?? MINIMAP_WIDTH;
  const height = props.height ?? MINIMAP_HEIGHT;
  const { nodes, viewport, canvas, onMoveViewport } = props;

  const svgRef = useRef<SVGSVGElement | null>(null);
  // While the author drags, the map keeps the transform it had when the
  // button went down. Otherwise the shown area, and so the scale, would
  // change under the pointer as the viewport leaves the node bounds.
  const [held, setHeld] = useState<MapTransform | null>(null);
  const heldRef = useRef<MapTransform | null>(null);
  const lastAsked = useRef<Viewport | null>(null);

  const view = useMemo(() => viewportRect(viewport, canvas), [viewport, canvas]);
  const bounds = useMemo(() => boundsOfNodes(nodes), [nodes]);
  const live = useMemo(
    () => minimapTransform(bounds, view, { width, height }, MINIMAP_PADDING),
    [bounds, view, width, height],
  );
  const transform = held ?? live;

  // Latest values for the window listeners of a drag.
  const latest = useRef({ viewport, canvas, live, onMoveViewport, width, height });
  latest.current = { viewport, canvas, live, onMoveViewport, width, height };

  const moveTo = useCallback((client: Point, phase: "move" | "end") => {
    const now = latest.current;
    const box = svgRef.current?.getBoundingClientRect();
    const t = heldRef.current ?? now.live;
    const point = {
      x: Math.min(now.width, Math.max(0, client.x - (box?.left ?? 0))),
      y: Math.min(now.height, Math.max(0, client.y - (box?.top ?? 0))),
    };
    const next = centerOnPoint(mapPointToGraph(point, t), now.viewport.zoom, now.canvas);
    lastAsked.current = next;
    now.onMoveViewport(next, phase);
  }, []);

  const endDrag = useCallback(() => {
    if (!heldRef.current) return;
    heldRef.current = null;
    setHeld(null);
    const last = lastAsked.current;
    if (last) latest.current.onMoveViewport(last, "end");
  }, []);

  // A drag goes on when the pointer leaves the map, and ends wherever the
  // button is released.
  useEffect(() => {
    if (!held) return;
    const onMouseMove = (e: MouseEvent) => moveTo({ x: e.clientX, y: e.clientY }, "move");
    const onMouseUp = () => endDrag();
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
    return () => {
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };
  }, [held, moveTo, endDrag]);

  const begin = (client: Point) => {
    heldRef.current = latest.current.live;
    setHeld(heldRef.current);
    moveTo(client, "move");
  };

  const onMouseDown = (e: React.MouseEvent) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    begin({ x: e.clientX, y: e.clientY });
  };
  const onTouchStart = (e: React.TouchEvent) => {
    const touch = e.touches[0];
    if (!touch) return;
    e.stopPropagation();
    begin({ x: touch.clientX, y: touch.clientY });
  };
  const onTouchMove = (e: React.TouchEvent) => {
    const touch = e.touches[0];
    if (!touch || !heldRef.current) return;
    moveTo({ x: touch.clientX, y: touch.clientY }, "move");
  };

  const rectangle = rectToMap(view, transform);

  return (
    <div
      className={`wb-minimap${held ? " wb-minimap-dragging" : ""}`}
      data-testid="graph-minimap"
      data-node-count={nodes.length}
      style={{ width, height }}
      onMouseDown={onMouseDown}
      onTouchStart={onTouchStart}
      onTouchMove={onTouchMove}
      onTouchEnd={endDrag}
      onTouchCancel={endDrag}
    >
      <svg
        ref={svgRef}
        className="wb-minimap-svg"
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`Minimap: ${nodes.length} nodes. Click or drag to move the view.`}
      >
        <rect
          className="wb-minimap-viewport"
          data-testid="minimap-viewport"
          x={rectangle.x}
          y={rectangle.y}
          width={Math.max(rectangle.width, 1)}
          height={Math.max(rectangle.height, 1)}
        />
        {nodes.map((node) => {
          const kind = kindOf(node);
          const mark = rectToMap(nodeRect(node), transform);
          const w = Math.max(mark.width, MINIMAP_MIN_MARK);
          const h = Math.max(mark.height, MINIMAP_MIN_MARK);
          const focused = props.focusedNodeId === node.id;
          const faded = props.fadedNodeIds?.has(node.id) ?? false;
          return (
            <rect
              key={node.id}
              className="wb-minimap-mark"
              data-testid="minimap-mark"
              data-node-id={node.id}
              data-kind={kind}
              data-focused={focused ? "true" : undefined}
              data-faded={faded ? "true" : undefined}
              x={mark.x - (w - mark.width) / 2}
              y={mark.y - (h - mark.height) / 2}
              width={w}
              height={h}
              rx={1}
              fill={kindColour(kind)}
            />
          );
        })}
      </svg>
    </div>
  );
}
