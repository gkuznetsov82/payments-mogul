// The graph model of the page (chapter 104; spec 74 §Visualization
// interaction minimums).
//
// Everything the Graph view shows and lets the author change, except the
// canvas itself: Topology / Pipeline, the pipeline scope, the expanded
// profiles, the edge filters, the neighborhood focus, the find text, the
// spacing, the positions the author dragged nodes to, the selection, and the
// viewport each graph was last left at. App.tsx holds one model for the
// page, so all of it stays while the author looks at another view: the
// canvas is unmounted when Graph is closed and mounts again on this state.
//
// The selection is part of the model because it is one selection for the
// whole page: World shows the fields of the node that is selected here, and
// Graph highlights the party that was chosen in World.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Edge, Node } from "@xyflow/react";

import type { Viewport } from "../components/GraphCanvas";
import { elkLayoutGraph, layoutGraph, neighborhood, prunePositions } from "../lib/layout";
import { nodeKindsForSection } from "../lib/sections";
import { composeAggregateGraph, isSuperNodeId, superNodeId } from "../lib/supernodes";
import {
  classifyEdgeKind,
  PIPELINE_SCOPE_AGGREGATE,
  type AnalysisReport,
  type AnalyzeEdge,
  type AnalyzeNode,
  type EdgeClass,
  type EdgeKind,
  type GraphView,
  type PipelineAggregate,
  type PipelineScope,
  type PipelineView,
  type Section,
} from "../lib/types";

export type Spacing = "compact" | "normal" | "spacious" | "roomy";

export const SPACING_FACTOR: Record<Spacing, number> = {
  compact: 0.7,
  normal: 1.0,
  spacious: 1.5,
  roomy: 2.2,
};

type Positions = Record<string, { x: number; y: number }>;

/** The positions the author dragged nodes to, by the layout they were
 *  dragged in (`pinKey`): one set per graph, and one per neighborhood of
 *  Focus mode. The radial layout of Focus mode has coordinates of its own
 *  (its centre is the focus node at 0,0), so a place chosen in one layout
 *  says nothing about the other. */
type ManualOverrides = Record<string, Positions>;

const NO_PINS: Positions = {};

// What the page shows while it has no analysis: no session is open and nothing
// has been run, or the session was closed. These are the same arrays on every
// render. The graph memos and the layout effect below compare their inputs by
// identity, so a new `[]` per render would lay the empty graph out again on
// every render, and the layout pass ends in a state update: a loop.
const NO_NODES: AnalyzeNode[] = [];
const NO_EDGES: AnalyzeEdge[] = [];
const NO_PIPELINE_VIEWS: PipelineView[] = [];

/** The most matches Find a node lists under its input. */
export const FIND_LIMIT = 8;

/** Every node id a view of an analysis can show: the topology graph, the
 *  stage nodes of each profile, and the supernode of each profile. */
export function nodeIdsOfAnalysis(analysis: AnalysisReport | null): Set<string> {
  const ids = new Set<string>((analysis?.graph.nodes ?? NO_NODES).map((n) => n.id));
  for (const view of analysis?.pipeline_views ?? NO_PIPELINE_VIEWS) {
    ids.add(superNodeId(view.profile_id));
    for (const n of view.nodes) ids.add(n.id);
  }
  for (const n of analysis?.pipeline_aggregate?.nodes ?? []) ids.add(n.id);
  return ids;
}

/** The edge of the analysis a drawn edge stands for. The layout numbers the
 *  edges it draws (`e-<n>-…`), and that number is the place of the edge among
 *  the edges of that one layout: a neighborhood of Focus mode, a set of edge
 *  filters. It is not a place in any other list, so an edge is never looked
 *  up by it; the drawn edge carries the edge it was made from. */
export function analyzeEdgeOf(drawn: Edge | undefined): AnalyzeEdge | null {
  const original = (drawn?.data as { original?: AnalyzeEdge } | undefined)?.original;
  return original ?? null;
}

function sameEnds(a: AnalyzeEdge, b: AnalyzeEdge): boolean {
  return a.source === b.source && a.target === b.target && a.kind === b.kind;
}

/**
 * The edge of `lists` that `picked` is: the same object, else the edge with
 * the same source, target, kind and attributes, else the first edge with the
 * same source, target and kind. The lists are searched in order for each
 * rule. Null when no list holds such an edge.
 *
 * A selected edge is held as the edge itself. A new revision of the draft,
 * or another set of expanded profiles, answers with new objects; the
 * selection follows to the edge that is the same relation.
 */
export function resolveEdge(
  picked: AnalyzeEdge,
  lists: readonly (readonly AnalyzeEdge[])[],
): AnalyzeEdge | null {
  for (const edges of lists) {
    if (edges.includes(picked)) return picked;
  }
  const attrs = JSON.stringify(picked.attrs ?? null);
  for (const edges of lists) {
    const twin = edges.find((e) => sameEnds(e, picked) && JSON.stringify(e.attrs ?? null) === attrs);
    if (twin) return twin;
  }
  for (const edges of lists) {
    const alike = edges.find((e) => sameEnds(e, picked));
    if (alike) return alike;
  }
  return null;
}

/** The profile a stage node id (`pv:<profile_id>:…`) or a supernode id names. */
function profileOfNodeId(nodeId: string): string | null {
  const stage = /^pv:([^:]+):/.exec(nodeId);
  if (stage) return stage[1];
  return isSuperNodeId(nodeId) ? nodeId.replace(/^pv_super:/, "") : null;
}

export interface GraphModel {
  // ------------------------------------------------------------ the analysis
  topologyNodes: AnalyzeNode[];
  topologyEdges: AnalyzeEdge[];
  pipelineViews: PipelineView[];
  pipelineAggregate: PipelineAggregate | null;
  /** Every node id a view of this analysis can show. */
  knownNodeIds: Set<string>;
  /** The supernode of each pipeline profile, as the aggregate Pipeline graph
   *  draws a collapsed profile. */
  profileSuperNodes: AnalyzeNode[];

  // ------------------------------------------------------------- what is shown
  viewMode: GraphView;
  pipelineScope: PipelineScope;
  isAggregateScope: boolean;
  /** `topology`, or `pipeline|<scope>`: one graph, with a viewport of its own. */
  viewKey: string;
  activeNodes: AnalyzeNode[];
  activeEdges: AnalyzeEdge[];
  expandedProfiles: Set<string>;
  edgeClassFilter: Set<EdgeClass>;
  /** The section whose nodes stay lit on the Topology graph; null for all. */
  highlightSection: Section | null;
  neighborhoodMode: boolean;
  neighborhoodDepth: number;
  focusActive: boolean;
  flavor: "topology" | "pipeline" | "pipeline_aggregate" | "focus";
  spacing: Spacing;
  dragLocked: boolean;
  fadedNodeIds: Set<string>;
  laidOut: { nodes: Node[]; edges: Edge[] };

  // ---------------------------------------------------------------- find a node
  findText: string;
  /** The nodes of the shown graph the find text matches, at most `FIND_LIMIT`. */
  findMatches: AnalyzeNode[];
  /** How many nodes match in all. */
  findMatchCount: number;

  // ------------------------------------------------------------------ selection
  selectedNodeId: string | null;
  focusedNodeId: string | null;
  /** The id the canvas knows the selected edge by, when it draws it. */
  focusedEdgeId: string | null;
  /** The selected edge, when the selection is one and the analysis still
   *  has it: an edge of the shown graph, or of another graph of the world. */
  selectedEdge: AnalyzeEdge | null;
  /** Whether the canvas draws the selected edge. */
  selectedEdgeDrawn: boolean;

  // --------------------------------------------------------------------- camera
  /** Changes when the canvas must open again: another document, another
   *  graph, or a layout the author asked for. The key of the canvas. */
  canvasKey: string;
  /** The viewport the shown graph was last left at, or null. */
  savedViewport: Viewport | null;
  /** The node the opening camera shows the neighborhood of. */
  openOnNodeId: string | null;

  // -------------------------------------------------------------------- actions
  setViewMode: (next: GraphView) => void;
  setPipelineScope: (next: PipelineScope) => void;
  setEdgeClassFilter: (next: Set<EdgeClass>) => void;
  setHighlightSection: (next: Section | null) => void;
  setNeighborhoodMode: (next: boolean) => void;
  setNeighborhoodDepth: (next: number) => void;
  setSpacing: (next: Spacing) => void;
  setDragLocked: (next: boolean) => void;
  setFindText: (next: string) => void;
  toggleProfileExpand: (profileId: string) => void;
  expandAllProfiles: () => void;
  collapseAllProfiles: () => void;
  reapplyAutoLayout: () => void;
  resetManualLayout: () => void;
  moveNode: (id: string, position: { x: number; y: number }) => void;
  /** Select a node as a click on the canvas does (a supernode also expands
   *  or collapses its profile). Null clears the selection. */
  selectNodeOnGraph: (id: string | null) => void;
  /** Select an edge by the id the canvas knows it by, and return it. Null
   *  clears the edge selection; an id the canvas does not draw yet (another
   *  graph is being switched to) is selected once it is drawn. */
  selectEdgeOnGraph: (id: string | null) => AnalyzeEdge | null;
  /** Select a node without touching what the graph shows (World). */
  selectNode: (id: string | null) => void;
  /** Select an edge of the world (a connection row of the details). */
  selectEdge: (edge: AnalyzeEdge) => void;
  /** Make the graph show a node and select it: the view, the pipeline scope
   *  and the expanded profiles change as far as needed, and the find text is
   *  dropped. Returns the key of the graph that shows it. */
  revealNode: (nodeId: string, profileHint?: string | null) => string;
  /** Forget the viewport a graph was left at: it opens on its opening camera. */
  forgetViewport: (viewKey?: string) => void;
  saveViewport: (viewport: Viewport) => void;
  /** Follow a selection to another node id, or clear it (a rename, an undo).
   *  With `whenCleared`, a selection that was cleared meanwhile is set too.
   *  `focusToo` (default true) moves the highlight of the graph with it. */
  followSelection: (
    from: string,
    to: string | null,
    whenCleared?: boolean,
    focusToo?: boolean,
  ) => void;
  /** Back to the state of a page that has just opened a document. */
  reset: () => void;
}

export function useGraphModel(analysis: AnalysisReport | null): GraphModel {
  const [viewMode, setViewModeState] = useState<GraphView>("topology");
  // Pipeline scope: `__aggregate__` (default) or a profile_id. Spec 74
  // §Pipeline scope UX requires this to be explicit and prominent — surfaced
  // by the PipelineScopeControl of the Graph view.
  const [pipelineScope, setPipelineScopeState] = useState<PipelineScope>(PIPELINE_SCOPE_AGGREGATE);
  const [overrides, setOverrides] = useState<ManualOverrides>({});
  const [layoutNonce, setLayoutNonce] = useState(0); // forces re-layout on demand
  const [dragLocked, setDragLocked] = useState(false);
  const [neighborhoodMode, setNeighborhoodMode] = useState(false);
  const [neighborhoodDepth, setNeighborhoodDepth] = useState(2);
  // Spacing knob (spec 74 §Readability): scales node + rank separation so
  // dense graphs can be spread out on demand. Mental-map cache is cleared
  // on change so the new spacing visibly takes effect.
  const [spacing, setSpacingState] = useState<Spacing>("normal");
  // Progressive disclosure (spec 74 §Progressive disclosure):
  //   - aggregate scope defaults to a collapsed supernode-per-profile view;
  //     `expandedProfiles` holds the profiles whose internals are visible.
  //   - edge-class filters narrow the visible edges to the relevant class set.
  const [expandedProfiles, setExpandedProfiles] = useState<Set<string>>(new Set());
  const [edgeClassFilter, setEdgeClassFilter] = useState<Set<EdgeClass>>(
    new Set(["structural", "cross_pipeline"]),
  );
  const [highlightSection, setHighlightSection] = useState<Section | null>(null);
  const [findText, setFindText] = useState("");

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [focusedNodeId, setFocusedNodeId] = useState<string | null>(null);
  // The selected edge is held as the edge itself (`resolveEdge`), whatever
  // graph draws it: a press on the canvas, or a connection row of World for
  // a party of the other graph.
  const [pickedEdge, setPickedEdge] = useState<AnalyzeEdge | null>(null);
  // An edge asked for by its canvas id before the canvas draws it.
  const [pendingEdgeId, setPendingEdgeId] = useState<string | null>(null);

  // The canvas opens again (its opening camera, chapter 104 §Graph) when
  // this changes: another document, or a layout the author asked for.
  const [cameraNonce, setCameraNonce] = useState(0);
  // The viewport each layout was last left at, by `viewportKey`.
  const savedViewportsRef = useRef<Record<string, Viewport>>({});

  // Mental-map continuity (spec 74 §Mental-map continuity): cache positions
  // by node id so unchanged nodes stay put across scope switches, filter
  // toggles, expand/collapse transitions and confirmed edits. A node the
  // cache does not hold is placed relative to the nodes it does hold, on a
  // spot of its own (lib/layout.ts `placeAmongAnchored`), and only then
  // cached. The radial positions of Focus mode are never cached. The cache
  // holds nodes of the document only: a node that leaves it (an undo, a
  // delete, a rename) loses its position, so an id that comes back is a new
  // node and does not land on whatever was put on its old spot.
  const positionCacheRef = useRef<Positions>({});

  const topologyNodes = analysis?.graph.nodes ?? NO_NODES;
  const topologyEdges = analysis?.graph.edges ?? NO_EDGES;
  const pipelineViews = analysis?.pipeline_views ?? NO_PIPELINE_VIEWS;
  const pipelineAggregate = analysis?.pipeline_aggregate ?? null;

  const isAggregateScope = pipelineScope === PIPELINE_SCOPE_AGGREGATE;
  const viewKey = viewMode === "topology" ? "topology" : `pipeline|${pipelineScope}`;

  const knownNodeIds = useMemo(() => nodeIdsOfAnalysis(analysis), [analysis]);
  const profileSuperNodes = useMemo(
    () =>
      composeAggregateGraph({
        views: pipelineViews,
        aggregate: pipelineAggregate,
        expandedProfiles: new Set(),
      }).nodes.filter((n) => isSuperNodeId(n.id)),
    [pipelineViews, pipelineAggregate],
  );

  // -------------------------------------------------- active drill-down view
  const activePipelineView = useMemo(() => {
    if (pipelineViews.length === 0) return null;
    if (isAggregateScope) return null;
    return pipelineViews.find((v) => v.profile_id === pipelineScope) ?? pipelineViews[0] ?? null;
  }, [pipelineViews, pipelineScope, isAggregateScope]);

  // Active graph derivation. In aggregate scope we COMPOSE nodes/edges from
  // the per-profile views + cross-pipeline edges, collapsing un-expanded
  // profiles into supernodes. Edge-class filter is then applied so the user
  // sees only the relations they care about.
  const composed = useMemo(() => {
    if (viewMode === "topology") {
      return { nodes: topologyNodes, edges: topologyEdges };
    }
    if (isAggregateScope) {
      return composeAggregateGraph({
        views: pipelineViews,
        aggregate: pipelineAggregate,
        expandedProfiles,
      });
    }
    return {
      nodes: activePipelineView?.nodes ?? NO_NODES,
      edges: activePipelineView?.edges ?? NO_EDGES,
    };
  }, [
    viewMode,
    topologyNodes,
    topologyEdges,
    isAggregateScope,
    pipelineViews,
    pipelineAggregate,
    expandedProfiles,
    activePipelineView,
  ]);

  const activeNodes: AnalyzeNode[] = composed.nodes;
  const activeEdges: AnalyzeEdge[] = useMemo(
    () => composed.edges.filter((e) => edgeClassFilter.has(classifyEdgeKind(e.kind as EdgeKind))),
    [composed.edges, edgeClassFilter],
  );

  // Focus mode (spec 74 §Layout strategy hybrid): a radial layout of the
  // neighborhood of the selected node, in coordinates of its own. It needs
  // a selected node the shown graph has: a party of the other graph, or a
  // supernode that gave way to its stages, has no neighborhood here.
  const focusActive = useMemo(
    () =>
      neighborhoodMode &&
      selectedNodeId !== null &&
      activeNodes.some((n) => n.id === selectedNodeId),
    [neighborhoodMode, selectedNodeId, activeNodes],
  );
  // The layout nodes are dragged in, and the layout a viewport is of.
  const pinKey = focusActive ? `${viewKey}|focus|${selectedNodeId}` : viewKey;
  const viewportKey = focusActive ? `${viewKey}|focus` : viewKey;

  const activeOverrides = overrides[pinKey] ?? NO_PINS;

  // -------------------------------------------------- section + find filter
  const sectionKinds = nodeKindsForSection(highlightSection);
  const findLower = findText.trim().toLowerCase();
  const allMatches = useMemo(
    () =>
      findLower.length === 0
        ? NO_NODES
        : activeNodes.filter(
            (n) =>
              n.label.toLowerCase().includes(findLower) || n.id.toLowerCase().includes(findLower),
          ),
    [activeNodes, findLower],
  );
  const findMatches = useMemo(() => allMatches.slice(0, FIND_LIMIT), [allMatches]);

  const visibleNodeIds = useMemo(() => {
    const matched = findLower.length === 0 ? null : new Set(allMatches.map((n) => n.id));
    const ids = new Set<string>();
    for (const n of activeNodes) {
      const kindOk =
        viewMode === "pipeline" ||
        sectionKinds === null ||
        sectionKinds.size === 0 ||
        sectionKinds.has(n.kind);
      // The find text fades the nodes it does not match, except the selected
      // one: the selection is what the author is looking at.
      const findOk = matched === null || matched.has(n.id) || n.id === selectedNodeId;
      if (kindOk && findOk) ids.add(n.id);
    }
    return ids;
    // `sectionKinds` is rebuilt per render from `highlightSection`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeNodes, highlightSection, findLower, allMatches, viewMode, selectedNodeId]);

  // Neighborhood mode: only a depth-N subgraph around the selected node.
  const neighborhoodIds = useMemo(() => {
    if (!focusActive || !selectedNodeId) return null;
    return neighborhood(selectedNodeId, activeEdges, neighborhoodDepth);
  }, [focusActive, selectedNodeId, activeEdges, neighborhoodDepth]);

  const fadedNodeIds = useMemo(() => {
    const faded = new Set<string>();
    for (const n of activeNodes) {
      if (!visibleNodeIds.has(n.id)) {
        faded.add(n.id);
        continue;
      }
      if (neighborhoodIds && !neighborhoodIds.has(n.id)) faded.add(n.id);
    }
    return faded;
  }, [activeNodes, visibleNodeIds, neighborhoodIds]);

  // -------------------------------------------------- layout
  // Synchronous dagre is the primary layout engine inside React's render
  // cycle so component tests stay synchronous and deterministic. ELK
  // (hierarchical, crossing-minimised) runs as a non-blocking enhancement
  // pass in the browser only; in tests/jsdom we skip it (spec 74 §Hierarchical
  // layout quality, with a deterministic fallback being acceptable).
  //
  // When focus mode is on AND a node is selected (`focusActive`), we route
  // layout through the radial "focus" flavor instead — spec 74 §Layout
  // strategy hybrid: mindmap-style local view that's visibly less tangled
  // than the baseline.

  // In focus mode we restrict the layout *input* to just the depth-N
  // neighborhood. Otherwise the radial cluster sits on top of every
  // non-neighborhood node still rendered at its old TB-tree position
  // (just at 25% opacity), producing a cluttered view.
  const layoutNodes: AnalyzeNode[] = useMemo(() => {
    if (focusActive && neighborhoodIds) {
      return activeNodes.filter((n) => neighborhoodIds.has(n.id));
    }
    return activeNodes;
  }, [focusActive, neighborhoodIds, activeNodes]);

  const layoutEdges: AnalyzeEdge[] = useMemo(() => {
    if (focusActive && neighborhoodIds) {
      return activeEdges.filter(
        (e) => neighborhoodIds.has(e.source) && neighborhoodIds.has(e.target),
      );
    }
    return activeEdges;
  }, [focusActive, neighborhoodIds, activeEdges]);

  const baseFlavor: "topology" | "pipeline" | "pipeline_aggregate" =
    viewMode === "topology" ? "topology" : isAggregateScope ? "pipeline_aggregate" : "pipeline";
  const flavor = focusActive ? "focus" : baseFlavor;

  const spacingFactor = SPACING_FACTOR[spacing];

  // Before any layout of this render reads the cache: drop the positions of
  // the nodes no view of this document can show any more. The nodes of a
  // collapsed profile, of another pipeline scope and of the other view are
  // still nodes of the document and keep theirs.
  const prunedForRef = useRef<Set<string> | null>(null);
  if (prunedForRef.current !== knownNodeIds) {
    prunedForRef.current = knownNodeIds;
    positionCacheRef.current = prunePositions(positionCacheRef.current, knownNodeIds);
  }
  // The positions the author dragged nodes to are kept the same way: the pin
  // of a node that left the document is released.
  useEffect(() => {
    const stale = (pins: Positions) => Object.keys(pins).some((id) => !knownNodeIds.has(id));
    if (!Object.values(overrides).some(stale)) return;
    setOverrides((prev) => {
      const next: ManualOverrides = {};
      for (const [key, pins] of Object.entries(prev)) {
        next[key] = prunePositions(pins, knownNodeIds);
      }
      return next;
    });
  }, [knownNodeIds, overrides]);

  // The ids the last base layout drew (see the cache update below).
  const shownIdsRef = useRef<ReadonlySet<string>>(new Set());

  const focusNodeForLayout = focusActive ? selectedNodeId : null;
  const baseLayout = useMemo(() => {
    return layoutGraph(layoutNodes, layoutEdges, {
      flavor,
      overrides: activeOverrides,
      hintPositions: positionCacheRef.current,
      shownBefore: shownIdsRef.current,
      profileBands: pipelineAggregate?.profiles,
      focusNodeId: focusNodeForLayout,
      focusDepth: neighborhoodDepth,
      spacingFactor,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    layoutNodes,
    layoutEdges,
    flavor,
    activeOverrides,
    pipelineAggregate?.profiles,
    layoutNonce,
    focusNodeForLayout,
    neighborhoodDepth,
    spacingFactor,
  ]);

  // The asynchronous pass answers for one base layout. While the pass for
  // the layout that is shown has not landed, the base layout is shown: the
  // answer for an earlier graph (the other view, another scope) is not
  // drawn in its place, so a canvas that opens on a graph opens on that
  // graph's nodes.
  const [elkOverlay, setElkOverlay] = useState<{
    of: unknown;
    nodes: Node[];
    edges: Edge[];
  } | null>(null);

  useEffect(() => {
    // Skip ELK overlay when running under vitest/jsdom — saves us ~700kB of
    // module load and the worker-pool crash that elkjs's bundled worker
    // boot causes in the test runner.
    if (typeof window === "undefined") return;
    const proc = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process;
    const env = proc?.env;
    if (env?.VITEST || env?.NODE_ENV === "test") return;
    let cancelled = false;
    elkLayoutGraph(layoutNodes, layoutEdges, {
      flavor,
      overrides: activeOverrides,
      hintPositions: positionCacheRef.current,
      profileBands: pipelineAggregate?.profiles,
      focusNodeId: focusNodeForLayout,
      focusDepth: neighborhoodDepth,
      spacingFactor,
    })
      .then((next) => {
        if (cancelled) return;
        if (!focusActive) {
          for (const n of next.nodes) {
            positionCacheRef.current[n.id] = n.position;
          }
        }
        setElkOverlay({ of: baseLayout, nodes: next.nodes, edges: next.edges });
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
    // The pass is for one base layout: it runs again when that is rebuilt.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [baseLayout]);

  // Update the position cache from the synchronous base layout too, so
  // mental-map continuity works in tests where ELK doesn't run. A new node
  // is cached at the spot the layout gave it among the cached ones, and so is
  // a node the layout moved off a cached spot that another node had taken. A
  // node the author dragged is shown at its pin and keeps what was cached.
  if (!focusActive) {
    for (const n of baseLayout.nodes) {
      if (!positionCacheRef.current[n.id] || !activeOverrides[n.id]) {
        positionCacheRef.current[n.id] = n.position;
      }
    }
    // What this layout drew. The next layout reads it to tell a node that
    // comes back into view (a profile expanded again) from one that stayed:
    // only the first may be moved off a place the author dropped a node on.
    shownIdsRef.current = new Set(baseLayout.nodes.map((n) => n.id));
  }

  const laidOut = elkOverlay && elkOverlay.of === baseLayout ? elkOverlay : baseLayout;

  // -------------------------------------------------- selection
  const laidOutRef = useRef(laidOut);
  laidOutRef.current = laidOut;

  // An edge asked for by its canvas id before the canvas drew it (a
  // diagnostic that names an edge of the other graph) is selected once the
  // graph that draws it is laid out.
  useEffect(() => {
    if (pendingEdgeId === null) return;
    const edge = analyzeEdgeOf(laidOut.edges.find((e) => e.id === pendingEdgeId));
    if (!edge) return;
    setPickedEdge(edge);
    setPendingEdgeId(null);
  }, [pendingEdgeId, laidOut]);

  // The selected edge, as the analysis has it now. The shown graph is asked
  // first, so an edge it draws is the object the canvas was given.
  const selectedEdge = useMemo(() => {
    if (!pickedEdge) return null;
    return resolveEdge(pickedEdge, [
      activeEdges,
      composed.edges,
      topologyEdges,
      ...pipelineViews.map((view) => view.edges),
      pipelineAggregate?.edges ?? NO_EDGES,
    ]);
  }, [pickedEdge, activeEdges, composed.edges, topologyEdges, pipelineViews, pipelineAggregate]);

  // The canvas highlights the drawn edge that stands for the selected one.
  const focusedEdgeId = useMemo(() => {
    if (!selectedEdge) return null;
    return laidOut.edges.find((e) => analyzeEdgeOf(e) === selectedEdge)?.id ?? null;
  }, [selectedEdge, laidOut]);

  // The node the opening camera shows the neighborhood of: the selection
  // when the graph shows it, else the first vendor, else the first node.
  const openOnNodeId = useMemo(() => {
    if (selectedNodeId && layoutNodes.some((n) => n.id === selectedNodeId)) return selectedNodeId;
    return (layoutNodes.find((n) => n.kind === "vendor") ?? layoutNodes[0])?.id ?? null;
  }, [selectedNodeId, layoutNodes]);

  // -------------------------------------------------- actions
  const forgetViewport = useCallback((key?: string) => {
    if (key === undefined) {
      savedViewportsRef.current = {};
      return;
    }
    // Both layouts of that graph: its own and the one of Focus mode.
    delete savedViewportsRef.current[key];
    delete savedViewportsRef.current[`${key}|focus`];
  }, []);

  const viewportKeyRef = useRef(viewportKey);
  viewportKeyRef.current = viewportKey;
  const saveViewport = useCallback((viewport: Viewport) => {
    savedViewportsRef.current[viewportKeyRef.current] = viewport;
  }, []);

  /** The graph that is shown was laid out again as a whole: the viewport it
   *  was left at says nothing about it, so the canvas opens again. */
  const reopenCamera = useCallback(() => {
    delete savedViewportsRef.current[viewportKeyRef.current];
    setCameraNonce((n) => n + 1);
  }, []);

  const clearEdgeSelection = useCallback(() => {
    setPickedEdge(null);
    setPendingEdgeId(null);
  }, []);

  const clearSelection = useCallback(() => {
    setSelectedNodeId(null);
    setFocusedNodeId(null);
    clearEdgeSelection();
  }, [clearEdgeSelection]);

  const setViewMode = useCallback(
    (next: GraphView) => {
      setViewModeState(next);
      clearSelection();
    },
    [clearSelection],
  );

  const setPipelineScope = useCallback(
    (next: PipelineScope) => {
      setPipelineScopeState(next);
      clearSelection();
    },
    [clearSelection],
  );

  const moveNode = useCallback(
    (id: string, position: { x: number; y: number }) => {
      setOverrides((prev) => ({ ...prev, [pinKey]: { ...(prev[pinKey] ?? {}), [id]: position } }));
    },
    [pinKey],
  );

  function resetManualLayout() {
    // The pins of the layout that is shown are released. In Focus mode that
    // is the neighborhood layout: the graph behind it keeps its places.
    setOverrides((prev) => {
      const next = { ...prev };
      delete next[pinKey];
      return next;
    });
    // Mental-map cache must also clear or reset becomes a no-op visually.
    if (!focusActive) positionCacheRef.current = {};
    setLayoutNonce((n) => n + 1);
    reopenCamera();
  }

  function setSpacing(next: Spacing) {
    setSpacingState(next);
    // Spacing change is a deliberate reflow — cached positions would
    // override the new spacing if we kept them, so we clear them and bump
    // the layout nonce to trigger a fresh layout pass.
    positionCacheRef.current = {};
    setLayoutNonce((n) => n + 1);
    reopenCamera();
  }

  function reapplyAutoLayout() {
    // Lay out every node of the current view again: the cached positions of
    // its nodes are dropped, so the result is the layout a newly opened
    // document gets. Nodes the author dragged stay pinned (Reset manual
    // layout releases those).
    for (const n of activeNodes) delete positionCacheRef.current[n.id];
    setLayoutNonce((n) => n + 1);
    reopenCamera();
  }

  const toggleProfileExpand = useCallback((profileId: string) => {
    setExpandedProfiles((prev) => {
      const next = new Set(prev);
      if (next.has(profileId)) next.delete(profileId);
      else next.add(profileId);
      return next;
    });
  }, []);

  function expandAllProfiles() {
    // Every supernode gives way to its stage nodes: another graph.
    setExpandedProfiles(new Set<string>(pipelineViews.map((v) => v.profile_id)));
    reopenCamera();
  }

  function collapseAllProfiles() {
    setExpandedProfiles(new Set());
    reopenCamera();
  }

  const selectNodeOnGraph = useCallback(
    (id: string | null) => {
      setSelectedNodeId(id);
      setFocusedNodeId(id);
      clearEdgeSelection();
      // Supernode click expands/collapses the underlying profile —
      // primary progressive-disclosure interaction (spec 74).
      if (id && isSuperNodeId(id)) toggleProfileExpand(id.replace(/^pv_super:/, ""));
    },
    [toggleProfileExpand, clearEdgeSelection],
  );

  const selectEdgeOnGraph = useCallback((id: string | null): AnalyzeEdge | null => {
    const edge =
      id === null ? null : analyzeEdgeOf(laidOutRef.current.edges.find((e) => e.id === id));
    setPickedEdge(edge);
    setPendingEdgeId(id !== null && edge === null ? id : null);
    setSelectedNodeId(null);
    return edge;
  }, []);

  const selectNode = useCallback(
    (id: string | null) => {
      setSelectedNodeId(id);
      setFocusedNodeId(id);
      clearEdgeSelection();
    },
    [clearEdgeSelection],
  );

  const selectEdge = useCallback((edge: AnalyzeEdge) => {
    // The edge is kept as it is, whether or not the shown graph draws it.
    setPickedEdge(edge);
    setPendingEdgeId(null);
    setSelectedNodeId(null);
    setFocusedNodeId(null);
  }, []);

  /** Resolve a target node id against the graphs of the analysis. The graph
   *  that is shown is kept when it shows the node; otherwise the view, the
   *  pipeline scope and the expanded profiles change so that it does: a node
   *  of the topology graph is shown there, a stage node in the Pipeline view,
   *  in the aggregate scope with its profile expanded, or in the scope of its
   *  own profile when another single profile is the scope.
   *
   *  The find text is dropped: it was typed for another search, and it would
   *  fade the node that is asked for and its neighborhood. */
  function revealNode(targetNodeId: string, profileHint?: string | null): string {
    const containingProfile = profileHint ?? profileOfNodeId(targetNodeId);
    let nextMode = viewMode;
    let nextScope = pipelineScope;
    setFindText("");
    if (!activeNodes.some((n) => n.id === targetNodeId)) {
      const inTopology = topologyNodes.some((n) => n.id === targetNodeId);
      if (inTopology) {
        nextMode = "topology";
      } else if (containingProfile || viewMode === "pipeline") {
        nextMode = "pipeline";
        if (nextScope === PIPELINE_SCOPE_AGGREGATE) {
          // Stay in aggregate but expand the containing profile so the
          // supernode unwraps to reveal the target.
          if (containingProfile && !isSuperNodeId(targetNodeId)) {
            setExpandedProfiles((prev) => {
              if (prev.has(containingProfile)) return prev;
              const next = new Set(prev);
              next.add(containingProfile);
              return next;
            });
          }
        } else if (containingProfile) {
          nextScope = containingProfile;
        } else {
          nextScope = PIPELINE_SCOPE_AGGREGATE;
        }
      }
    }
    if (nextMode !== viewMode) setViewModeState(nextMode);
    if (nextScope !== pipelineScope) setPipelineScopeState(nextScope);
    setSelectedNodeId(targetNodeId);
    setFocusedNodeId(targetNodeId);
    clearEdgeSelection();
    return nextMode === "topology" ? "topology" : `pipeline|${nextScope}`;
  }

  const followSelection = useCallback(
    (from: string, to: string | null, whenCleared = false, focusToo = true) => {
      const follow = (current: string | null) =>
        current === from || (whenCleared && current === null) ? to : current;
      setSelectedNodeId(follow);
      if (focusToo) setFocusedNodeId(follow);
    },
    [],
  );

  const reset = useCallback(() => {
    clearSelection();
    setHighlightSection(null);
    setFindText("");
    setPipelineScopeState(PIPELINE_SCOPE_AGGREGATE);
    setExpandedProfiles(new Set());
    setOverrides({});
    positionCacheRef.current = {};
    savedViewportsRef.current = {};
    setLayoutNonce((n) => n + 1);
    setCameraNonce((n) => n + 1);
  }, [clearSelection]);

  return {
    topologyNodes,
    topologyEdges,
    pipelineViews,
    pipelineAggregate,
    knownNodeIds,
    profileSuperNodes,
    viewMode,
    pipelineScope,
    isAggregateScope,
    viewKey,
    activeNodes,
    activeEdges,
    expandedProfiles,
    edgeClassFilter,
    highlightSection,
    neighborhoodMode,
    neighborhoodDepth,
    focusActive,
    flavor,
    spacing,
    dragLocked,
    fadedNodeIds,
    laidOut,
    findText,
    findMatches,
    findMatchCount: allMatches.length,
    selectedNodeId,
    focusedNodeId,
    focusedEdgeId,
    selectedEdge,
    selectedEdgeDrawn: focusedEdgeId !== null,
    canvasKey: `${cameraNonce}|${viewKey}`,
    savedViewport: savedViewportsRef.current[viewportKey] ?? null,
    openOnNodeId,
    setViewMode,
    setPipelineScope,
    setEdgeClassFilter,
    setHighlightSection,
    setNeighborhoodMode,
    setNeighborhoodDepth,
    setSpacing,
    setDragLocked,
    setFindText,
    toggleProfileExpand,
    expandAllProfiles,
    collapseAllProfiles,
    reapplyAutoLayout,
    resetManualLayout,
    moveNode,
    selectNodeOnGraph,
    selectEdgeOnGraph,
    selectNode,
    selectEdge,
    revealNode,
    forgetViewport,
    saveViewport,
    followSelection,
    reset,
  };
}
