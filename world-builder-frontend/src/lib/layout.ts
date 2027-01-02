import dagre from "dagre";
import type { ELK as ElkType, ElkNode, ElkExtendedEdge } from "elkjs/lib/elk-api";
import type { Edge, Node } from "@xyflow/react";

import type { AnalyzeEdge, AnalyzeNode } from "./types";

// Hierarchical crossing-minimised layout (spec 74 §Hierarchical layout quality).
// Primary engine is Eclipse Layout Kernel via elkjs. Dagre is retained as the
// deterministic synchronous fallback used for tests and as a bootstrap before
// the async ELK pass completes.

/** The box the layout reserves for a node (lib/camera.ts reads the same box). */
export const NODE_WIDTH = 220;
export const NODE_HEIGHT = 56;

/** ELK singleton. `elkjs/lib/elk.bundled.js` ships the kernel inline but
 *  still uses a Web Worker by default. We dynamic-import it so unit tests
 *  running under jsdom (where `Worker` is undefined) never load the bundle
 *  and never crash the worker pool. */
let elkInstance: ElkType | null = null;
async function getElk(): Promise<ElkType | null> {
  if (elkInstance) return elkInstance;
  if (!elkAvailable()) return null;
  // Dynamic import keeps elkjs out of the module-load graph for jsdom test
  // runs. Vite + the SPA bundle still tree-shake-include it normally.
  const mod = await import("elkjs/lib/elk.bundled.js");
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const ELK = (mod as any).default as new () => ElkType;
  elkInstance = new ELK();
  return elkInstance;
}

/** True when this runtime can safely run elkjs. Vitest jsdom polyfills
 *  `Worker` but the worker that elkjs spawns ends up crashing the tinypool
 *  child process — so we explicitly detect the test runner and skip the
 *  ELK pass there. */
function elkAvailable(): boolean {
  if (typeof Worker === "undefined") return false;
  const proc = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process;
  const env = proc?.env;
  if (env?.VITEST) return false;
  if (env?.NODE_ENV === "test") return false;
  return true;
}

function elkLayoutOptionsForFlavor(
  _flavor: Flavor,
  spacingFactor = 1,
): Record<string, string> {
  // Topology + pipeline share the same hierarchical top-down options now
  // (spec 74 §Hierarchical layout quality). The flavor argument is kept
  // for future divergence but no longer changes ELK behaviour.
  const s = clampSpacing(spacingFactor);
  return {
    "elk.algorithm": "layered",
    "elk.direction": "DOWN",
    "elk.layered.spacing.nodeNodeBetweenLayers": String(Math.round(110 * s)),
    "elk.spacing.nodeNode": String(Math.round(55 * s)),
    "elk.spacing.edgeNode": String(Math.round(20 * s)),
    "elk.spacing.edgeEdge": String(Math.round(15 * s)),
    "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
    "elk.layered.nodePlacement.strategy": "BRANDES_KOEPF",
    "elk.layered.cycleBreaking.strategy": "GREEDY",
    "elk.edgeRouting": "POLYLINE",
  };
}

// Kind-lane tables used to live here (TOPOLOGY_LAYER + PIPELINE_LAYER) to
// pin specific kinds into specific columns. They were removed: forcing
// every fee / posting / transfer onto a shared x produced the tangled
// vertical pile users reported. Both topology and pipeline flavors now
// trust dagre / ELK ranking by edge structure for a proper top-down tree.


export type Flavor =
  | "topology"
  | "pipeline"
  | "pipeline_aggregate"
  | "focus";

export interface LayoutOptions {
  /** Manual position overrides (from user drag). Pinned: never re-laid out. */
  overrides?: Record<string, { x: number; y: number }>;
  /** Mental-map cache: positions from the previous layout that are
   *  preserved when the same node id appears in this layout (spec 74 §Mental-map
   *  continuity). A node the cache does not hold, or holds on a spot another
   *  cached node has taken, is placed relative to the nodes that keep theirs,
   *  on a spot no other node has (`placeAmongAnchored`). With no cached node
   *  in the graph the layout is a fresh one. */
  hintPositions?: Record<string, { x: number; y: number }>;
  /** The ids the previous layout drew. A cached node that is not among them
   *  is coming back into view (a collapsed profile expanded again), and its
   *  cached place may have been given away meanwhile: it keeps that place
   *  only while no node the author dragged covers it. When this is not given,
   *  every cached node counts as drawn before. */
  shownBefore?: ReadonlySet<string>;
  flavor?: Flavor;
  /** For aggregate flavor: profile id stack order. */
  profileBands?: string[];
  /** For "focus" flavor: node id placed at the center of the radial layout. */
  focusNodeId?: string | null;
  /** For "focus" flavor: how many hops out to lay out. Defaults to 2. */
  focusDepth?: number;
  /** Multiplier applied to nodesep + ranksep (dagre + ELK) and to the
   *  topology lane stride. 1.0 = normal density; <1 packs nodes tighter;
   *  >1 spreads them apart for dense graphs (spec 74 §Readability). */
  spacingFactor?: number;
}

export interface LaidOutGraph {
  nodes: Node[];
  edges: Edge[];
}

/** Synchronous deterministic dagre layout. Used as bootstrap before the async
 *  ELK pass resolves and as the layout in test environments where async UI
 *  layout would slow tests down. */
export function layoutGraph(
  analyzeNodes: AnalyzeNode[],
  analyzeEdges: AnalyzeEdge[],
  options: LayoutOptions = {},
): LaidOutGraph {
  const flavor = options.flavor ?? "topology";
  const overrides = options.overrides ?? {};
  if (flavor === "pipeline_aggregate") {
    return layoutAggregateDagre(analyzeNodes, analyzeEdges, options);
  }
  if (flavor === "focus") {
    return layoutFocusRadial(analyzeNodes, analyzeEdges, options);
  }

  // Both topology and pipeline use the same top-down dendrogram layout
  // (spec 74 §Hierarchical layout quality). The earlier topology-specific
  // L→R + kind-lane snap forced unrelated nodes into shared columns and
  // produced unreadable spaghetti — the tree shape that pipeline view
  // adopted reads better here too.
  const ids = new Set(analyzeNodes.map((n) => n.id));
  const validEdges = analyzeEdges.filter((e) => ids.has(e.source) && ids.has(e.target));

  const spacing = clampSpacing(options.spacingFactor);

  const g = new dagre.graphlib.Graph({ multigraph: true, compound: false });
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({
    rankdir: "TB",
    nodesep: Math.round(56 * spacing),
    ranksep: Math.round(110 * spacing),
    // network-simplex (dagre's default) gives a proper fan-out for small
    // hub-and-spoke graphs. tight-tree collapses them into chains, which
    // is why the 3-supernode aggregate view rendered as a vertical column.
    ranker: "network-simplex",
  });

  for (const n of analyzeNodes) {
    g.setNode(n.id, { width: NODE_WIDTH, height: NODE_HEIGHT });
  }
  validEdges.forEach((e, idx) => g.setEdge(e.source, e.target, {}, `e${idx}`));

  dagre.layout(g);

  const computed: Positions = {};
  for (const n of analyzeNodes) {
    const pos = g.node(n.id);
    computed[n.id] = pos
      ? { x: pos.x - NODE_WIDTH / 2, y: pos.y - NODE_HEIGHT / 2 }
      : { x: 0, y: 0 };
  }
  const placed = placeAmongAnchored(analyzeNodes, validEdges, computed, options);
  const nodes: Node[] = analyzeNodes.map((n) =>
    makeNode(n, placed[n.id], Boolean(overrides[n.id])),
  );
  const edges = makeEdges(validEdges);
  return { nodes, edges };
}

type Position = { x: number; y: number };
type Positions = Record<string, Position>;

/** Free space kept around a node when a new one is fitted in beside it.
 *  Smaller than the gaps of a computed layout at any spacing, so a fresh
 *  layout is never read as a collision. */
const FIT_MARGIN_X = 20;
const FIT_MARGIN_Y = 20;

/** True when the rectangles of two nodes at these positions cover each other. */
function covers(p: Position, q: Position): boolean {
  return Math.abs(p.x - q.x) < NODE_WIDTH && Math.abs(p.y - q.y) < NODE_HEIGHT;
}

/**
 * `positions` without the ids that are not in `present`. Positions are kept
 * for the nodes of the document only: when a node leaves it (an undo, a
 * delete, a rename) its place is free, and a node that later comes back under
 * the same id is a new node. Returns `positions` itself when nothing left, so
 * a state that holds it does not change.
 */
export function prunePositions(positions: Positions, present: ReadonlySet<string>): Positions {
  let kept: Positions | null = null;
  for (const id of Object.keys(positions)) {
    if (present.has(id)) continue;
    if (kept === null) kept = { ...positions };
    delete kept[id];
  }
  return kept ?? positions;
}

/**
 * The positions a layout shows, given the positions it computed and the
 * positions that are already fixed (spec 74 §Mental-map continuity).
 *
 * A node is ANCHORED when the user dragged it (`overrides`) or the mental-map
 * cache holds it (`hintPositions`); it stays where it is. Every other node is
 * NEW: a confirmed batch, an undo or an expanded profile brought it in. A new
 * node must not take its computed position as it stands, because the anchored
 * nodes sit where an EARLIER layout put them, and the computed spot may be one
 * of theirs. So the new nodes are placed relative to the rest, one linked
 * group of new nodes at a time:
 *
 *   1. the group moves by the offset of one anchored node, the one it is
 *      linked to that is nearest in the computed layout, or with no such link
 *      the nearest anchored node of all;
 *   2. if a node of the group would then cover another node, the whole group
 *      steps sideways, nearest free place first.
 *
 * A cached position is a place only while no other cached node has it. The
 * cache may hold the position of a node that was not in the graph for a while
 * (a collapsed profile, another pipeline scope), and another node may have
 * been put there since. So the cached positions are taken in node order, and
 * a cached position whose rectangle covers a cached node taken before it is
 * given up: that node is NEW.
 *
 * A dragged node is not looked at there. Where the author drops a node never
 * moves another node: a cached node the dragged one now covers, in whole or
 * in part, stays where it is, and so does an overlap of two dragged nodes.
 * An overlap the author made by hand is the author's.
 *
 * The one exception is a cached node that was not drawn by the previous
 * layout (`shownBefore` is given and does not hold it): it is coming back
 * into view, and the author may have dropped a node on its empty place while
 * it was hidden. Such a node keeps its cached place only while no dragged
 * node covers it; otherwise it is NEW.
 *
 * So among the nodes the author did not drag no node is drawn on another, a
 * NEW node is never drawn on any node (a dragged one included), and a group
 * keeps the arrangement the computed layout gave it. With no cached node in
 * the graph the layout is a fresh one: offsets are zero, and only a node the
 * user pinned can push the computed positions aside.
 */
export function placeAmongAnchored(
  layoutNodes: { id: string }[],
  layoutEdges: { source: string; target: string }[],
  computed: Positions,
  options: Pick<
    LayoutOptions,
    "overrides" | "hintPositions" | "spacingFactor" | "shownBefore"
  > = {},
): Positions {
  const overrides = options.overrides ?? {};
  const hints = options.hintPositions ?? {};
  const shownBefore = options.shownBefore;
  const at = (id: string): Position => computed[id] ?? { x: 0, y: 0 };

  const placed: Positions = {};
  const fresh = new Set<string>();
  let anyHint = false;
  // The nodes the user dragged are where the user put them.
  for (const n of layoutNodes) {
    const pinned = overrides[n.id];
    if (!pinned) continue;
    placed[n.id] = pinned;
    if (hints[n.id]) anyHint = true;
  }
  // Then the cached positions, each one only while no cached node taken
  // before it covers it. The dragged nodes are not compared with: a drop
  // moves no other node.
  const keptAt: Position[] = [];
  const droppedAt: Position[] = Object.keys(placed).map((id) => placed[id]);
  for (const n of layoutNodes) {
    if (overrides[n.id]) continue;
    const hint = hints[n.id];
    const returning = shownBefore !== undefined && !shownBefore.has(n.id);
    if (
      hint &&
      !keptAt.some((q) => covers(hint, q)) &&
      !(returning && droppedAt.some((q) => covers(hint, q)))
    ) {
      placed[n.id] = hint;
      keptAt.push(hint);
      anyHint = true;
    } else {
      fresh.add(n.id);
    }
  }
  if (fresh.size === 0) return placed;

  const anchored = Object.keys(placed);
  const anchoredSet = new Set(anchored);
  const neighbours = new Map<string, string[]>();
  const link = (a: string, b: string) => {
    if (!neighbours.has(a)) neighbours.set(a, []);
    neighbours.get(a)!.push(b);
  };
  for (const e of layoutEdges) {
    if (e.source === e.target) continue;
    link(e.source, e.target);
    link(e.target, e.source);
  }

  // Linked groups of new nodes, in reading order of the computed layout.
  const readingOrder = (a: string, b: string) =>
    at(a).y - at(b).y || at(a).x - at(b).x || (a < b ? -1 : a > b ? 1 : 0);
  const groups: string[][] = [];
  const grouped = new Set<string>();
  for (const start of [...fresh].sort(readingOrder)) {
    if (grouped.has(start)) continue;
    const group = [start];
    grouped.add(start);
    for (let i = 0; i < group.length; i++) {
      for (const next of neighbours.get(group[i]) ?? []) {
        if (!fresh.has(next) || grouped.has(next)) continue;
        grouped.add(next);
        group.push(next);
      }
    }
    groups.push(group);
  }

  const distance = (a: string, b: string) =>
    Math.abs(at(a).x - at(b).x) + Math.abs(at(a).y - at(b).y);
  /** The anchored node of `candidates(member)` nearest to any member. */
  const nearestAnchored = (group: string[], candidates: (member: string) => string[]) => {
    let best: { anchor: string; d: number } | null = null;
    for (const member of group) {
      for (const anchor of candidates(member)) {
        const d = distance(member, anchor);
        if (best === null || d < best.d) best = { anchor, d };
      }
    }
    return best?.anchor ?? null;
  };

  const spacing = clampSpacing(options.spacingFactor);
  const stride = NODE_WIDTH + Math.round(56 * spacing);
  const taken: Position[] = anchored.map((id) => placed[id]);
  const isFree = (p: Position) =>
    taken.every(
      (q) =>
        Math.abs(p.x - q.x) >= NODE_WIDTH + FIT_MARGIN_X ||
        Math.abs(p.y - q.y) >= NODE_HEIGHT + FIT_MARGIN_Y,
    );

  for (const group of groups) {
    // --- 1. the offset the group moves by
    let move: Position = { x: 0, y: 0 };
    if (anyHint) {
      const lead =
        nearestAnchored(group, (m) =>
          (neighbours.get(m) ?? []).filter((n) => anchoredSet.has(n)),
        ) ?? nearestAnchored(group, () => anchored);
      if (lead !== null) {
        move = { x: placed[lead].x - at(lead).x, y: placed[lead].y - at(lead).y };
      }
    }
    // --- 2. a place of its own
    const fits = (dx: number) =>
      group.every((id) => isFree({ x: at(id).x + move.x + dx, y: at(id).y + move.y }));
    let shift = 0;
    // A placed node can block two steps on each side for each node of the
    // group at most, so a free place is found within this many steps.
    const limit = 2 * group.length * taken.length + 1;
    for (let step = 1; !fits(shift) && step <= limit; step++) {
      if (fits(step * stride)) shift = step * stride;
      else if (fits(-step * stride)) shift = -step * stride;
    }
    for (const id of group) {
      placed[id] = { x: at(id).x + move.x + shift, y: at(id).y + move.y };
      taken.push(placed[id]);
    }
  }
  return placed;
}

/** Async ELK-layered layout. Primary engine in the browser. Output is
 *  deterministic for the same input + options. Manual `overrides` and
 *  `hintPositions` win over ELK's freshly computed positions, in that order.
 *  When ELK isn't available (test runner without Web Workers) we fall back
 *  to the synchronous dagre layout — same shape, deterministic, just less
 *  pretty for dense graphs. */
export async function elkLayoutGraph(
  analyzeNodes: AnalyzeNode[],
  analyzeEdges: AnalyzeEdge[],
  options: LayoutOptions = {},
): Promise<LaidOutGraph> {
  if (!elkAvailable()) return layoutGraph(analyzeNodes, analyzeEdges, options);
  const flavor = options.flavor ?? "topology";
  if (flavor === "focus") {
    // Radial layout doesn't benefit from ELK — small subgraph + explicit
    // ring placement is faster and more interpretable.
    return layoutGraph(analyzeNodes, analyzeEdges, options);
  }
  if (flavor === "pipeline_aggregate") {
    return elkLayoutAggregate(analyzeNodes, analyzeEdges, options);
  }
  return elkLayoutSingle(analyzeNodes, analyzeEdges, options);
}

async function elkLayoutSingle(
  analyzeNodes: AnalyzeNode[],
  analyzeEdges: AnalyzeEdge[],
  options: LayoutOptions,
  yOffset = 0,
): Promise<LaidOutGraph> {
  const overrides = options.overrides ?? {};
  const flavor = options.flavor ?? "topology";

  const ids = new Set(analyzeNodes.map((n) => n.id));
  const validEdges = analyzeEdges.filter((e) => ids.has(e.source) && ids.has(e.target));

  // Topology + pipeline both rank purely by edge structure now — let ELK
  // place every node freely without per-kind layer pinning.
  const elkChildren: ElkNode[] = analyzeNodes.map((n) => ({
    id: n.id,
    width: NODE_WIDTH,
    height: NODE_HEIGHT,
    layoutOptions: {} as Record<string, string>,
  }));

  const elkEdges: ElkExtendedEdge[] = validEdges.map((e, idx) => ({
    id: `e-${idx}-${e.source}->${e.target}-${e.kind}`,
    sources: [e.source],
    targets: [e.target],
  }));

  let result: ElkNode;
  try {
    const elk = await getElk();
    if (!elk) return layoutGraph(analyzeNodes, analyzeEdges, options);
    result = await elk.layout({
      id: "root",
      layoutOptions: elkLayoutOptionsForFlavor(flavor, options.spacingFactor),
      children: elkChildren,
      edges: elkEdges,
    });
  } catch {
    // Fall back to synchronous dagre layout if ELK errors out for any reason
    // — never let layout failure break the UI (spec 74 §Failure behavior).
    return layoutGraph(analyzeNodes, analyzeEdges, options);
  }

  const positions: Positions = {};
  for (const n of analyzeNodes) positions[n.id] = { x: 0, y: yOffset };
  for (const c of result.children ?? []) {
    if (c.x !== undefined && c.y !== undefined) {
      positions[c.id] = { x: c.x, y: c.y + yOffset };
    }
  }

  const placed = placeAmongAnchored(analyzeNodes, validEdges, positions, options);
  const nodes: Node[] = analyzeNodes.map((n) =>
    makeNode(n, placed[n.id], Boolean(overrides[n.id])),
  );
  const edges = makeEdges(validEdges);
  return { nodes, edges };
}

const BAND_GAP = 80;

async function elkLayoutAggregate(
  analyzeNodes: AnalyzeNode[],
  analyzeEdges: AnalyzeEdge[],
  options: LayoutOptions,
): Promise<LaidOutGraph> {
  // Mirrors layoutAggregateDagre: supernodes go into one shared group at
  // the top so 1-root-N-children fans out instead of one-supernode-per-band
  // stacking; expanded profiles each get their own band below.
  const knownBands = options.profileBands ?? [];
  const supernodes: AnalyzeNode[] = [];
  const expandedByProfile = new Map<string, AnalyzeNode[]>();
  for (const n of analyzeNodes) {
    if (n.kind === "pv_super") {
      supernodes.push(n);
      continue;
    }
    const prof = profileIdFromNodeId(n.id) ?? "__default__";
    if (!expandedByProfile.has(prof)) expandedByProfile.set(prof, []);
    expandedByProfile.get(prof)!.push(n);
  }
  const expandedBandOrder: string[] = [];
  for (const p of knownBands) {
    if (expandedByProfile.has(p)) expandedBandOrder.push(p);
  }
  for (const p of expandedByProfile.keys()) {
    if (!expandedBandOrder.includes(p)) expandedBandOrder.push(p);
  }

  const supernodeIds = new Set(supernodes.map((n) => n.id));
  const supernodeEdges: AnalyzeEdge[] = [];
  const intra: Record<string, AnalyzeEdge[]> = {};
  const cross: AnalyzeEdge[] = [];
  for (const e of analyzeEdges) {
    if (supernodeIds.has(e.source) && supernodeIds.has(e.target)) {
      supernodeEdges.push(e);
      continue;
    }
    const sp = profileIdFromNodeId(e.source);
    const tp = profileIdFromNodeId(e.target);
    if (sp && tp && sp === tp && expandedByProfile.has(sp)) {
      (intra[sp] ??= []).push(e);
    } else {
      cross.push(e);
    }
  }

  // The bands are computed without anchors; the whole graph is then placed
  // among its anchored nodes once, so a band offset is never applied twice.
  const bandOptions: LayoutOptions = {
    ...options,
    flavor: "pipeline",
    overrides: {},
    hintPositions: {},
  };
  const allLaidNodes: Node[] = [];
  let yOffset = 0;

  if (supernodes.length > 0) {
    const sub = await elkLayoutSingle(supernodes, supernodeEdges, bandOptions, yOffset);
    allLaidNodes.push(...sub.nodes);
    let groupMaxY = yOffset;
    for (const n of sub.nodes) {
      groupMaxY = Math.max(groupMaxY, n.position.y + NODE_HEIGHT);
    }
    yOffset = groupMaxY + BAND_GAP;
  }

  for (const profileId of expandedBandOrder) {
    const bandNodes = expandedByProfile.get(profileId) ?? [];
    const bandEdges = intra[profileId] ?? [];
    const sub = await elkLayoutSingle(bandNodes, bandEdges, bandOptions, yOffset);
    allLaidNodes.push(...sub.nodes);
    let bandMaxY = yOffset;
    for (const n of sub.nodes) {
      bandMaxY = Math.max(bandMaxY, n.position.y + NODE_HEIGHT);
    }
    yOffset = bandMaxY + BAND_GAP;
  }

  const validIds = new Set(analyzeNodes.map((n) => n.id));
  const crossInScope = cross.filter((e) => validIds.has(e.source) && validIds.has(e.target));
  const intraInScope = expandedBandOrder.flatMap((p) => intra[p] ?? []);
  const scopeEdges = [...supernodeEdges, ...intraInScope, ...crossInScope];
  const allEdges = makeEdges(scopeEdges);

  const computed: Positions = {};
  for (const n of allLaidNodes) computed[n.id] = n.position;
  const placed = placeAmongAnchored(allLaidNodes, scopeEdges, computed, options);
  const overrides = options.overrides ?? {};
  const nodes = allLaidNodes.map((n) => ({
    ...n,
    position: placed[n.id],
    data: { ...n.data, manualPlaced: Boolean(overrides[n.id]) },
  }));
  return { nodes, edges: allEdges };
}

function layoutAggregateDagre(
  analyzeNodes: AnalyzeNode[],
  analyzeEdges: AnalyzeEdge[],
  options: LayoutOptions,
): LaidOutGraph {
  // Aggregate scope mixes:
  //   - supernode placeholders (one per collapsed profile) → laid out
  //     TOGETHER as a single dagre tree so 1-root-2-children renders as
  //     proper fan-out (instead of per-profile bands stacking each
  //     supernode in its own row);
  //   - expanded profiles' stage nodes → each profile keeps its own
  //     vertical band so its internal tree stays self-contained.
  // Cross-pipeline edges between an expanded profile and a collapsed one
  // bridge the two sub-layouts — they're added back at the end.
  const knownBands = options.profileBands ?? [];
  const supernodes: AnalyzeNode[] = [];
  const expandedByProfile = new Map<string, AnalyzeNode[]>();
  for (const n of analyzeNodes) {
    if (n.kind === "pv_super") {
      supernodes.push(n);
      continue;
    }
    const prof = profileIdFromNodeId(n.id) ?? "__default__";
    if (!expandedByProfile.has(prof)) expandedByProfile.set(prof, []);
    expandedByProfile.get(prof)!.push(n);
  }

  const expandedBandOrder: string[] = [];
  for (const p of knownBands) {
    if (expandedByProfile.has(p)) expandedBandOrder.push(p);
  }
  for (const p of expandedByProfile.keys()) {
    if (!expandedBandOrder.includes(p)) expandedBandOrder.push(p);
  }

  // Edge buckets:
  //   - "supernode": both endpoints are supernodes (the dedup'd super-links)
  //   - per-profile intra: both endpoints in the same expanded profile
  //   - cross-everything-else: rendered as straight edges between absolute
  //     positions (no per-band sub-layout participation)
  const supernodeIds = new Set(supernodes.map((n) => n.id));
  const supernodeEdges: AnalyzeEdge[] = [];
  const intra: Record<string, AnalyzeEdge[]> = {};
  for (const e of analyzeEdges) {
    if (supernodeIds.has(e.source) && supernodeIds.has(e.target)) {
      supernodeEdges.push(e);
      continue;
    }
    const sp = profileIdFromNodeId(e.source);
    const tp = profileIdFromNodeId(e.target);
    if (sp && tp && sp === tp && expandedByProfile.has(sp)) {
      (intra[sp] ??= []).push(e);
    }
  }

  // The bands are computed without anchors; the whole graph is then placed
  // among its anchored nodes once, so a band offset is never applied twice.
  const bandOptions: LayoutOptions = {
    ...options,
    flavor: "pipeline",
    overrides: {},
    hintPositions: {},
  };
  const placed: Positions = {};
  let yOffset = 0;

  if (supernodes.length > 0) {
    const sub = layoutGraph(supernodes, supernodeEdges, bandOptions);
    let groupMaxY = yOffset;
    for (const sn of sub.nodes) {
      const pos = { x: sn.position.x, y: sn.position.y + yOffset };
      placed[sn.id] = pos;
      groupMaxY = Math.max(groupMaxY, pos.y + NODE_HEIGHT);
    }
    yOffset = groupMaxY + BAND_GAP;
  }

  for (const profileId of expandedBandOrder) {
    const bandNodes = expandedByProfile.get(profileId) ?? [];
    const bandEdges = intra[profileId] ?? [];
    const sub = layoutGraph(bandNodes, bandEdges, bandOptions);
    let bandMaxY = yOffset;
    for (const sn of sub.nodes) {
      const pos = { x: sn.position.x, y: sn.position.y + yOffset };
      placed[sn.id] = pos;
      bandMaxY = Math.max(bandMaxY, pos.y + NODE_HEIGHT);
    }
    yOffset = bandMaxY + BAND_GAP;
  }

  const validIds = new Set(analyzeNodes.map((n) => n.id));
  const validEdges = analyzeEdges.filter(
    (e) => validIds.has(e.source) && validIds.has(e.target),
  );

  const overrides = options.overrides ?? {};
  const shown = placeAmongAnchored(analyzeNodes, validEdges, placed, options);
  const nodes: Node[] = analyzeNodes.map((n) =>
    makeNode(n, shown[n.id], Boolean(overrides[n.id])),
  );
  return { nodes, edges: makeEdges(validEdges) };
}

function makeNode(
  n: AnalyzeNode,
  position: { x: number; y: number },
  manualPlaced: boolean,
): Node {
  return {
    id: n.id,
    type: "default",
    position,
    data: {
      label: n.label,
      kind: n.kind,
      attrs: n.attrs,
      original: n,
      manualPlaced,
      bandProfileId: profileIdFromNodeId(n.id),
    },
    className: `wb-node wb-node-${n.kind}`,
    draggable: true,
  };
}

function makeEdges(edges: AnalyzeEdge[]): Edge[] {
  return edges.map((e, idx) => ({
    id: `e-${idx}-${e.source}->${e.target}-${e.kind}`,
    source: e.source,
    target: e.target,
    label: e.kind === "pv_cross_pipeline" ? "↪" : e.kind,
    data: { kind: e.kind, attrs: e.attrs, original: e },
    className: `wb-edge wb-edge-${e.kind}`,
  }));
}

/** Clamp the spacing knob into a sane range so a stray slider value can't
 *  produce a 100k-pixel canvas or a degenerate zero-sep layout. Defaults to 1. */
function clampSpacing(factor: number | undefined): number {
  if (typeof factor !== "number" || !Number.isFinite(factor)) return 1;
  if (factor < 0.5) return 0.5;
  if (factor > 3) return 3;
  return factor;
}

function profileIdFromNodeId(id: string): string | null {
  // Stage nodes are `pv:<profile_id>:<rest>`; supernodes use the
  // `pv_super:<profile_id>` namespace and resolve to that profile too.
  const stage = /^pv:([^:]+):/.exec(id);
  if (stage) return stage[1];
  const super_ = /^pv_super:([^:]+)$/.exec(id);
  if (super_) return super_[1];
  return null;
}

// =============================================================================
// Mindmap-style radial focus layout (spec 74 §Layout strategy hybrid).
// Selected node sits at the origin. Each child's angular sector is *inherited
// from its parent*: a ring-2 child takes a sub-slice of its ring-1 parent's
// own sector instead of fighting other parents on the same ring. This keeps
// subtrees grouped — the property that makes hand-drawn mindmaps readable.
// Upstream subtrees (incoming edges) sit on the LEFT semicircle;
// downstream subtrees (outgoing edges) on the RIGHT; preserving the L→R flow.
// Synchronous + deterministic.
// =============================================================================

const FOCUS_RING_RADIUS = 220; // px between consecutive rings
const FOCUS_RING_GROWTH = 80;  // each subsequent ring widens by this much

interface FocusBfsNode {
  id: string;
  depth: number;
  parent: string | null;
  side: "upstream" | "downstream" | "self";
}

function layoutFocusRadial(
  analyzeNodes: AnalyzeNode[],
  analyzeEdges: AnalyzeEdge[],
  options: LayoutOptions,
): LaidOutGraph {
  const overrides = options.overrides ?? {};
  const hints = options.hintPositions ?? {};
  const focusId = options.focusNodeId ?? null;
  const depth = Math.max(1, options.focusDepth ?? 2);

  if (!focusId || !analyzeNodes.some((n) => n.id === focusId)) {
    return layoutGraph(analyzeNodes, analyzeEdges, {
      ...options,
      flavor: "pipeline",
    });
  }

  const nodeIds = new Set(analyzeNodes.map((n) => n.id));
  const validEdges = analyzeEdges.filter(
    (e) => nodeIds.has(e.source) && nodeIds.has(e.target),
  );

  // BFS to assemble the focus tree. We classify each non-root node by "side"
  // (upstream vs downstream) at the moment we discover it; the side is
  // inherited from the parent for nodes deeper than 1 hop, so a downstream
  // subtree stays on the right even if it has incoming edges from siblings.
  const tree = new Map<string, FocusBfsNode>();
  tree.set(focusId, { id: focusId, depth: 0, parent: null, side: "self" });
  const queue: string[] = [focusId];

  // Stable adjacency for deterministic ordering: out-neighbours (downstream)
  // and in-neighbours (upstream), each sorted by id. We mark each parent's
  // children in deterministic order so sibling angles match across runs.
  const outOf = new Map<string, string[]>();
  const inOf = new Map<string, string[]>();
  for (const e of validEdges) {
    if (!outOf.has(e.source)) outOf.set(e.source, []);
    outOf.get(e.source)!.push(e.target);
    if (!inOf.has(e.target)) inOf.set(e.target, []);
    inOf.get(e.target)!.push(e.source);
  }
  for (const arr of outOf.values()) arr.sort();
  for (const arr of inOf.values()) arr.sort();

  while (queue.length > 0) {
    const here = queue.shift()!;
    const node = tree.get(here)!;
    if (node.depth >= depth) continue;
    if (node.depth === 0) {
      // Direct neighbours of the focus split between upstream + downstream.
      for (const child of outOf.get(here) ?? []) {
        if (tree.has(child)) continue;
        tree.set(child, { id: child, depth: 1, parent: here, side: "downstream" });
        queue.push(child);
      }
      for (const child of inOf.get(here) ?? []) {
        if (tree.has(child)) continue;
        tree.set(child, { id: child, depth: 1, parent: here, side: "upstream" });
        queue.push(child);
      }
    } else {
      // Deeper nodes inherit their parent's side; we walk both directions
      // (out + in) since downstream subtrees still contain inbound edges.
      const sides = ["downstream", "upstream"] as const;
      void sides; // semantic comment only
      const children = [
        ...(outOf.get(here) ?? []),
        ...(inOf.get(here) ?? []),
      ];
      // Stable, dedup by insertion order
      const seenChild = new Set<string>();
      for (const child of children) {
        if (child === here) continue;
        if (tree.has(child)) continue;
        if (seenChild.has(child)) continue;
        seenChild.add(child);
        tree.set(child, {
          id: child,
          depth: node.depth + 1,
          parent: here,
          side: node.side === "self" ? "downstream" : node.side,
        });
        queue.push(child);
      }
    }
  }

  // Build parent → children map (deterministic order: by id) for sector
  // assignment. Compute each node's "subtree size" so wider subtrees get
  // proportionally larger angular slices — keeps dense subtrees from
  // squashing sparse ones.
  const childrenOf = new Map<string, string[]>();
  for (const n of tree.values()) {
    if (n.parent === null) continue;
    if (!childrenOf.has(n.parent)) childrenOf.set(n.parent, []);
    childrenOf.get(n.parent)!.push(n.id);
  }
  for (const arr of childrenOf.values()) arr.sort();

  const subtreeSize = new Map<string, number>();
  function computeSubtreeSize(id: string): number {
    if (subtreeSize.has(id)) return subtreeSize.get(id)!;
    const kids = childrenOf.get(id) ?? [];
    let size = 1;
    for (const k of kids) size += computeSubtreeSize(k);
    subtreeSize.set(id, size);
    return size;
  }
  computeSubtreeSize(focusId);

  // Polar placement.
  // Convention: angle 0° = east (+x), 90° = south (+y), 180° = west (-x), 270° = north (-y).
  // Downstream subtree spans -90°..+90° (right semicircle, centered on east).
  // Upstream subtree spans 90°..270° (left semicircle, centered on west).
  const positions: Record<string, { x: number; y: number }> = {
    [focusId]: { x: 0, y: 0 },
  };

  // Seed: assign sectors to the focus node's direct children.
  const focusKids = childrenOf.get(focusId) ?? [];
  const downstream = focusKids.filter((id) => tree.get(id)!.side === "downstream");
  const upstream = focusKids.filter((id) => tree.get(id)!.side === "upstream");

  // Each side's children share that semicircle, weighted by subtree size.
  const sectors = new Map<string, { startDeg: number; endDeg: number }>();
  assignSectorsWeighted(downstream, -90, 90, subtreeSize, sectors);
  assignSectorsWeighted(upstream, 90, 270, subtreeSize, sectors);

  // Now BFS-layout: place each node at the midpoint of its sector at its
  // ring radius, then split its sector among its own children.
  const placeQueue: string[] = [...focusKids];
  while (placeQueue.length > 0) {
    const id = placeQueue.shift()!;
    const node = tree.get(id)!;
    const sector = sectors.get(id);
    if (!sector) continue;
    const midDeg = (sector.startDeg + sector.endDeg) / 2;
    const focusSpacing = clampSpacing(options.spacingFactor);
    const radius =
      (FOCUS_RING_RADIUS +
        (node.depth - 1) * (FOCUS_RING_RADIUS + FOCUS_RING_GROWTH)) *
      focusSpacing;
    const rad = (midDeg * Math.PI) / 180;
    positions[id] = { x: Math.cos(rad) * radius, y: Math.sin(rad) * radius };

    const kids = childrenOf.get(id) ?? [];
    if (kids.length > 0 && node.depth < depth) {
      // Slightly shrink the sector so children stay visibly inside their
      // parent's column. The shrink factor controls how fast subtrees
      // narrow with depth — too aggressive ⇒ overlap; too gentle ⇒ siblings
      // bleed into one another. 0.85 reads well for typical configs.
      const span = sector.endDeg - sector.startDeg;
      const shrink = 0.85;
      const newSpan = span * shrink;
      const center = midDeg;
      const childStart = center - newSpan / 2;
      const childEnd = center + newSpan / 2;
      assignSectorsWeighted(kids, childStart, childEnd, subtreeSize, sectors);
      placeQueue.push(...kids);
    }
  }

  const nodes: Node[] = analyzeNodes.map((n) => {
    const computed = positions[n.id];
    const fallback = hints[n.id] ?? { x: 0, y: 0 };
    const final = overrides[n.id] ?? computed ?? fallback;
    return makeNode(n, final, Boolean(overrides[n.id]));
  });
  const edges = makeEdges(validEdges);
  return { nodes, edges };
}

function assignSectorsWeighted(
  ids: string[],
  startDeg: number,
  endDeg: number,
  subtreeSize: Map<string, number>,
  out: Map<string, { startDeg: number; endDeg: number }>,
): void {
  if (ids.length === 0) return;
  const totalWeight = ids.reduce((s, id) => s + (subtreeSize.get(id) ?? 1), 0);
  const span = endDeg - startDeg;
  let cursor = startDeg;
  for (const id of ids) {
    const w = subtreeSize.get(id) ?? 1;
    const slice = (w / totalWeight) * span;
    out.set(id, { startDeg: cursor, endDeg: cursor + slice });
    cursor += slice;
  }
}

/** Compute a depth-limited neighborhood around a focus node id. Used for the
 *  k-hop focus toggle (spec 74 §Progressive disclosure). */
export function neighborhood(
  focusNodeId: string,
  edges: AnalyzeEdge[],
  depth: number,
): Set<string> {
  const visible = new Set<string>([focusNodeId]);
  let frontier: Set<string> = new Set([focusNodeId]);
  for (let d = 0; d < depth; d++) {
    const nextFrontier = new Set<string>();
    for (const e of edges) {
      if (frontier.has(e.source) && !visible.has(e.target)) nextFrontier.add(e.target);
      if (frontier.has(e.target) && !visible.has(e.source)) nextFrontier.add(e.source);
    }
    nextFrontier.forEach((id) => visible.add(id));
    frontier = nextFrontier;
    if (frontier.size === 0) break;
  }
  return visible;
}
