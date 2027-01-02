import {
  Background,
  Controls,
  Panel,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  useStore,
  useViewport,
  type Edge,
  type Node,
  type NodeMouseHandler,
  type EdgeMouseHandler,
} from "@xyflow/react";
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
} from "react";

import {
  focusCamera,
  nodeRect,
  openingCamera,
  rectInside,
  sameViewport,
  viewportRect,
  type Viewport,
} from "../lib/camera";
import { Minimap } from "./Minimap";

import "@xyflow/react/dist/style.css";

export type { Viewport } from "../lib/camera";

export interface GraphCanvasHandle {
  /** Moves the viewport so the node is in the middle of the view, at a zoom
   *  of 1 or more. A call made before the canvas can move (just mounted, or
   *  the node not drawn yet) is kept and carried out as soon as it can be. */
  focusNode: (id: string | null) => void;
  /** Moves the viewport to the first of these nodes when none of them lies
   *  wholly inside the view; does nothing when one does, or when the canvas
   *  cannot move yet. Find a node uses it while a name is typed. */
  revealAny: (ids: readonly string[]) => void;
  /** The author's Fit action: the whole graph inside the view. */
  fitView: () => void;
  getViewport: () => Viewport;
}

export interface GraphCanvasProps {
  nodes: Node[];
  edges: Edge[];
  /** ID of the node that should be highlighted (e.g. from a diagnostic click). */
  focusedNodeId: string | null;
  /** ID of the edge that should be highlighted (e.g. from a diagnostic click
   *  with edge_id hint). */
  focusedEdgeId?: string | null;
  /** IDs that should be visually faded (sections / search filter). */
  fadedNodeIds: Set<string>;
  /** When true, drag is disabled (lock mode). */
  dragLocked?: boolean;
  onSelectNode: (id: string | null) => void;
  onSelectEdge: (id: string | null) => void;
  onNodeMoved?: (id: string, position: { x: number; y: number }) => void;
  /** Restored when the canvas mounts. When null/undefined the opening camera
   *  is used. Read once, at mount. */
  initialViewport?: Viewport | null;
  /** The node whose neighborhood the opening camera shows (the selection,
   *  else the first vendor). The opening camera is zoom 1 (labels readable)
   *  centered on that node and its direct neighbours when they fit the canvas
   *  at zoom 1, else on the node. Opening never fits the whole graph. */
  openOnNodeId?: string | null;
  /** Called when the author stops moving the viewport, and after focusNode /
   *  fitView and the opening camera. */
  onViewportChange?: (viewport: Viewport) => void;
}

const MIN_ZOOM = 0.1;
const MAX_ZOOM = 2.5;
const FIT_PADDING = 0.15;

const Inner = forwardRef<GraphCanvasHandle, GraphCanvasProps>(function Inner(
  props,
  ref,
) {
  const rf = useReactFlow();
  const width = useStore((s) => s.width);
  const height = useStore((s) => s.height);
  const canvas = useMemo(() => ({ width, height }), [width, height]);
  // The viewport can be moved once React Flow has its pan/zoom. The opening
  // camera also waits for the canvas to have a size: it is computed from it.
  const canMove = rf.viewportInitialized;
  const sized = width > 0 && height > 0;

  // Read once: a later value of the prop is the page echoing what this
  // canvas reported, not a request to move.
  const initialViewport = useRef(props.initialViewport ?? null).current;

  // The opening camera this canvas last set. While the author has not
  // touched the canvas and the viewport is still that camera, a new layout
  // of the same graph (the ELK pass that follows the first layout) or a new
  // canvas size moves the camera with the neighborhood.
  const openingApplied = useRef<Viewport | null>(null);
  const opened = useRef(initialViewport !== null);
  const touched = useRef(initialViewport !== null);
  // A focusNode call that could not be carried out yet.
  const pendingFocus = useRef<string | null>(null);

  const latest = useRef(props);
  latest.current = props;
  const lastReported = useRef<Viewport | null>(initialViewport);
  // True while the author holds the minimap: the moves of a drag are not
  // reported one by one, only where the drag ends.
  const onMinimap = useRef(false);

  const report = useCallback((next: Viewport) => {
    if (lastReported.current && sameViewport(lastReported.current, next)) return;
    lastReported.current = next;
    latest.current.onViewportChange?.(next);
  }, []);

  const moveTo = useCallback(
    (next: Viewport, announce = true) => {
      void rf.setViewport(next, { duration: 0 });
      if (announce) report(next);
    },
    [rf, report],
  );

  /** The author acted on the canvas: the opening camera no longer follows
   *  the layout, and a focus request that was still waiting is dropped. */
  const authorActed = useCallback(() => {
    touched.current = true;
    pendingFocus.current = null;
  }, []);

  const focusOn = useCallback(
    (id: string): boolean => {
      const node = latest.current.nodes.find((n) => n.id === id);
      if (!node || !canMove) return false;
      moveTo(focusCamera(node, rf.getViewport(), canvas));
      return true;
    },
    [canMove, rf, canvas, moveTo],
  );

  useImperativeHandle(
    ref,
    () => ({
      focusNode: (id) => {
        if (!id) return;
        touched.current = true;
        opened.current = true;
        pendingFocus.current = focusOn(id) ? null : id;
      },
      revealAny: (ids) => {
        if (!canMove) return;
        const wanted = ids
          .map((id) => latest.current.nodes.find((n) => n.id === id))
          .filter((n): n is Node => n !== undefined);
        if (wanted.length === 0) return;
        const view = viewportRect(rf.getViewport(), canvas);
        if (wanted.some((n) => rectInside(nodeRect(n), view))) return;
        touched.current = true;
        opened.current = true;
        pendingFocus.current = null;
        focusOn(wanted[0].id);
      },
      fitView: () => {
        authorActed();
        opened.current = true;
        // React Flow's own fit, the one its fit button uses: it waits for the
        // nodes to be measured and then shows the whole graph.
        void rf
          .fitView({ duration: 0, padding: FIT_PADDING })
          .then(() => report(rf.getViewport()));
      },
      getViewport: () => rf.getViewport(),
    }),
    [rf, focusOn, report, authorActed, canMove, canvas],
  );

  // The opening camera, and a focus request that had to wait.
  const shownIds = useRef<ReadonlySet<string>>(new Set());
  useEffect(() => {
    if (props.nodes.length > 0) {
      // Another graph altogether (Topology to Pipeline, another draft): no
      // node of the graph shown before is left. That graph opens like a
      // canvas that has just mounted. A graph that keeps some of its nodes
      // (an expanded profile, an edit) keeps the viewport.
      const before = shownIds.current;
      const replaced = before.size > 0 && !props.nodes.some((n) => before.has(n.id));
      shownIds.current = new Set(props.nodes.map((n) => n.id));
      if (replaced) {
        touched.current = false;
        opened.current = false;
        openingApplied.current = null;
      }
    }
    if (pendingFocus.current && focusOn(pendingFocus.current)) {
      pendingFocus.current = null;
      touched.current = true;
      opened.current = true;
      return;
    }
    if (touched.current || !canMove || !sized) return;
    if (opened.current) {
      // Follow a new layout only while the viewport is still the opening
      // camera: anything else moved it since (zoom buttons, a pan).
      const applied = openingApplied.current;
      if (!applied || !sameViewport(applied, rf.getViewport())) {
        touched.current = true;
        return;
      }
    }
    const next = openingCamera(props.nodes, props.edges, props.openOnNodeId, canvas);
    if (!next) return;
    opened.current = true;
    if (openingApplied.current && sameViewport(openingApplied.current, next)) return;
    openingApplied.current = next;
    moveTo(next);
  }, [canMove, sized, props.nodes, props.edges, props.openOnNodeId, canvas, rf, focusOn, moveTo]);

  // When the focused node changes, move the viewport to it. The value the
  // canvas mounts with is not a change: the restored viewport, or the opening
  // camera, decides where a canvas that has just opened looks.
  const focusSeen = useRef(props.focusedNodeId);
  useEffect(() => {
    if (focusSeen.current === props.focusedNodeId) return;
    focusSeen.current = props.focusedNodeId;
    if (!props.focusedNodeId) {
      // Nothing is focused any more: a focus that was still waiting for its
      // node is not wanted either.
      pendingFocus.current = null;
      return;
    }
    touched.current = true;
    opened.current = true;
    pendingFocus.current = focusOn(props.focusedNodeId) ? null : props.focusedNodeId;
  }, [props.focusedNodeId, focusOn]);

  const onNodeClick: NodeMouseHandler = (_e, node) => {
    authorActed();
    props.onSelectNode(node.id);
  };
  const onEdgeClick: EdgeMouseHandler = (_e, edge) => {
    authorActed();
    props.onSelectEdge(edge.id);
  };
  const onPaneClick = () => {
    authorActed();
    props.onSelectNode(null);
    props.onSelectEdge(null);
  };
  const onNodeDragStop = (_e: React.MouseEvent, node: Node) => {
    if (props.dragLocked) return;
    props.onNodeMoved?.(node.id, node.position);
  };

  // Apply faded styling and focus highlight without mutating caller arrays.
  const styledNodes = useMemo<Node[]>(
    () =>
      props.nodes.map((n) => {
        const faded = props.fadedNodeIds.has(n.id);
        const focused = props.focusedNodeId === n.id;
        return {
          ...n,
          draggable: !props.dragLocked,
          className: `${n.className ?? ""}${faded ? " wb-node-faded" : ""}${focused ? " wb-node-focused" : ""}`,
          data: { ...(n.data as object), focused, faded, dragLocked: !!props.dragLocked },
        } as Node;
      }),
    [props.nodes, props.fadedNodeIds, props.focusedNodeId, props.dragLocked],
  );

  const styledEdges = useMemo<Edge[]>(
    () =>
      props.edges.map((e) => {
        const focused = props.focusedEdgeId === e.id;
        return {
          ...e,
          className: `${e.className ?? ""}${focused ? " wb-edge-focused" : ""}`,
          animated: focused,
          data: { ...(e.data as object | undefined), focused },
        } as Edge;
      }),
    [props.edges, props.focusedEdgeId],
  );

  return (
    <ReactFlow
      nodes={styledNodes}
      edges={styledEdges}
      onNodeClick={onNodeClick}
      onEdgeClick={onEdgeClick}
      onPaneClick={onPaneClick}
      onNodeDragStart={authorActed}
      onNodeDragStop={onNodeDragStop}
      // A pan or a zoom by hand carries its pointer or wheel event; a move
      // this canvas makes itself carries none.
      onMoveStart={(event) => {
        if (event) authorActed();
      }}
      // Fires when the author stops panning or zooming, and after every move
      // the canvas or the zoom buttons make.
      onMoveEnd={(_event, next) => {
        if (!onMinimap.current) report(next);
      }}
      nodesDraggable={!props.dragLocked}
      defaultViewport={initialViewport ?? undefined}
      proOptions={{ hideAttribution: true }}
      minZoom={MIN_ZOOM}
      maxZoom={MAX_ZOOM}
    >
      <Background gap={24} size={1} />
      <Controls showInteractive={false} />
      <MinimapPanel
        nodes={props.nodes}
        focusedNodeId={props.focusedNodeId}
        fadedNodeIds={props.fadedNodeIds}
        onMoveViewport={(next, phase) => {
          authorActed();
          onMinimap.current = phase === "move";
          moveTo(next, phase === "end");
        }}
      />
    </ReactFlow>
  );
});

/** The minimap, bottom right of the canvas. It is a component of its own so
 *  that a pan redraws the map and not the whole canvas. */
function MinimapPanel(props: {
  nodes: Node[];
  focusedNodeId: string | null;
  fadedNodeIds: Set<string>;
  onMoveViewport: (viewport: Viewport, phase: "move" | "end") => void;
}) {
  const viewport = useViewport();
  const width = useStore((s) => s.width);
  const height = useStore((s) => s.height);
  const canvas = useMemo(() => ({ width, height }), [width, height]);
  return (
    <Panel position="bottom-right" className="wb-minimap-panel">
      <Minimap
        nodes={props.nodes}
        viewport={viewport}
        canvas={canvas}
        focusedNodeId={props.focusedNodeId}
        fadedNodeIds={props.fadedNodeIds}
        onMoveViewport={props.onMoveViewport}
      />
    </Panel>
  );
}

export const GraphCanvas = forwardRef<GraphCanvasHandle, GraphCanvasProps>(
  function GraphCanvas(props, ref) {
    return (
      <ReactFlowProvider>
        <Inner ref={ref} {...props} />
      </ReactFlowProvider>
    );
  },
);
