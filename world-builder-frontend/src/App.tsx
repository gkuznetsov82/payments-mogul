import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Edge, Node } from "@xyflow/react";

import { AssistantPanel } from "./components/AssistantPanel";
import { BatchTray } from "./components/BatchTray";
import { DeleteDialog } from "./components/DeleteDialog";
import { DiagnosticsList } from "./components/DiagnosticsList";
import { DetailsPane, type DetailsTarget } from "./components/DetailsPane";
import { DirtyDialog } from "./components/DirtyDialog";
import { DraftsDialog } from "./components/DraftsDialog";
import { EdgeFilters } from "./components/EdgeFilters";
import { EntityPanel } from "./components/EntityPanel";
import { FieldFocusScope } from "./components/FieldFocusScope";
import { GraphActions } from "./components/GraphActions";
import { GraphCanvas, type GraphCanvasHandle } from "./components/GraphCanvas";
import { KitMenu } from "./components/KitMenu";
import { Modal } from "./components/Modal";
import { OperationForm } from "./components/OperationForm";
import { OperationsMenu } from "./components/OperationsMenu";
import { PipelineScopeControl } from "./components/PipelineScopeControl";
import { PreviewDialog } from "./components/PreviewDialog";
import { SectionNav } from "./components/SectionNav";
import { useEditorSession, type ExportOutcome } from "./hooks/useEditorSession";
import { api } from "./lib/api";
import {
  batchWithChoice,
  continueDeleteFlow,
  resolveDeleteFlow,
  type DeleteFlow,
  type PendingChoice,
} from "./lib/deleteFlow";
import { textsOf } from "./lib/catalogSchema";
import type { OpenSource } from "./lib/editorApi";
import { downloadText, exportFileName } from "./lib/editorFormat";
import type {
  CatalogEntry,
  CompanionFix,
  DirtyChoice,
  DraftListing,
  EditorMode,
  OnReference,
  OperationCall,
  PreviewBody,
  Refusal,
  SaveResult,
} from "./lib/editorTypes";
import {
  diagnosticFieldPath,
  FieldFocusProvider,
  type FieldFocus,
} from "./lib/fieldFocus";
import { elkLayoutGraph, layoutGraph, neighborhood, prunePositions } from "./lib/layout";
import {
  diagnosticBelongsToSection,
  nodeKindsForSection,
} from "./lib/sections";
import { composeAggregateGraph, isSuperNodeId, superNodeId } from "./lib/supernodes";
import {
  classifyEdgeKind,
  sectionForNodeKind,
  PIPELINE_SCOPE_AGGREGATE,
  type AnalysisReport,
  type AnalyzeEdge,
  type AnalyzeNode,
  type Diagnostic,
  type EdgeClass,
  type EdgeKind,
  type GraphView,
  type NormalizationReport,
  type PipelineScope,
  type PipelineView,
  type Section,
  type ValidationReport,
} from "./lib/types";

import "./styles.css";

type Mode = "validate" | "normalize" | "analyze" | null;

type Spacing = "compact" | "normal" | "spacious" | "roomy";

const SPACING_FACTOR: Record<Spacing, number> = {
  compact: 0.7,
  normal: 1.0,
  spacious: 1.5,
  roomy: 2.2,
};

interface RunState {
  validation: ValidationReport | null;
  normalization: NormalizationReport | null;
  analysis: AnalysisReport | null;
  mode: Mode;
  busy: boolean;
  serverError: string | null;
  /** The YAML text the reports are about: what the last run sent. */
  text: string | null;
}

function emptyState(): RunState {
  return {
    validation: null,
    normalization: null,
    analysis: null,
    mode: null,
    busy: false,
    serverError: null,
    text: null,
  };
}

// What the page shows while it has no analysis: no session is open and nothing
// has been run, or the session was closed. These are the same arrays on every
// render. The graph memos and the layout effect below compare their inputs by
// identity, so a new `[]` per render would lay the empty graph out again on
// every render, and the layout pass ends in a state update: a loop.
const NO_NODES: AnalyzeNode[] = [];
const NO_EDGES: AnalyzeEdge[] = [];
const NO_PIPELINE_VIEWS: PipelineView[] = [];

/** The template `New world` opens: the blank `v3_runtime` skeleton (spec 97 §Session API). */
const BLANK_TEMPLATE = "blank_v3";

/** The operation form that is open: a catalog entry and the values it starts from. */
interface FormState {
  entry: CatalogEntry;
  initialValues: Record<string, unknown>;
  /** Remounts the form when the same operation is opened again. */
  nonce: number;
  /** The refusal of the form's last preview, when the form takes it back on
   *  the arguments it names. */
  refusal: Refusal | null;
  /** The place in the batch tray the form was opened from: its result goes
   *  back there. Null for a form that is not a queued operation. */
  traySlot: number | null;
}

/** The reasons of a refused preview that ask the author for an argument of
 *  the same call: the form stays open on those fields, with the candidates
 *  the refusal lists (spec 97 §Editor UI). Every other refusal is shown by
 *  the preview dialog. */
const FORM_REFUSAL_REASONS = new Set(["missing_argument", "missing_money_fact"]);

/** Whether a refusal names arguments of the refused call. */
function namesArguments(refusal: Refusal | null): refusal is Refusal {
  const details = refusal?.details;
  if (!details || typeof details !== "object") return false;
  return (
    (Array.isArray(details.missing) && details.missing.length > 0) ||
    (details.candidates !== null && typeof details.candidates === "object") ||
    (Array.isArray(details.fields) && details.fields.length > 0) ||
    typeof details.argument === "string"
  );
}

/** The operation of a refused batch whose form takes the refusal back: the
 *  refusal asks for an argument (a missing argument or money fact, with the
 *  candidates it lists) of the operation at `refusal.index`. Null when the
 *  refusal is the preview dialog's. */
function refusedSlot(refusal: Refusal | null | undefined, operations: OperationCall[]): number | null {
  if (!refusal || !FORM_REFUSAL_REASONS.has(refusal.reason) || !namesArguments(refusal)) return null;
  const index =
    typeof refusal.index === "number" ? refusal.index : operations.length === 1 ? 0 : null;
  if (index === null || !Number.isInteger(index) || index < 0 || index >= operations.length) return null;
  return index;
}

/** A dirty session was about to be closed: what for, and what to do once it is. */
interface DirtyPrompt {
  reason: string;
  next: (() => void | Promise<void>) | null;
}

/** The confirmed previews at the top of the draft's undo and redo stacks, as
 *  far as the page knows them, and the revision they are known for. */
interface KnownHistory {
  sessionId: string;
  revision: number;
  undo: PreviewBody[];
  redo: PreviewBody[];
}

interface ManualOverrides {
  topology: Record<string, { x: number; y: number }>;
  // Per-scope overrides; keyed by scope (`__aggregate__` or profile_id).
  pipeline: Record<string, Record<string, { x: number; y: number }>>;
}

export default function App() {
  const [yamlText, setYamlText] = useState<string>("");
  const [run, setRun] = useState<RunState>(emptyState());
  const [activeSection, setActiveSection] = useState<Section | null>(null);
  const [search, setSearch] = useState<string>("");
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const [focusedNodeId, setFocusedNodeId] = useState<string | null>(null);
  const [focusedEdgeId, setFocusedEdgeId] = useState<string | null>(null);
  const [focusedDiagIndex, setFocusedDiagIndex] = useState<number | null>(null);
  const [noTargetFallback, setNoTargetFallback] = useState<
    { code: string; reason: string } | null
  >(null);

  const [viewMode, setViewMode] = useState<GraphView>("topology");
  // Pipeline scope: `__aggregate__` (default) or a profile_id. Spec 74
  // §Pipeline scope UX requires this to be explicit and prominent — surfaced
  // via the toolbar PipelineScopeControl component.
  const [pipelineScope, setPipelineScope] = useState<PipelineScope>(PIPELINE_SCOPE_AGGREGATE);
  const [overrides, setOverrides] = useState<ManualOverrides>({
    topology: {},
    pipeline: {},
  });
  const [layoutNonce, setLayoutNonce] = useState(0); // forces re-layout on demand
  const [dragLocked, setDragLocked] = useState(false);
  const [neighborhoodMode, setNeighborhoodMode] = useState(false);
  const [neighborhoodDepth, setNeighborhoodDepth] = useState(2);
  // Spacing knob (spec 74 §Readability): scales node + rank separation so
  // dense graphs can be spread out on demand. Mental-map cache is cleared
  // on change so the new spacing visibly takes effect.
  const [spacing, setSpacing] = useState<Spacing>("normal");

  // Progressive disclosure (spec 74 §Progressive disclosure):
  //   - aggregate scope defaults to a collapsed supernode-per-profile view;
  //     `expandedProfiles` holds the profiles whose internals are visible.
  //   - edge-class filters narrow the visible edges to the relevant class set.
  const [expandedProfiles, setExpandedProfiles] = useState<Set<string>>(new Set());
  const [edgeClassFilter, setEdgeClassFilter] = useState<Set<EdgeClass>>(
    new Set(["structural", "cross_pipeline"]),
  );

  // ------------------------------------------------------------ editor state
  // The editor session of spec 97. While one is open, the graph, the
  // diagnostics, the VALID / INVALID badge and the YAML pane show what the
  // service returned for the session; the page derives no validity itself.
  const editor = useEditorSession();
  const session = editor.session;
  const [editorMode, setEditorMode] = useState<EditorMode>("inspect");
  const [formState, setFormState] = useState<FormState | null>(null);
  const [dirtyPrompt, setDirtyPrompt] = useState<DirtyPrompt | null>(null);
  const [draftsState, setDraftsState] = useState<
    { drafts: DraftListing[] | null; directory: string | null } | null
  >(null);
  const [exportOutcome, setExportOutcome] = useState<ExportOutcome | null>(null);
  const [savedDraft, setSavedDraft] = useState<SaveResult | null>(null);
  const [labelDraft, setLabelDraft] = useState<string>("");
  const formNonceRef = useRef(0);
  // The guided delete the author is in (spec 97 §Delete): the flow last acted
  // on, and the path whose preview has been asked for.
  const [deleteFlow, setDeleteFlow] = useState<DeleteFlow | null>(null);
  const [deletePending, setDeletePending] = useState<PendingChoice | null>(null);
  // The form field the selected diagnostic names (lib/fieldFocus.ts).
  const [fieldFocus, setFieldFocus] = useState<FieldFocus | null>(null);
  const focusNonceRef = useRef(0);
  // The batch tray: operations queued to be previewed together, in order.
  // Some operations are refused unless a companion is in the same batch, and
  // a form previews one operation. `trayPreviewOpen` is true while the open
  // preview is the tray's: confirming it empties the tray, cancelling or a
  // refusal keeps it.
  const [batch, setBatch] = useState<OperationCall[]>([]);
  const [trayPreviewOpen, setTrayPreviewOpen] = useState(false);
  // The tray as last rendered: the answer to a preview of the batch is the
  // tray's only while the tray still is the batch that was sent.
  const batchRef = useRef(batch);
  batchRef.current = batch;
  // The preview that was last confirmed: its graph diff and rebound list say
  // where a renamed node went (read when the revision it made is rendered).
  const confirmedPreviewRef = useRef<PreviewBody | null>(null);
  // What the page knows of the top of the draft's undo and redo stacks: the
  // previews it confirmed itself, newest last, for one revision of one
  // session. An undo or a redo of a batch the page holds the preview of can
  // follow a renamed node to its other id (`stepHistory`). The service does
  // not say which batch an undo took back, so this is trusted only while the
  // revision is the one the page left the draft at; anything else that moved
  // the draft (the assistant, an MCP host, a reopened draft's own history)
  // makes the page know nothing, and then nothing is followed.
  const knownHistoryRef = useRef<KnownHistory | null>(null);

  const graphRef = useRef<GraphCanvasHandle>(null);
  // Mental-map continuity (spec 74 §Mental-map continuity): cache positions
  // by node id so unchanged nodes stay put across scope switches, filter
  // toggles, expand/collapse transitions and confirmed edits. A node the
  // cache does not hold is placed relative to the nodes it does hold, on a
  // spot of its own (lib/layout.ts `placeAmongAnchored`), and only then
  // cached. The radial positions of Focus mode are never cached. The cache
  // holds nodes of the document only: a node that leaves it (an undo, a
  // delete, a rename) loses its position, so an id that comes back is a new
  // node and does not land on whatever was put on its old spot.
  const positionCacheRef = useRef<Record<string, { x: number; y: number }>>({});

  // The viewer of spec 74 shows what Validate / Normalize / Analyze returned
  // for the pasted text; an open session replaces that with its own reports.
  const analysis = session ? session.analysis : run.analysis;
  const validation = session ? session.validation : run.validation;
  const effectiveYaml = session ? session.document.yaml_text : yamlText;
  const topologyNodes = analysis?.graph.nodes ?? NO_NODES;
  const topologyEdges = analysis?.graph.edges ?? NO_EDGES;
  const pipelineViews = analysis?.pipeline_views ?? NO_PIPELINE_VIEWS;
  const pipelineAggregate = analysis?.pipeline_aggregate ?? null;

  const isAggregateScope = pipelineScope === PIPELINE_SCOPE_AGGREGATE;

  // Every node id a view of this analysis can show: the topology graph, the
  // stage nodes of each profile, and the supernode of each profile.
  const knownNodeIds = useMemo(
    () => nodeIdsOfViews(topologyNodes, pipelineViews, pipelineAggregate),
    [topologyNodes, pipelineViews, pipelineAggregate],
  );

  // -------------------------------------------------- active drill-down view
  const activePipelineView = useMemo(() => {
    if (pipelineViews.length === 0) return null;
    if (isAggregateScope) return null;
    return (
      pipelineViews.find((v) => v.profile_id === pipelineScope) ?? pipelineViews[0] ?? null
    );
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
      nodes: activePipelineView?.nodes ?? [],
      edges: activePipelineView?.edges ?? [],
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
  const activeEdges: AnalyzeEdge[] = useMemo(() => {
    return composed.edges.filter((e) =>
      edgeClassFilter.has(classifyEdgeKind(e.kind as EdgeKind)),
    );
  }, [composed.edges, edgeClassFilter]);

  const activeOverrides = useMemo(() => {
    if (viewMode === "topology") return overrides.topology;
    return overrides.pipeline[pipelineScope] ?? {};
  }, [viewMode, overrides, pipelineScope]);

  // -------------------------------------------------- section + search filter
  const sectionKinds = nodeKindsForSection(activeSection);
  const searchLower = search.trim().toLowerCase();
  const visibleNodeIds = useMemo(() => {
    const ids = new Set<string>();
    for (const n of activeNodes) {
      const kindOk =
        viewMode === "pipeline" ||
        sectionKinds === null ||
        sectionKinds.size === 0 ||
        sectionKinds.has(n.kind);
      const searchOk =
        searchLower.length === 0 ||
        n.label.toLowerCase().includes(searchLower) ||
        n.id.toLowerCase().includes(searchLower);
      if (kindOk && searchOk) ids.add(n.id);
    }
    return ids;
  }, [activeNodes, sectionKinds, searchLower, viewMode]);

  // Neighborhood mode: only a depth-N subgraph around the selected node.
  const neighborhoodIds = useMemo(() => {
    if (!neighborhoodMode || !selectedNodeId) return null;
    return neighborhood(selectedNodeId, activeEdges, neighborhoodDepth);
  }, [neighborhoodMode, selectedNodeId, activeEdges, neighborhoodDepth]);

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
  // When focus mode is on AND a node is selected, we route layout through
  // the radial "focus" flavor instead — spec 74 §Layout strategy hybrid:
  // mindmap-style local view that's visibly less tangled than the baseline.
  const focusActive = neighborhoodMode && Boolean(selectedNodeId);

  // In focus mode we restrict the layout *input* to just the depth-N
  // neighborhood. Otherwise the radial cluster sits on top of every
  // non-neighborhood node still rendered at its old TB-tree position
  // (just at 25% opacity), producing the cluttered view the user reported.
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
    viewMode === "topology"
      ? "topology"
      : isAggregateScope
        ? "pipeline_aggregate"
        : "pipeline";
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
    const stale = (pins: Record<string, unknown>) =>
      Object.keys(pins).some((id) => !knownNodeIds.has(id));
    if (!stale(overrides.topology) && !Object.values(overrides.pipeline).some(stale)) return;
    setOverrides((prev) => {
      const pipeline: ManualOverrides["pipeline"] = {};
      for (const [scope, pins] of Object.entries(prev.pipeline)) {
        pipeline[scope] = prunePositions(pins, knownNodeIds);
      }
      return { topology: prunePositions(prev.topology, knownNodeIds), pipeline };
    });
  }, [knownNodeIds, overrides]);

  // The ids the last base layout drew (see the cache update below).
  const shownIdsRef = useRef<ReadonlySet<string>>(new Set());

  const baseLayout = useMemo(() => {
    return layoutGraph(layoutNodes, layoutEdges, {
      flavor,
      overrides: activeOverrides,
      hintPositions: positionCacheRef.current,
      shownBefore: shownIdsRef.current,
      profileBands: pipelineAggregate?.profiles,
      focusNodeId: focusActive ? selectedNodeId : null,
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
    focusActive,
    selectedNodeId,
    neighborhoodDepth,
    spacingFactor,
  ]);

  const [elkOverlay, setElkOverlay] = useState<{ nodes: Node[]; edges: Edge[] } | null>(
    null,
  );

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
      focusNodeId: focusActive ? selectedNodeId : null,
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
        setElkOverlay(next);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    layoutNodes,
    layoutEdges,
    flavor,
    activeOverrides,
    pipelineAggregate?.profiles,
    layoutNonce,
    focusActive,
    selectedNodeId,
    neighborhoodDepth,
    spacingFactor,
  ]);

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

  const laidOut = elkOverlay ?? baseLayout;

  // Fit the view when a draft is opened, when an empty graph gets its first
  // node, and when the author asks for a layout (Auto layout, Reset manual
  // layout): the fit waits for the layout it is for. A confirmed edit
  // otherwise leaves the viewport where it is (mental-map continuity), unless
  // it added a node that is out of view (see the revision effect below).
  const pendingFitRef = useRef(false);
  const lastNodeCountRef = useRef(0);
  const laidOutCount = laidOut.nodes.length;

  // The whole graph was replaced: a new analysis arrived with no session open
  // (the viewer of spec 74), or Expand all / Collapse all was pressed in the
  // aggregate Pipeline view. The viewport of the graph that was shown says
  // nothing about this one, so the view is fitted (see the effect below). An
  // ordinary edit of an open session never asks for this.
  const fitReplacedGraphRef = useRef(false);

  // The viewport the author set. One viewport serves every view, so what is
  // kept is where it was last set by hand (a pan, a zoom, the controls, Fit
  // view, a click that centres a node): in which view, and for which document.
  // A fit the page makes on its own takes the viewport over, so it clears
  // this. The page does not fit a view whose viewport the author set by hand
  // since the document last changed (see the view-switch effect below).
  const viewKey = viewMode === "topology" ? "topology" : `pipeline|${pipelineScope}`;
  const viewerRunRef = useRef<{ analysis: AnalysisReport | null; serial: number }>({
    analysis: null,
    serial: 0,
  });
  if (viewerRunRef.current.analysis !== run.analysis) {
    viewerRunRef.current = { analysis: run.analysis, serial: viewerRunRef.current.serial + 1 };
    // A new analysis with no session open replaces the whole graph.
    if (run.analysis && !session) fitReplacedGraphRef.current = true;
  }
  const documentKey = session
    ? `session|${session.session_id}|${session.revision}`
    : `viewer|${viewerRunRef.current.serial}`;
  const shownViewRef = useRef({ view: viewKey, document: documentKey });
  shownViewRef.current = { view: viewKey, document: documentKey };
  const handViewportRef = useRef<{ view: string; document: string } | null>(null);
  const viewportSetByHand = useCallback(() => {
    handViewportRef.current = { ...shownViewRef.current };
  }, []);
  const viewportIsByHand = useCallback(() => {
    const hand = handViewportRef.current;
    const shown = shownViewRef.current;
    return hand !== null && hand.view === shown.view && hand.document === shown.document;
  }, []);
  /** A fit the page makes on its own. */
  const fitByPage = useCallback(() => {
    handViewportRef.current = null;
    graphRef.current?.fitView();
  }, []);

  useEffect(() => {
    const grewFromEmpty =
      Boolean(session) && lastNodeCountRef.current === 0 && laidOutCount > 0;
    lastNodeCountRef.current = laidOutCount;
    if (laidOutCount === 0) return;
    if (!pendingFitRef.current && !grewFromEmpty) return;
    pendingFitRef.current = false;
    // Twice: once the nodes are measured, and once the ELK pass has landed.
    const timers = [80, 600].map((ms) => setTimeout(fitByPage, ms));
    return () => timers.forEach(clearTimeout);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [laidOutCount, session?.session_id, layoutNonce]);

  // The fit of a replaced graph waits until the layout that is shown is the
  // layout of that graph: the asynchronous pass keeps showing the earlier
  // graph until it lands. Its timers are not tied to the node count, which
  // changes when the pass lands; a later fit of this kind replaces them.
  const replacedFitTimersRef = useRef<ReturnType<typeof setTimeout>[]>([]);
  useEffect(() => () => replacedFitTimersRef.current.forEach(clearTimeout), []);
  useEffect(() => {
    if (!fitReplacedGraphRef.current) return;
    if (layoutNodes.length === 0) {
      // Nothing to show, so nothing to fit.
      fitReplacedGraphRef.current = false;
      return;
    }
    const shown = new Set(laidOut.nodes.map((n) => n.id));
    if (shown.size !== layoutNodes.length || !layoutNodes.every((n) => shown.has(n.id))) return;
    fitReplacedGraphRef.current = false;
    replacedFitTimersRef.current.forEach(clearTimeout);
    // Twice, as above: once the nodes are measured, and once more after it.
    replacedFitTimersRef.current = [80, 600].map((ms) => setTimeout(fitByPage, ms));
  }, [laidOut, layoutNodes, fitByPage]);

  // After a confirmed batch, an undo, a redo or a refresh the page shows
  // another revision of the draft, and the selection must name a node that is
  // still there. A renamed node is followed to its new id when the confirmed
  // preview says where it went; any other selection of a node that is gone is
  // cleared (an undo or a redo of a rename the page confirmed selects the
  // node under its other id afterwards: `stepHistory`). This is settled while
  // rendering the new revision (React renders
  // again at once with the new selection), so the details pane never asks
  // for, or describes, an entity the draft no longer has.
  const [reconciled, setReconciled] = useState<{ sessionId: string; revision: number } | null>(
    null,
  );
  if (
    session &&
    (reconciled?.sessionId !== session.session_id || reconciled.revision !== session.revision)
  ) {
    setReconciled({ sessionId: session.session_id, revision: session.revision });
    if (
      reconciled?.sessionId === session.session_id &&
      selectedNodeId &&
      !knownNodeIds.has(selectedNodeId)
    ) {
      const applied = confirmedPreviewRef.current;
      const followed =
        applied && applied.preview_id === session.applied_preview_id
          ? renamedNodeId(selectedNodeId, applied, knownNodeIds)
          : null;
      setSelectedNodeId(followed);
      if (focusedNodeId === selectedNodeId) setFocusedNodeId(followed);
      setFieldFocus(null);
    }
  }

  // A node a new revision added to the view must be in sight: the view is
  // fitted when one is outside the graph pane, and otherwise left where it is.
  const graphPaneRef = useRef<HTMLElement>(null);
  const shownRef = useRef<{ view: string; revision: number; ids: Set<string> } | null>(null);
  useEffect(() => {
    const before = shownRef.current;
    const ids = new Set(activeNodes.map((n) => n.id));
    const view = `${session?.session_id ?? ""}|${viewMode}|${pipelineScope}`;
    shownRef.current = { view, revision: session?.revision ?? -1, ids };
    if (!session || !before || before.view !== view || before.revision === session.revision) {
      return;
    }
    const added = [...ids].filter((id) => !before.ids.has(id));
    if (added.length === 0) return;
    const fitIfOutOfView = () => {
      if (anyNodeOutOfPane(graphPaneRef.current, new Set(added))) fitByPage();
    };
    // Twice, as for the fit above: the new nodes are drawn once measured.
    const timers = [120, 700].map((ms) => setTimeout(fitIfOutOfView, ms));
    return () => timers.forEach(clearTimeout);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeNodes]);

  // The author's own moves of the viewport, read from the graph pane: a wheel
  // turn (zoom or pan), a drag that does not start on a node (pan, pinch, the
  // minimap), a double click (zoom), the controls of the canvas, and a click
  // on a node, which centres the view on it. Listened to in the capture
  // phase: the canvas stops some of these events before they bubble.
  useEffect(() => {
    const pane = graphPaneRef.current;
    if (!pane) return;
    const within = (target: EventTarget | null, selector: string) =>
      target instanceof Element && target.closest(selector) !== null;
    let press: { x: number; y: number } | null = null;
    const onWheel = (e: Event) => {
      if (within(e.target, ".react-flow")) viewportSetByHand();
    };
    const onPointerDown = (e: PointerEvent) => {
      // A drag that starts on a node moves the node, not the viewport.
      press =
        within(e.target, ".react-flow") && !within(e.target, ".react-flow__node")
          ? { x: e.clientX, y: e.clientY }
          : null;
    };
    const onPointerMove = (e: PointerEvent) => {
      if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 2) viewportSetByHand();
    };
    const onPointerEnd = () => {
      press = null;
    };
    const onClick = (e: Event) => {
      if (within(e.target, ".react-flow__controls") || within(e.target, ".react-flow__node")) {
        viewportSetByHand();
      }
    };
    const onDoubleClick = (e: Event) => {
      if (within(e.target, ".react-flow") && !within(e.target, ".react-flow__node")) {
        viewportSetByHand();
      }
    };
    pane.addEventListener("wheel", onWheel, { capture: true, passive: true });
    pane.addEventListener("pointerdown", onPointerDown, true);
    pane.addEventListener("click", onClick, true);
    pane.addEventListener("dblclick", onDoubleClick, true);
    window.addEventListener("pointermove", onPointerMove, true);
    window.addEventListener("pointerup", onPointerEnd, true);
    window.addEventListener("pointercancel", onPointerEnd, true);
    return () => {
      pane.removeEventListener("wheel", onWheel, true);
      pane.removeEventListener("pointerdown", onPointerDown, true);
      pane.removeEventListener("click", onClick, true);
      pane.removeEventListener("dblclick", onDoubleClick, true);
      window.removeEventListener("pointermove", onPointerMove, true);
      window.removeEventListener("pointerup", onPointerEnd, true);
      window.removeEventListener("pointercancel", onPointerEnd, true);
    };
  }, [viewportSetByHand]);

  // A view the author switches to must show its nodes. The effect above fits
  // only the view that was open when the document changed; a node added while
  // the Pipeline view was open may lie outside the pane of the Topology view,
  // and the other way round. So on a switch of view or pipeline scope the
  // view is fitted when a node of it is outside the pane. It is left alone
  // when the author set the viewport by hand in that view since the document
  // last changed, and when the switch came with a node to show (a diagnostic,
  // a cross-pipeline edge): the view is centred on that node then.
  const lastViewRef = useRef<string | null>(null);
  useEffect(() => {
    const previous = lastViewRef.current;
    lastViewRef.current = viewKey;
    if (previous === null || previous === viewKey) return;
    if (focusedNodeId) return;
    const fitIfOutOfView = () => {
      // Read when the timer fires: the author may have moved the viewport since.
      if (viewportIsByHand()) return;
      if (anyNodeOutOfPane(graphPaneRef.current, null)) fitByPage();
    };
    // Twice, as above: once the nodes of the view are drawn, and once the
    // layout pass has landed.
    const timers = [120, 700].map((ms) => setTimeout(fitIfOutOfView, ms));
    return () => timers.forEach(clearTimeout);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewKey]);

  // -------------------------------------------------- diagnostics source
  // Live after every confirm, undo and redo: they are the session state's.
  const allDiagnostics = useMemo(
    () => collectDiagnostics(analysis, validation, Boolean(session)),
    [analysis, validation, session],
  );

  // -------------------------------------------------- counts for nav
  const sectionCounts = useMemo(() => {
    const counts: Record<string, { nodes: number; diagnostics: number }> = {};
    for (const n of topologyNodes) {
      const sec = sectionForNodeKind(n.kind);
      if (!sec) continue;
      counts[sec] = counts[sec] ?? { nodes: 0, diagnostics: 0 };
      counts[sec].nodes += 1;
    }
    for (const d of allDiagnostics) {
      const sec = d.section;
      if (!sec) continue;
      counts[sec] = counts[sec] ?? { nodes: 0, diagnostics: 0 };
      counts[sec].diagnostics += 1;
    }
    return counts as Partial<
      Record<Section, { nodes: number; diagnostics: number }>
    >;
  }, [topologyNodes, allDiagnostics]);

  const totals = {
    nodes: topologyNodes.length,
    diagnostics: allDiagnostics.length,
  };

  // -------------------------------------------------- diagnostics filtered
  const diagnostics = useMemo(() => {
    return allDiagnostics.filter((d) => diagnosticBelongsToSection(d, activeSection));
  }, [allDiagnostics, activeSection]);

  // -------------------------------------------------- details target
  const detailsTarget: DetailsTarget = useMemo(() => {
    if (selectedNodeId) {
      const node = activeNodes.find((n) => n.id === selectedNodeId);
      if (node) return { kind: "node", node };
    }
    if (selectedEdgeId) {
      const idx = parseSyntheticEdgeIndex(selectedEdgeId);
      if (idx !== null && idx < activeEdges.length) {
        return { kind: "edge", edge: activeEdges[idx] };
      }
    }
    return null;
  }, [selectedNodeId, selectedEdgeId, activeNodes, activeEdges]);

  // -------------------------------------------------- drag persistence
  const handleNodeMoved = useCallback(
    (id: string, position: { x: number; y: number }) => {
      setOverrides((prev) => {
        if (viewMode === "topology") {
          return { ...prev, topology: { ...prev.topology, [id]: position } };
        }
        const prevPipeline = prev.pipeline[pipelineScope] ?? {};
        return {
          ...prev,
          pipeline: {
            ...prev.pipeline,
            [pipelineScope]: { ...prevPipeline, [id]: position },
          },
        };
      });
    },
    [viewMode, pipelineScope],
  );

  function resetManualLayout() {
    if (viewMode === "topology") {
      setOverrides((prev) => ({ ...prev, topology: {} }));
    } else {
      setOverrides((prev) => {
        const next = { ...prev.pipeline };
        delete next[pipelineScope];
        return { ...prev, pipeline: next };
      });
    }
    // Mental-map cache must also clear or reset becomes a no-op visually.
    positionCacheRef.current = {};
    pendingFitRef.current = true;
    setLayoutNonce((n) => n + 1);
  }

  function handleSpacingChange(next: Spacing) {
    setSpacing(next);
    // Spacing change is a deliberate reflow — cached positions would
    // override the new spacing if we kept them, so we clear them and bump
    // the layout nonce to trigger a fresh layout pass.
    positionCacheRef.current = {};
    setLayoutNonce((n) => n + 1);
  }

  function reapplyAutoLayout() {
    // Lay out every node of the current view again: the cached positions of
    // its nodes are dropped, so the result is the layout a newly opened
    // document gets. Nodes the author dragged stay pinned (Reset manual
    // layout releases those).
    for (const n of activeNodes) delete positionCacheRef.current[n.id];
    pendingFitRef.current = true;
    setLayoutNonce((n) => n + 1);
  }

  function toggleProfileExpand(profileId: string) {
    setExpandedProfiles((prev) => {
      const next = new Set(prev);
      if (next.has(profileId)) next.delete(profileId);
      else next.add(profileId);
      return next;
    });
  }

  function expandAllProfiles() {
    const all = new Set<string>(pipelineViews.map((v) => v.profile_id));
    // Every supernode gives way to its stage nodes: another graph, fitted.
    fitReplacedGraphRef.current = true;
    setExpandedProfiles(all);
  }

  function collapseAllProfiles() {
    fitReplacedGraphRef.current = true;
    setExpandedProfiles(new Set());
  }

  // -------------------------------------------------- diagnostic click
  function handleDiagnosticClick(diag: Diagnostic, index: number) {
    setFocusedDiagIndex(index);

    // Switch view if hinted. A node of the topology graph is shown there
    // also when the diagnostic names no view.
    const targetView: GraphView | null =
      diag.graph_view ??
      (diag.node_id && topologyNodes.some((n) => n.id === diag.node_id) ? "topology" : null);
    if (targetView && targetView !== viewMode) {
      setViewMode(targetView);
    }

    // Edge target hint takes precedence when both are present, since edges
    // are more specific.
    if (diag.edge_id) {
      setNoTargetFallback(null);
      setFocusedEdgeId(diag.edge_id);
      setSelectedEdgeId(diag.edge_id);
      setSelectedNodeId(null);
      return;
    }
    if (diag.node_id) {
      setNoTargetFallback(null);
      // Auto-expand the containing profile if the target stage node sits
      // behind a collapsed supernode in aggregate scope. We queue this
      // via the state setter so it works even when handleDiagnosticClick
      // also flipped viewMode in the same React tick (spec 74 §Diagnostic
      // routing × §Progressive disclosure).
      const stageMatch = /^pv:([^:]+):/.exec(diag.node_id);
      if (stageMatch) {
        const profileId = stageMatch[1];
        setExpandedProfiles((prev) => {
          if (prev.has(profileId)) return prev;
          const next = new Set(prev);
          next.add(profileId);
          return next;
        });
      }
      navigateToNode(diag.node_id, null);
      // In Edit the location is also the form field to open: the node is
      // selected, so the entity pane shows its form, and the field is the
      // one whose `data-path` is the diagnostic's `field_path` (the path as
      // the pane writes it), or its `path` when it carries no field path
      // (spec 97 §Editor UI).
      focusNonceRef.current += 1;
      setFieldFocus({
        nodeId: diag.node_id,
        path: diagnosticFieldPath(diag),
        code: diag.code,
        nonce: focusNonceRef.current,
      });
      return;
    }
    setFieldFocus(null);
    setNoTargetFallback({
      code: diag.code,
      reason:
        "This diagnostic has no graph target — its source field is not visualised on the topology graph.",
    });
    setFocusedNodeId(null);
    setFocusedEdgeId(null);
  }

  function handleSectionSelect(section: Section | null) {
    setActiveSection(section);
    setFocusedNodeId(null);
    setNoTargetFallback(null);
  }

  function handleViewModeChange(next: GraphView) {
    setViewMode(next);
    setSelectedNodeId(null);
    setSelectedEdgeId(null);
    setFocusedNodeId(null);
    setFocusedEdgeId(null);
    setNoTargetFallback(null);
  }

  function handleScopeChange(next: PipelineScope) {
    setPipelineScope(next);
    setSelectedNodeId(null);
    setSelectedEdgeId(null);
    setFocusedNodeId(null);
    setFocusedEdgeId(null);
    setNoTargetFallback(null);
  }

  /** Resolve a target node id against the current view; if not present, flip
   *  to the right scope (or aggregate as a safe fallback) so the navigation
   *  is honored even when the user is in a per-profile drill-down. */
  const navigateToNode = useCallback(
    (targetNodeId: string, targetProfileId?: string | null) => {
      // Stage nodes embed `pv:<profile_id>:` in the id. If the user is in
      // pipeline view but the target sits in a profile that's currently
      // collapsed (aggregate scope) or in a different per-profile scope,
      // we have to flip scope and/or auto-expand the containing profile so
      // the node becomes visible.
      const stageProfile = (() => {
        const m = /^pv:([^:]+):/.exec(targetNodeId);
        return m ? m[1] : null;
      })();
      const containingProfile = targetProfileId ?? stageProfile;
      if (viewMode === "pipeline") {
        const inCurrent = activeNodes.some((n) => n.id === targetNodeId);
        if (!inCurrent) {
          if (isAggregateScope) {
            // Stay in aggregate but auto-expand the containing profile so
            // the supernode unwraps to reveal the target.
            if (containingProfile) {
              setExpandedProfiles((prev) => {
                if (prev.has(containingProfile)) return prev;
                const next = new Set(prev);
                next.add(containingProfile);
                return next;
              });
            }
          } else if (containingProfile) {
            setPipelineScope(containingProfile);
          } else {
            setPipelineScope(PIPELINE_SCOPE_AGGREGATE);
          }
        }
      }
      setSelectedNodeId(targetNodeId);
      setFocusedNodeId(targetNodeId);
      setSelectedEdgeId(null);
      setFocusedEdgeId(null);
      // Defer focus call by one tick: when the scope changes or a profile
      // is just expanded, the new node only registers on the next render.
      setTimeout(() => graphRef.current?.focusNode(targetNodeId), 0);
    },
    [viewMode, activeNodes, isAggregateScope],
  );

  // -------------------------------------------------- run handlers
  async function runOp(op: Mode) {
    const yamlText = effectiveYaml;
    if (!yamlText.trim()) {
      setRun((r) => ({ ...r, serverError: "No YAML to send" }));
      return;
    }
    setRun((r) => ({ ...r, busy: true, mode: op, serverError: null }));
    try {
      const next = { ...run, busy: false, mode: op, serverError: null, text: yamlText };
      next.analysis = await api.analyze(yamlText);
      if (op === "validate") {
        next.validation = await api.validate(yamlText);
      } else if (op === "normalize") {
        next.normalization = await api.normalize(yamlText);
      }
      setRun(next);
      // Pipeline scope defaults to aggregate (spec 74 §Pipeline scope UX);
      // we never auto-switch to a single profile.
    } catch (exc) {
      setRun((r) => ({
        ...r,
        busy: false,
        serverError: exc instanceof Error ? exc.message : String(exc),
      }));
    }
  }

  async function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    // Loading a file opens it as a draft (spec 97 §Document model). The text
    // also stays in the YAML pane, so the viewer flow of spec 74 works on it
    // whether or not the session opens.
    await closeSessionThen(`Loading ${file.name} replaces it.`, async () => {
      setYamlText(text);
      await openSource({ yaml_text: text, label: file.name }, text);
    });
  }

  // -------------------------------------------------- editor session handlers
  function resetGraphState() {
    setSelectedNodeId(null);
    setSelectedEdgeId(null);
    setFocusedNodeId(null);
    setFocusedEdgeId(null);
    setFocusedDiagIndex(null);
    setNoTargetFallback(null);
    setFieldFocus(null);
    setActiveSection(null);
    setPipelineScope(PIPELINE_SCOPE_AGGREGATE);
    setExpandedProfiles(new Set());
    setOverrides({ topology: {}, pipeline: {} });
    positionCacheRef.current = {};
    setLayoutNonce((n) => n + 1);
  }

  /** Open a draft. A session that is already open must be closed first
   *  (`closeSessionThen`), so nothing is discarded without asking. */
  async function openSource(source: OpenSource, fallbackText?: string) {
    const state = await editor.open(source);
    if (state) {
      pendingFitRef.current = true;
      resetGraphState();
      setYamlText(state.document.yaml_text);
    } else if (fallbackText !== undefined) {
      setYamlText(fallbackText);
    }
    return state;
  }

  /** Close the open session, asking save / discard / cancel while it is dirty,
   *  then run `next`. With no session `next` runs at once. */
  async function closeSessionThen(reason: string, next: DirtyPrompt["next"]) {
    const open = editor.session;
    if (!open) {
      await next?.();
      return;
    }
    const outcome = await editor.close();
    if (outcome.needsChoice) {
      setDirtyPrompt({ reason, next });
      return;
    }
    if (outcome.closed) {
      afterSessionClosed(open.document.yaml_text);
      await next?.();
    }
  }

  function afterSessionClosed(lastText: string) {
    // The text stays in the YAML pane, so the viewer can still work on it.
    setYamlText(lastText);
    setFormState(null);
    setExportOutcome(null);
    setSavedDraft(null);
  }

  async function handleDirtyChoice(choice: DirtyChoice) {
    const prompt = dirtyPrompt;
    const open = editor.session;
    if (choice === "cancel" || !open) {
      // Cancel leaves the session open and drops what was about to happen.
      setDirtyPrompt(null);
      return;
    }
    const outcome = await editor.close(choice);
    if (!outcome.closed) return;
    setDirtyPrompt(null);
    afterSessionClosed(open.document.yaml_text);
    await prompt?.next?.();
  }

  function handleNewWorld() {
    void closeSessionThen("A new world replaces it.", async () => {
      await openSource({ template: BLANK_TEMPLATE });
    });
  }

  function handleOpenTemplate(template: string) {
    if (!template) return;
    void closeSessionThen(`Opening ${template} replaces it.`, async () => {
      await openSource({ template });
    });
  }

  function handleOpenText() {
    const text = yamlText;
    if (session || !text.trim()) return;
    void openSource({ yaml_text: text });
  }

  async function handleSaveDraft() {
    if (!session) return;
    const label = labelDraft.trim();
    const saved = await editor.saveDraft(label && label !== session.label ? label : undefined);
    setSavedDraft(saved);
    setExportOutcome(null);
  }

  async function handleReopenDraft() {
    setDraftsState({ drafts: null, directory: null });
    const listing = await editor.listDrafts();
    setDraftsState(
      listing ? { drafts: listing.drafts, directory: listing.directory } : null,
    );
  }

  function handleChooseDraft(draftId: string) {
    setDraftsState(null);
    void closeSessionThen("Reopening a draft replaces it.", async () => {
      await openSource({ draft_id: draftId });
    });
  }

  async function handleExport() {
    if (!session) return;
    const label = session.label;
    const outcome = await editor.exportYaml();
    setSavedDraft(null);
    setExportOutcome(outcome);
    if (outcome?.ok) downloadText(exportFileName(label), outcome.result.normalized_yaml);
  }

  function handleCloseSession() {
    void closeSessionThen("", null);
  }

  /** Open the form for one operation of the catalog (the generic path every
   *  graph action, kit and entity form goes through). */
  const openOperation = useCallback(
    (
      op: string,
      args?: Record<string, unknown>,
      refusal?: Refusal | null,
      traySlot?: number | null,
    ) => {
      const catalog = editor.catalog;
      const entry = catalog
        ? [...catalog.operations, ...catalog.kits].find((e) => e.name === op)
        : undefined;
      if (!entry) return;
      formNonceRef.current += 1;
      setFormState({
        entry,
        initialValues: args ?? {},
        nonce: formNonceRef.current,
        refusal: refusal ?? null,
        traySlot: traySlot ?? null,
      });
    },
    [editor.catalog],
  );

  /** Preview a batch. The preview dialog opens on the result or the refusal;
   *  the session document is unchanged until Confirm. */
  async function previewOperations(operations: OperationCall[]) {
    setTrayPreviewOpen(false);
    const result = await editor.preview(operations);
    if (result) setFormState(null);
  }

  /** Preview the operation of the open form. A proposal opens in the preview
   *  dialog and the form closes. A refusal that asks for an argument of the
   *  call (a missing argument or money fact, with the candidates it lists)
   *  goes back to the form, which stays open on those fields with what the
   *  author typed. Any other refusal is the preview dialog's. */
  async function previewFromForm(call: OperationCall) {
    setTrayPreviewOpen(false);
    const result = await editor.preview([call], {
      holdRefusal: (refused) => refusedSlot(refused.refusal, [call]) !== null,
    });
    if (!result) return;
    if (result.kind === "refused" && refusedSlot(result.refusal, [call]) !== null) {
      const refusal = result.refusal;
      setFormState((open) => (open && open.entry.name === call.op ? { ...open, refusal } : open));
      return;
    }
    setFormState(null);
  }

  /** The place of a refused batch whose form can take the refusal back: the
   *  operation there is one the catalog has a form for. */
  function formSlotOf(refusal: Refusal | null | undefined, operations: OperationCall[]): number | null {
    const slot = refusedSlot(refusal, operations);
    if (slot === null) return null;
    const known = editor.catalog
      ? [...editor.catalog.operations, ...editor.catalog.kits].some((e) => e.name === operations[slot].op)
      : false;
    return known ? slot : null;
  }

  /** Preview the queued operations as one batch, in the order of the tray.
   *  A proposal, and any refusal about the batch as a whole, opens in the
   *  preview dialog. A refusal that asks for an argument of one queued
   *  operation (a missing argument or money fact, with the candidates that
   *  exist at that point of the batch) opens that operation's form on the
   *  fields it names; the form writes the answer back into the same place of
   *  the tray (spec 97 §Editor UI, §Fitting kits to existing routes). */
  async function previewBatch(operations: OperationCall[] = batch) {
    if (operations.length === 0) return;
    // A place of the batch that was sent is a place of the tray only while
    // the tray is still that batch. When it changed meanwhile, the answer is
    // shown as the preview of the batch that was sent, and is not the tray's:
    // no form is opened on a place of it, and confirming does not empty it.
    const answered: { slot: number | null; tray: boolean } = { slot: null, tray: true };
    const result = await editor.preview(operations, {
      holdRefusal: (refused) => {
        answered.tray = batchRef.current === operations;
        answered.slot = answered.tray ? formSlotOf(refused.refusal, operations) : null;
        return answered.slot !== null;
      },
    });
    if (!result) return;
    if (result.kind !== "refused") answered.tray = batchRef.current === operations;
    const slot = answered.slot;
    if (result.kind === "refused" && slot !== null) {
      const call = operations[slot];
      const refusal = result.refusal;
      setTrayPreviewOpen(false);
      if (formState && formState.traySlot === slot && formState.entry.name === call.op) {
        // The form the batch was previewed from stays open with what was typed.
        setFormState((open) => (open && open.traySlot === slot ? { ...open, refusal } : open));
      } else {
        openOperation(call.op, call.args ?? {}, refusal, slot);
      }
      return;
    }
    setFormState(null);
    setTrayPreviewOpen(answered.tray);
  }

  /** The form of a queued operation was submitted: its result replaces the
   *  operation in the tray. */
  function writeTraySlot(slot: number, call: OperationCall): OperationCall[] {
    const next = batch.map((queued, i) => (i === slot ? call : queued));
    batchRef.current = next;
    setBatch(next);
    return next;
  }

  /** A preview the page did not ask for (a proposal of the assistant) is
   *  shown in the preview dialog. It never replaces or covers what the
   *  author has open: while a preview, an operation form, the drafts list or
   *  the unsaved-changes question is open, the proposal stays pending in the
   *  session, and the page lists it among the batches that wait (the session
   *  is read again after every exchange with the assistant). A proposal is
   *  never the tray's preview. */
  function showProposal(body: PreviewBody) {
    if (formState !== null || draftsState !== null || dirtyPrompt !== null) return;
    if (editor.showPreview(body)) setTrayPreviewOpen(false);
  }

  /** Open a batch that waits for the author (the list of pending previews).
   *  It is not the tray's preview. */
  async function openPending(previewId: string) {
    setTrayPreviewOpen(false);
    await editor.openPendingPreview(previewId);
  }

  /** Confirm the open preview. The tray empties when the preview was its own. */
  async function confirmPreview() {
    const open = editor.currentPreview;
    confirmedPreviewRef.current = open?.kind === "proposed" ? open.body : null;
    const fromTray = trayPreviewOpen;
    const body = confirmedPreviewRef.current;
    const state = await editor.apply();
    if (!state) return;
    // The batch is now the top of the undo stack, and nothing can be redone.
    // What the page knew below it still holds when the preview was made on
    // the revision the page knew (a stale preview is refused by the service).
    const known = knownHistoryRef.current;
    const below =
      known && body && known.sessionId === state.session_id && known.revision === body.base_revision
        ? known.undo
        : [];
    knownHistoryRef.current =
      body && state.applied_preview_id === body.preview_id
        ? { sessionId: state.session_id, revision: state.revision, undo: [...below, body], redo: [] }
        : null;
    setTrayPreviewOpen(false);
    if (fromTray) setBatch([]);
  }

  /** Undo or redo the last batch. When the selected node is gone afterwards
   *  and the batch was a rename of it, the selection follows the node to its
   *  other id. That is done only for a batch the page holds the confirmed
   *  preview of (`knownHistoryRef`); otherwise the selection of a node that
   *  is gone is cleared, as for any other revision (see `reconciled`). */
  async function stepHistory(direction: "undo" | "redo") {
    const before = editor.session;
    if (!before) return;
    const selected = selectedNodeId;
    const focused = focusedNodeId;
    const known = knownHistoryRef.current;
    const usable =
      known !== null &&
      known.sessionId === before.session_id &&
      known.revision === before.revision;
    const stack = usable ? (direction === "undo" ? known.undo : known.redo) : [];
    const body = stack.length > 0 ? stack[stack.length - 1] : null;
    const state = direction === "undo" ? await editor.undo() : await editor.redo();
    if (!state) return;
    // One step of this page and nothing else moved the draft: the service
    // counts one revision for it.
    if (
      !known ||
      !body ||
      state.session_id !== before.session_id ||
      state.revision !== before.revision + 1
    ) {
      knownHistoryRef.current = null;
      return;
    }
    knownHistoryRef.current =
      direction === "undo"
        ? { ...known, revision: state.revision, undo: known.undo.slice(0, -1), redo: [...known.redo, body] }
        : { ...known, revision: state.revision, undo: [...known.undo, body], redo: known.redo.slice(0, -1) };
    if (!selected) return;
    const present = nodeIdsOfViews(
      state.analysis.graph.nodes,
      state.analysis.pipeline_views ?? NO_PIPELINE_VIEWS,
      state.analysis.pipeline_aggregate ?? null,
    );
    if (present.has(selected)) return;
    const other =
      direction === "undo"
        ? nodeIdBeforeRename(selected, body, present)
        : renamedNodeId(selected, body, present);
    if (!other) return;
    // The render of the new revision may already have cleared the selection;
    // a selection the author made meanwhile is left alone.
    const follow = (current: string | null) =>
      current === null || current === selected ? other : current;
    setSelectedNodeId(follow);
    if (focused === selected) setFocusedNodeId(follow);
  }

  /** Close the preview dialog. Nothing is applied; the tray keeps its batch. */
  function cancelPreview() {
    setTrayPreviewOpen(false);
    editor.cancelPreview();
  }

  /** The author accepted a companion fix of the open preview (spec 97
   *  §Companion fixes): preview the same batch with the fix's operations
   *  added. The new preview replaces the open one, so Confirm applies the
   *  batch and the fix as one batch. When the batch is the tray's, the tray
   *  takes the fix too: it stays the batch the dialog shows, and Cancel
   *  keeps what the author accepted. */
  async function acceptCompanionFix(fix: CompanionFix) {
    const fromTray = trayPreviewOpen;
    const next = await editor.acceptCompanionFix(fix);
    if (next && fromTray) setBatch(next.operations);
  }

  /** A refusal named a companion operation: queue what was refused (the tray
   *  already holds it when the preview was the tray's) and open the
   *  companion's form, whose "Add to batch" puts it in the same batch. When
   *  the refusal says what the companion must write (`details.expected`), the
   *  form starts from those of its values that are arguments of the companion. */
  function addCompanionToBatch(companion: string) {
    const open = editor.currentPreview;
    if (!open || open.kind !== "refused") return;
    if (!trayPreviewOpen) setBatch((queued) => [...queued, ...open.operations]);
    const entry = editor.catalog
      ? [...editor.catalog.operations, ...editor.catalog.kits].find((e) => e.name === companion)
      : undefined;
    const expected = open.refusal?.details?.expected;
    const args: Record<string, unknown> = {};
    if (entry && expected !== null && typeof expected === "object" && !Array.isArray(expected)) {
      for (const [name, value] of Object.entries(expected as Record<string, unknown>)) {
        if (name in entry.arguments.properties) args[name] = value;
      }
    }
    cancelPreview();
    openOperation(companion, args);
  }

  function handleEditArguments() {
    const open = editor.currentPreview;
    if (!open || open.operations.length !== 1) return;
    const call = open.operations[0];
    // A refusal that names arguments of the call goes with it: the form marks
    // those fields and says what was refused.
    const refusal = open.kind === "refused" && namesArguments(open.refusal) ? open.refusal : null;
    // The one operation of the tray is edited in its place of the tray.
    const slot = trayPreviewOpen && batch.length === 1 ? 0 : null;
    cancelPreview();
    openOperation(call.op, call.args ?? {}, refusal, slot);
  }

  /** A delete was refused while references remain, and the author chose how
   *  to settle them: preview the same batch with that path (spec 97 §Delete).
   *  Nothing is deleted here. A proposed batch opens in the preview dialog and
   *  waits for Confirm; a refusal keeps the delete dialog open on it. */
  async function handleDeleteChoice(onReference: OnReference, rebindMap?: Record<string, unknown>) {
    const flow = activeDeleteFlow;
    if (!flow) return;
    const pending: PendingChoice = {
      operations: batchWithChoice(flow, onReference, rebindMap),
      onReference,
      rebindMap: rebindMap ?? null,
    };
    setDeleteFlow(flow);
    setDeletePending(pending);
    const result = await editor.preview(pending.operations);
    setDeleteFlow(continueDeleteFlow(flow, pending, result));
    setDeletePending(null);
  }

  function downloadNormalized() {
    const norm = run.normalization?.normalized_yaml;
    if (!norm) return;
    const blob = new Blob([norm], { type: "text/yaml" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "world-config.normalized.yaml";
    a.click();
    URL.revokeObjectURL(url);
  }

  // The queued batch belongs to the draft it was made for.
  useEffect(() => {
    setBatch([]);
    setTrayPreviewOpen(false);
  }, [session?.session_id]);

  // The label field follows the session; Save draft sends it when it differs.
  useEffect(() => {
    setLabelDraft(session?.label ?? "");
  }, [session?.session_id, session?.label]);

  // A viewer run and an export result describe one document; they are stale
  // once the session document changes.
  useEffect(() => {
    setRun(emptyState());
    setExportOutcome(null);
  }, [session?.session_id, session?.revision]);

  // The browser's own prompt when the page is left with unsaved changes.
  const sessionDirty = Boolean(session?.dirty);
  useEffect(() => {
    if (!sessionDirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [sessionDirty]);

  // The assistant or an MCP host may have changed the draft while the page
  // was in the background.
  const sessionId = session?.session_id ?? null;
  const refreshSession = editor.refresh;
  useEffect(() => {
    if (!sessionId) return;
    const onFocus = () => void refreshSession();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [sessionId, refreshSession]);

  // Proposals of the assistant or an MCP host that wait for the user.
  const waitingPreviews = (session?.pending_previews ?? []).filter(
    (p) => p.origin !== "ui" && p.base_revision === session?.revision,
  );

  const hardErrorCount = session ? session.validation.errors.length : 0;
  const currentPreview = editor.currentPreview;
  // The guided delete the page is in: a refused delete that still has
  // references, and every later refusal of a path the author chose for it.
  const activeDeleteFlow = useMemo(
    () => resolveDeleteFlow(deleteFlow, deletePending, currentPreview, editor.catalog),
    [deleteFlow, deletePending, currentPreview, editor.catalog],
  );
  // A diagnostic's field is open only in Edit, and only while its node is
  // the one selected.
  const activeFieldFocus =
    editorMode === "edit" && fieldFocus && fieldFocus.nodeId === selectedNodeId
      ? fieldFocus
      : null;
  const canEditArguments =
    currentPreview !== null &&
    currentPreview.operations.length === 1 &&
    (currentPreview.kind === "refused" || currentPreview.body.origin === "ui") &&
    Boolean(
      editor.catalog &&
        [...editor.catalog.operations, ...editor.catalog.kits].some(
          (e) => e.name === currentPreview.operations[0].op,
        ),
    );

  // The ids the other queued operations name: an unused id a form offers is
  // none of them, or the batch would be refused for an id used twice.
  const formSlot = formState?.traySlot ?? null;
  const reservedIds = useMemo(() => {
    const ids = new Set<string>();
    batch.forEach((call, index) => {
      if (index !== formSlot) textsOf(call.args ?? {}, ids);
    });
    return ids;
  }, [batch, formSlot]);

  const catalogNames = useMemo(
    () =>
      new Set(
        editor.catalog
          ? [...editor.catalog.operations, ...editor.catalog.kits].map((e) => e.name)
          : [],
      ),
    [editor.catalog],
  );

  const validBadge = renderValidBadge(session ? session.validation : null, run, yamlText);

  return (
    <div className="wb-app" data-testid="wb-app" data-view-mode={viewMode}>
      <header className="wb-header">
        <h1>WORLD BUILDER · v0.5_editor</h1>
        <span className="wb-meta">
          {run.busy || editor.busy ? "running…" : run.mode ? `last: ${run.mode}` : "idle"}
          {run.serverError && (
            <span className="wb-error" data-testid="server-error">
              {" "}
              · {run.serverError}
            </span>
          )}
          {editor.error && (
            <span className="wb-error" data-testid="editor-error">
              {" "}
              · {editor.error}{" "}
              <button
                type="button"
                className="wb-link-btn"
                data-testid="editor-error-dismiss"
                onClick={editor.clearError}
              >
                dismiss
              </button>
            </span>
          )}
        </span>
      </header>

      <div className="wb-toolbar wb-editor-toolbar" data-testid="editor-toolbar">
        <button data-testid="btn-new-world" onClick={handleNewWorld} disabled={editor.busy}>
          New world
        </button>
        <label className="wb-inline-label">
          <span>Open</span>
          <select
            data-testid="select-template"
            aria-label="Open a template"
            value=""
            disabled={editor.busy}
            onChange={(e) => handleOpenTemplate(e.target.value)}
          >
            <option value="">template…</option>
            {editor.templates.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <button
          data-testid="btn-open-text"
          title="Open the YAML text of the pane as a draft"
          disabled={Boolean(session) || !yamlText.trim() || editor.busy}
          onClick={handleOpenText}
        >
          Edit YAML text
        </button>
        <button
          data-testid="btn-save-draft"
          title="Write the draft, valid or not, to the local drafts directory"
          disabled={!session || editor.busy}
          onClick={() => void handleSaveDraft()}
        >
          Save draft
        </button>
        <button
          data-testid="btn-reopen-draft"
          disabled={editor.busy}
          onClick={() => void handleReopenDraft()}
        >
          Reopen draft
        </button>
        <button
          data-testid="btn-export"
          title="Download the normalized YAML. Refused while the draft has hard errors."
          disabled={!session || editor.busy}
          onClick={() => void handleExport()}
        >
          Export
        </button>
        <button
          data-testid="btn-close-session"
          disabled={!session || editor.busy}
          onClick={handleCloseSession}
        >
          Close
        </button>

        <span className="wb-toolbar-sep" />

        <button
          data-testid="btn-undo"
          disabled={!session || session.undo_depth === 0 || editor.busy}
          title={session?.undo_label ? `Undo: ${session.undo_label}` : "Nothing to undo"}
          onClick={() => void stepHistory("undo")}
        >
          Undo
        </button>
        <button
          data-testid="btn-redo"
          disabled={!session || session.redo_depth === 0 || editor.busy}
          title={session?.redo_label ? `Redo: ${session.redo_label}` : "Nothing to redo"}
          onClick={() => void stepHistory("redo")}
        >
          Redo
        </button>

        <span className="wb-toolbar-sep" />

        <span className="wb-mode-switch" role="group" aria-label="Mode" data-testid="mode-switch" data-mode={editorMode}>
          <button
            data-testid="mode-inspect"
            data-active={editorMode === "inspect" ? "true" : "false"}
            aria-pressed={editorMode === "inspect"}
            className={editorMode === "inspect" ? "wb-btn-active" : ""}
            onClick={() => setEditorMode("inspect")}
          >
            Inspect
          </button>
          <button
            data-testid="mode-edit"
            data-active={editorMode === "edit" ? "true" : "false"}
            aria-pressed={editorMode === "edit"}
            className={editorMode === "edit" ? "wb-btn-active" : ""}
            onClick={() => setEditorMode("edit")}
          >
            Edit
          </button>
        </span>

        {session ? (
          <span
            className="wb-session-status"
            data-testid="session-status"
            data-session-id={session.session_id}
          >
            <input
              type="text"
              className="wb-session-label"
              data-testid="session-label"
              aria-label="Draft label"
              title="The label Save draft writes"
              value={labelDraft}
              onChange={(e) => setLabelDraft(e.target.value)}
            />
            <span data-testid="session-revision">rev {session.revision}</span>
            <span
              className={session.dirty ? "wb-dirty" : "wb-clean"}
              data-testid="session-dirty"
              data-dirty={session.dirty ? "true" : "false"}
            >
              {session.dirty ? "● unsaved changes" : "saved"}
            </span>
            <span data-testid="session-undo-depth">undo {session.undo_depth}</span>
            <button
              type="button"
              className="wb-link-btn"
              data-testid="btn-refresh-session"
              title="Read the draft again (after the assistant or an MCP host changed it)"
              onClick={() => void editor.refresh()}
            >
              refresh
            </button>
          </span>
        ) : (
          <span className="wb-session-status wb-muted" data-testid="session-none">
            no draft open
          </span>
        )}
      </div>

      {session && !session.validation.valid && (
        <div
          className="wb-notice wb-notice-warn wb-banner"
          role="status"
          data-testid="draft-banner"
          data-error-count={hardErrorCount}
        >
          <strong>Draft with hard errors</strong> ({hardErrorCount}). The world can be edited,
          saved and visualized. It cannot be exported until the loader accepts it.
          {!session.document.parses && (
            <>
              {" "}
              The draft text is not a YAML mapping, so no operation applies to it: close the
              draft, correct the text, and open it again.
            </>
          )}
        </div>
      )}

      {session && waitingPreviews.length > 0 && (
        <div className="wb-notice wb-banner" data-testid="pending-previews">
          Proposed batches waiting for you:
          {waitingPreviews.map((p) => (
            <button
              key={p.preview_id}
              type="button"
              data-testid="pending-preview"
              data-preview-id={p.preview_id}
              onClick={() => void openPending(p.preview_id)}
            >
              Review {p.operations.join(", ")} ({p.origin})
            </button>
          ))}
        </div>
      )}

      {savedDraft && (
        <div className="wb-notice wb-banner" role="status" data-testid="save-result" data-valid={savedDraft.valid ? "true" : "false"}>
          Saved draft <strong>{savedDraft.label}</strong> ({savedDraft.draft_id}) to{" "}
          <code>{savedDraft.path}</code>
          {!savedDraft.valid && (
            <> with its hard errors ({[...new Set(savedDraft.error_codes)].join(", ")}). A saved draft is not an export.</>
          )}{" "}
          <button type="button" className="wb-link-btn" onClick={() => setSavedDraft(null)}>
            dismiss
          </button>
        </div>
      )}

      {exportOutcome && exportOutcome.ok && (
        <div className="wb-notice wb-banner" role="status" data-testid="export-result">
          Exported the normalized YAML ({exportOutcome.result.normalized_yaml.length} characters
          {exportOutcome.result.warnings.length > 0 &&
            `, ${exportOutcome.result.warnings.length} warning(s)`}
          ).{" "}
          <button type="button" className="wb-link-btn" onClick={() => setExportOutcome(null)}>
            dismiss
          </button>
        </div>
      )}
      {exportOutcome && !exportOutcome.ok && (
        <div
          className="wb-notice wb-notice-error wb-banner"
          role="alert"
          data-testid="export-refusal"
          data-reason={exportOutcome.reason ?? ""}
        >
          <strong>Export refused.</strong> {exportOutcome.message}
          {exportOutcome.errors.length > 0 && (
            <ul className="wb-diag-codes">
              {exportOutcome.errors.map((d, idx) => (
                <li key={idx} data-testid="export-error" data-code={d.code}>
                  <code className="wb-code">{d.code}</code> {d.message}
                  {d.path && <span className="wb-diag-path"> @ {d.path}</span>}
                </li>
              ))}
            </ul>
          )}
          <button type="button" className="wb-link-btn" onClick={() => setExportOutcome(null)}>
            dismiss
          </button>
        </div>
      )}

      {session && editorMode === "edit" && (
        <BatchTray
          operations={batch}
          busy={editor.busy}
          onEdit={(index) => {
            const call = batch[index];
            if (call) openOperation(call.op, call.args ?? {}, null, index);
          }}
          onRemove={(index) => setBatch((queued) => queued.filter((_, i) => i !== index))}
          onClear={() => setBatch([])}
          onPreview={() => void previewBatch()}
        />
      )}

      <div className="wb-toolbar">
        <input
          type="file"
          accept=".yaml,.yml"
          aria-label="Load YAML file"
          data-testid="file-input"
          onChange={handleFileChange}
        />
        <button data-testid="btn-validate" onClick={() => runOp("validate")}>
          Validate
        </button>
        <button data-testid="btn-normalize" onClick={() => runOp("normalize")}>
          Normalize
        </button>
        <button data-testid="btn-analyze" onClick={() => runOp("analyze")}>
          Analyze
        </button>
        <button
          data-testid="btn-download"
          disabled={!run.normalization?.normalized_yaml}
          onClick={downloadNormalized}
        >
          Download normalized
        </button>

        <span className="wb-toolbar-sep" />

        <button
          data-testid="btn-view-topology"
          data-active={viewMode === "topology" ? "true" : "false"}
          className={viewMode === "topology" ? "wb-btn-active" : ""}
          onClick={() => handleViewModeChange("topology")}
        >
          Topology
        </button>
        <button
          data-testid="btn-view-pipeline"
          data-active={viewMode === "pipeline" ? "true" : "false"}
          className={viewMode === "pipeline" ? "wb-btn-active" : ""}
          onClick={() => handleViewModeChange("pipeline")}
          disabled={pipelineViews.length === 0}
        >
          Pipeline
        </button>

        {viewMode === "pipeline" && (
          <PipelineScopeControl
            scope={pipelineScope}
            views={pipelineViews}
            onChange={handleScopeChange}
            counts={{
              aggregate: pipelineAggregate
                ? {
                    nodes: pipelineAggregate.nodes.length,
                    edges: pipelineAggregate.edges.length,
                    cross:
                      Number(
                        (pipelineAggregate.summary as { cross_pipeline_edge_count?: number })
                          .cross_pipeline_edge_count ?? 0,
                      ),
                  }
                : undefined,
              perProfile: Object.fromEntries(
                pipelineViews.map((v) => [
                  v.profile_id,
                  { nodes: v.nodes.length, edges: v.edges.length },
                ]),
              ),
            }}
          />
        )}

        <span className="wb-toolbar-sep" />

        <button
          data-testid="btn-fit-view"
          onClick={() => {
            // The author asked for this viewport: it is theirs.
            viewportSetByHand();
            graphRef.current?.fitView();
          }}
        >
          Fit view
        </button>
        <button data-testid="btn-auto-layout" onClick={reapplyAutoLayout}>
          Auto layout
        </button>
        <button data-testid="btn-reset-layout" onClick={resetManualLayout}>
          Reset manual layout
        </button>
        <button
          data-testid="btn-toggle-lock"
          data-locked={dragLocked ? "true" : "false"}
          onClick={() => setDragLocked((v) => !v)}
        >
          {dragLocked ? "Unlock drag" : "Lock drag"}
        </button>
        <label className="wb-inline-label" data-testid="spacing-control">
          <span>Spacing</span>
          <select
            data-testid="spacing-select"
            data-spacing={spacing}
            value={spacing}
            onChange={(e) => handleSpacingChange(e.target.value as Spacing)}
          >
            <option value="compact">Compact</option>
            <option value="normal">Normal</option>
            <option value="spacious">Spacious</option>
            <option value="roomy">Roomy</option>
          </select>
        </label>
        {viewMode === "pipeline" && isAggregateScope && pipelineViews.length > 0 && (
          <>
            <span className="wb-toolbar-sep" />
            <button
              data-testid="btn-expand-all"
              onClick={expandAllProfiles}
              disabled={expandedProfiles.size === pipelineViews.length}
            >
              Expand all
            </button>
            <button
              data-testid="btn-collapse-all"
              onClick={collapseAllProfiles}
              disabled={expandedProfiles.size === 0}
            >
              Collapse all
            </button>
            <span className="wb-meta" data-testid="expand-state">
              {expandedProfiles.size}/{pipelineViews.length} expanded
            </span>
          </>
        )}
        <span className="wb-toolbar-sep" />
        <EdgeFilters visible={edgeClassFilter} onChange={setEdgeClassFilter} />
        <label className="wb-inline-label" data-testid="focus-mode-label">
          <input
            type="checkbox"
            data-testid="toggle-neighborhood"
            checked={neighborhoodMode}
            onChange={(e) => setNeighborhoodMode(e.target.checked)}
          />
          Focus mode (depth{" "}
          <input
            type="number"
            min={1}
            max={6}
            value={neighborhoodDepth}
            data-testid="neighborhood-depth"
            onChange={(e) => setNeighborhoodDepth(Number(e.target.value) || 1)}
            style={{ width: 40 }}
          />
          )
          {focusActive && (
            <span className="wb-focus-active" data-testid="focus-active-pill">
              radial · {selectedNodeId}
            </span>
          )}
        </label>
        <input
          type="search"
          placeholder="Search nodes…"
          aria-label="Search nodes"
          data-testid="search-input"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        {validBadge}
      </div>

      <main className="wb-main">
        <aside className="wb-pane wb-pane-left">
          {viewMode === "topology" ? (
            <>
              <h2>Sections</h2>
              <SectionNav
                active={activeSection}
                onSelect={handleSectionSelect}
                counts={sectionCounts}
                totals={totals}
              />
            </>
          ) : (
            <>
              <h2>Pipeline scope</h2>
              <div
                className="wb-pipeline-summary"
                data-testid="pipeline-active-scope"
                data-scope={pipelineScope}
              >
                <dl className="wb-details-fields">
                  <dt>scope</dt>
                  <dd>
                    {isAggregateScope ? "All profiles (aggregate)" : pipelineScope}
                  </dd>
                  <dt>nodes</dt>
                  <dd>{activeNodes.length}</dd>
                  <dt>edges</dt>
                  <dd>{activeEdges.length}</dd>
                  {isAggregateScope && pipelineAggregate && (
                    <>
                      <dt>cross-pipeline</dt>
                      <dd>
                        {String(
                          (pipelineAggregate.summary as { cross_pipeline_edge_count?: number })
                            .cross_pipeline_edge_count ?? 0,
                        )}{" "}
                        edges
                      </dd>
                    </>
                  )}
                </dl>
              </div>
            </>
          )}
          {/* Extension slots of the editor (spec 97 §Editor UI): graph actions
              and the operation catalog in Edit, the kit catalogue in both modes. */}
          {session && editorMode === "edit" && (
            <aside className="wb-slot" data-testid="slot-operations">
              <h2>Operations</h2>
              <GraphActions
                mode={editorMode}
                catalog={editor.catalog}
                selectedNodeId={selectedNodeId}
                analysis={session.analysis}
                onOpenOperation={openOperation}
                onPreview={(operations) => void previewOperations(operations)}
              />
              <OperationsMenu catalog={editor.catalog} onOpenOperation={openOperation} />
            </aside>
          )}
          {session && (
            <aside className="wb-slot" data-testid="slot-kits">
              <h2>Kits</h2>
              <KitMenu catalog={editor.catalog} mode={editorMode} onOpenOperation={openOperation} />
            </aside>
          )}
          <h2>YAML Input</h2>
          {session && (
            <p className="wb-muted" data-testid="yaml-readonly-hint">
              The draft's YAML. It changes through operations; close the draft to edit the
              text by hand.
            </p>
          )}
          <textarea
            data-testid="yaml-input"
            spellCheck={false}
            value={effectiveYaml}
            readOnly={Boolean(session)}
            onChange={(e) => {
              // The verdict of the last run is about the text that was sent;
              // once the pane holds another text the badge is "no run"
              // (`renderValidBadge`).
              if (!session) setYamlText(e.target.value);
            }}
            placeholder="Paste YAML or use Load YAML…"
          />
        </aside>

        <section
          ref={graphPaneRef}
          className="wb-pane wb-pane-graph"
          data-testid="graph-pane"
          data-flavor={flavor}
          data-focus-active={focusActive ? "true" : "false"}
        >
          <GraphCanvas
            ref={graphRef}
            nodes={laidOut.nodes}
            edges={laidOut.edges}
            focusedNodeId={focusedNodeId}
            focusedEdgeId={focusedEdgeId}
            fadedNodeIds={fadedNodeIds}
            dragLocked={dragLocked}
            onSelectNode={(id) => {
              setSelectedNodeId(id);
              setSelectedEdgeId(null);
              setFocusedNodeId(id);
              setFocusedEdgeId(null);
              setFocusedDiagIndex(null);
              setNoTargetFallback(null);
              setFieldFocus(null);
              // Supernode click expands/collapses the underlying profile —
              // primary progressive-disclosure interaction (spec 74).
              if (id && isSuperNodeId(id)) {
                const profile = id.replace(/^pv_super:/, "");
                toggleProfileExpand(profile);
              }
            }}
            onSelectEdge={(id) => {
              setSelectedEdgeId(id);
              setSelectedNodeId(null);
              setFocusedEdgeId(id);
              if (id === null) return;
              // Cross-pipeline edges navigate to their resolved target.
              const idx = parseSyntheticEdgeIndex(id);
              if (idx !== null && idx < activeEdges.length) {
                const e = activeEdges[idx];
                if (e.kind === "pv_cross_pipeline") {
                  const targetNodeId = String(
                    e.attrs.target_node_id ?? e.target,
                  );
                  const targetProfileId = e.attrs.target_profile_id
                    ? String(e.attrs.target_profile_id)
                    : null;
                  navigateToNode(targetNodeId, targetProfileId);
                }
              }
            }}
            onNodeMoved={handleNodeMoved}
          />
        </section>

        <aside className="wb-pane wb-pane-right">
          <h2>Details</h2>
          {/* Labeled fields of the selected entity (Inspect: read-only; Edit:
              a form that previews operations). With a session open this is
              the main content of the pane; DetailsPane below keeps the
              connections. */}
          <FieldFocusProvider value={activeFieldFocus}>
            <FieldFocusScope className="wb-slot" testId="slot-entity" focus={activeFieldFocus}>
              <EntityPanel
                session={session}
                mode={editorMode}
                nodeId={selectedNodeId}
                target={detailsTarget}
                onSelectNode={(nodeId) => navigateToNode(nodeId, null)}
                onPreview={(operations) => void previewOperations(operations)}
                onOpenOperation={openOperation}
                catalog={editor.catalog}
              />
            </FieldFocusScope>
          </FieldFocusProvider>
          <DetailsPane
            target={detailsTarget}
            edges={activeEdges}
            connectionsOnly={Boolean(session)}
            onRelatedEdgeClick={(e) => {
              // Find the synthetic id of this edge in the laid-out array so
              // the canvas can highlight it.
              const idx = activeEdges.findIndex((x) => x === e);
              if (idx >= 0) {
                const id = `e-${idx}-${e.source}->${e.target}-${e.kind}`;
                setSelectedEdgeId(id);
                setFocusedEdgeId(id);
                setSelectedNodeId(null);
              }
            }}
            onRelatedNodeClick={(nodeId) => {
              // Use navigateToNode so cross-scope jumps (e.g. clicking the
              // edge-target link of a cross-pipeline edge in per-profile
              // mode) flip the scope to where the target lives.
              navigateToNode(nodeId, null);
            }}
          />
          <h2>Diagnostics</h2>
          <DiagnosticsList
            diagnostics={diagnostics}
            focusedIndex={focusedDiagIndex}
            noTargetFallback={noTargetFallback}
            onDiagnosticClick={(d) =>
              handleDiagnosticClick(
                d,
                diagnostics.findIndex((x) => x === d),
              )
            }
          />
          {run.normalization?.normalized_yaml && (
            <>
              <h2>Normalized YAML</h2>
              <pre data-testid="normalized-preview" className="wb-normalized">
                {run.normalization.normalized_yaml}
              </pre>
            </>
          )}
          {/* Extension slot: the design assistant of the open draft. */}
          {session && (
            <aside className="wb-slot" data-testid="slot-assistant">
              <h2>Assistant</h2>
              <AssistantPanel
                sessionId={session.session_id}
                assistant={session.assistant}
                onProposal={showProposal}
                onChanged={() => void editor.refresh()}
              />
            </aside>
          )}
        </aside>
      </main>

      {formState && (
        <Modal
          title={
            formState.traySlot === null
              ? "Operation"
              : `Operation ${formState.traySlot + 1} of the batch (${batch.length})`
          }
          testId="operation-form-dialog"
          onDismiss={() => setFormState(null)}
          fill
        >
          <OperationForm
            key={`${formState.entry.name}-${formState.nonce}`}
            entry={formState.entry}
            initialValues={formState.initialValues}
            references={editor.catalog?.helpers.references ?? null}
            suggestedIds={editor.catalog?.helpers.suggested_ids ?? null}
            refusal={formState.refusal}
            reserved={reservedIds}
            busy={editor.busy}
            submitLabel={formState.traySlot === null ? undefined : `Preview batch (${batch.length})`}
            batchLabel={formState.traySlot === null ? undefined : "Update in batch"}
            onSubmit={(call) => {
              const slot = formState.traySlot;
              // A queued operation is previewed with the batch it is part of.
              if (slot === null) void previewFromForm(call);
              else void previewBatch(writeTraySlot(slot, call));
            }}
            onAddToBatch={
              editorMode === "edit"
                ? (call) => {
                    const slot = formState.traySlot;
                    if (slot === null) setBatch((queued) => [...queued, call]);
                    else writeTraySlot(slot, call);
                    setFormState(null);
                  }
                : undefined
            }
            onCancel={() => setFormState(null)}
          />
        </Modal>
      )}

      {currentPreview && (
        <PreviewDialog
          preview={currentPreview}
          currentValidation={session?.validation ?? null}
          busy={editor.busy}
          onConfirm={() => void confirmPreview()}
          onCancel={cancelPreview}
          onPreviewAgain={() => void editor.preview(currentPreview.operations)}
          onEditArguments={canEditArguments ? handleEditArguments : undefined}
          onIssueConfirmToken={editor.issueConfirmToken}
          companionOperations={editorMode === "edit" ? catalogNames : undefined}
          onAddCompanion={editorMode === "edit" ? addCompanionToBatch : undefined}
          onAcceptFix={(fix) => void acceptCompanionFix(fix)}
          refusalActions={
            activeDeleteFlow ? (
              <DeleteDialog
                refusal={activeDeleteFlow.refusal}
                operation={activeDeleteFlow.operations[activeDeleteFlow.index] ?? null}
                choices={activeDeleteFlow.offered}
                references={activeDeleteFlow.references}
                catalog={editor.catalog}
                attempt={activeDeleteFlow.attempt}
                unavailable={activeDeleteFlow.unavailable}
                busy={editor.busy}
                onChoose={(onReference, rebindMap) =>
                  void handleDeleteChoice(onReference, rebindMap)
                }
                onCancel={cancelPreview}
              />
            ) : undefined
          }
        />
      )}

      {draftsState && (
        <DraftsDialog
          drafts={draftsState.drafts}
          directory={draftsState.directory}
          busy={editor.busy}
          onOpen={handleChooseDraft}
          onCancel={() => setDraftsState(null)}
        />
      )}

      {dirtyPrompt && session && (
        <DirtyDialog
          label={session.label}
          reason={dirtyPrompt.reason}
          busy={editor.busy}
          onChoose={(choice) => void handleDirtyChoice(choice)}
        />
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- helpers

function collectDiagnostics(
  analysis: AnalysisReport | null,
  validation: ValidationReport | null,
  mergeValidation: boolean,
): Diagnostic[] {
  const out: Diagnostic[] = [];
  if (analysis) {
    out.push(...analysis.errors, ...analysis.warnings, ...analysis.unresolved_refs);
    if (mergeValidation && validation) {
      // A session carries both reports. Whatever the loader reported is listed,
      // also when the analysis did not repeat it.
      const seen = new Set(out.map(diagnosticKey));
      for (const d of [...validation.errors, ...validation.warnings]) {
        if (!seen.has(diagnosticKey(d))) out.push(d);
      }
    }
  } else if (validation) {
    out.push(...validation.errors, ...validation.warnings);
  }
  return out;
}

function diagnosticKey(d: Diagnostic): string {
  return `${d.severity}|${d.code}|${d.path ?? ""}|${d.message}`;
}

/** The verdict shown is the service's. With a session open it is the
 *  session's validation report and nothing else (spec 97 criterion 9). With
 *  none it is the verdict of the last run, and only while the YAML pane still
 *  holds the text that run sent: an edited text has not been validated, so
 *  the badge is back to "no run" until it is. */
function renderValidBadge(
  sessionValidation: ValidationReport | null,
  run: RunState,
  paneText: string,
) {
  const ofRun = run.analysis ?? run.validation ?? run.normalization;
  const edited = !sessionValidation && ofRun !== null && run.text !== paneText;
  const v = sessionValidation ?? (edited ? null : ofRun);
  if (!v) {
    return (
      <span
        className="wb-badge wb-badge-muted"
        data-testid="valid-badge"
        data-valid="unknown"
        title={edited ? "The YAML text changed since the last run" : undefined}
      >
        no run
      </span>
    );
  }
  if (v.valid) {
    return (
      <span className="wb-badge wb-badge-ok" data-testid="valid-badge" data-valid="true">
        VALID
      </span>
    );
  }
  return (
    <span className="wb-badge wb-badge-fail" data-testid="valid-badge" data-valid="false">
      INVALID
    </span>
  );
}

/**
 * Where a node went that a confirmed batch renamed, or null when the batch
 * does not say. `selected` must be a node the preview's graph diff removes.
 * The rebound list names the ids that changed (`from` -> `to`): the node is
 * followed when its id with that change is a node the diff adds. With nothing
 * rebound (nothing referred to the entity), a batch that removes no entity and
 * replaces exactly one node of the kind by one other renamed it.
 */
export function renamedNodeId(
  selected: string,
  applied: Pick<PreviewBody, "graph_diff" | "rebound" | "removed">,
  present: Set<string>,
): string | null {
  const removed = applied.graph_diff?.nodes_removed ?? [];
  if (!removed.includes(selected)) return null;
  const kind = selected.slice(0, selected.indexOf(":") + 1);
  const candidates = (applied.graph_diff?.nodes_added ?? []).filter(
    (id) => id.startsWith(kind) && present.has(id),
  );
  const own = selected.slice(kind.length);
  for (const r of applied.rebound ?? []) {
    if (typeof r.from !== "string" || typeof r.to !== "string") continue;
    const from = r.from;
    const to = r.to;
    const next =
      own === from
        ? to
        : own
            .split("/")
            .map((part) => (part === from ? to : part))
            .join("/");
    if (next !== own && candidates.includes(kind + next)) return kind + next;
  }
  const removedOfKind = removed.filter((id) => id.startsWith(kind));
  if (
    candidates.length === 1 &&
    removedOfKind.length === 1 &&
    (applied.removed ?? []).length === 0
  ) {
    return candidates[0];
  }
  return null;
}

/**
 * Where a node was before a confirmed batch renamed it: the inverse of
 * `renamedNodeId`, for the undo of that batch. `selected` is a node the batch
 * added; the answer is the one node the batch removed that `renamedNodeId`
 * follows to `selected`, when the document has it again (`present`). Null
 * when the batch did not rename the node.
 */
export function nodeIdBeforeRename(
  selected: string,
  applied: Pick<PreviewBody, "graph_diff" | "rebound" | "removed">,
  present: Set<string>,
): string | null {
  const added = new Set(applied.graph_diff?.nodes_added ?? []);
  if (!added.has(selected)) return null;
  const origins = (applied.graph_diff?.nodes_removed ?? []).filter(
    (old) => present.has(old) && renamedNodeId(old, applied, added) === selected,
  );
  return origins.length === 1 ? origins[0] : null;
}

/** Every node id a view of an analysis can show: the topology graph, the
 *  stage nodes of each profile, and the supernode of each profile. */
function nodeIdsOfViews(
  topologyNodes: AnalyzeNode[],
  pipelineViews: PipelineView[],
  pipelineAggregate: AnalysisReport["pipeline_aggregate"],
): Set<string> {
  const ids = new Set<string>(topologyNodes.map((n) => n.id));
  for (const view of pipelineViews) {
    ids.add(superNodeId(view.profile_id));
    for (const n of view.nodes) ids.add(n.id);
  }
  for (const n of pipelineAggregate?.nodes ?? []) ids.add(n.id);
  return ids;
}

/** True when a drawn node of the graph pane lies, in whole or in part,
 *  outside the pane. With `ids`, only those nodes are looked at. */
function anyNodeOutOfPane(pane: HTMLElement | null, ids: ReadonlySet<string> | null): boolean {
  if (!pane) return false;
  const frame = pane.getBoundingClientRect();
  return Array.from(pane.querySelectorAll<HTMLElement>(".react-flow__node")).some((el) => {
    if (ids && !ids.has(el.getAttribute("data-id") ?? "")) return false;
    const r = el.getBoundingClientRect();
    return (
      r.left < frame.left || r.top < frame.top || r.right > frame.right || r.bottom > frame.bottom
    );
  });
}

function parseSyntheticEdgeIndex(syntheticId: string): number | null {
  const m = /^e-(\d+)-/.exec(syntheticId);
  if (!m) return null;
  const idx = Number(m[1]);
  return Number.isFinite(idx) ? idx : null;
}
