// Which view is open, and the moves from one view to another (chapter 104).
//
// The page has one selection (the graph model holds it) and one open view.
// The moves between views all end in those two:
//   Open fields     Graph to World, on the selection of the graph
//   Show on graph   World or Checks to Graph: the graph that shows the node,
//                   the node selected, the viewport on its neighborhood
//   Open party      Checks to World: the party a diagnostic names, or the
//                   config section it is about; in Edit also the field
// The hook also holds what those moves leave behind: the config section that
// is open in World, the row of Checks last acted on, the form field a
// diagnostic names, and a node the canvas is asked to bring into view.

import { useCallback, useMemo, useRef, useState } from "react";

import type { DetailsTarget } from "../components/DetailsPane";
import { hasGraphTarget } from "../components/DiagnosticsList";
import { diagnosticFieldPath, type FieldFocus } from "../lib/fieldFocus";
import { isSuperNodeId, profileIdFromAnyId } from "../lib/supernodes";
import type { AnalyzeEdge, AnalyzeNode, Diagnostic, Section } from "../lib/types";
import type { FocusRequest } from "./GraphView";
import { sectionNodeId, sectionOfPath } from "./sectionFields";
import type { GraphModel } from "./useGraphModel";
import { HOME_VIEW, type ViewName } from "./viewTypes";

export interface ViewNavigation {
  openView: ViewName;
  setOpenView: (view: ViewName) => void;
  /** World: the config section that is open, when the selection is a section. */
  activeSection: Section | null;
  /** Checks: the row last acted on. */
  focusedDiagIndex: number | null;
  /** Checks: what an action found nothing to open for. */
  noTargetFallback: { code: string; reason: string } | null;
  /** Graph: a node the viewport is asked to go to once the canvas is there. */
  focusRequest: FocusRequest | null;
  /** The form field the diagnostic that was opened names (lib/fieldFocus.ts). */
  fieldFocus: FieldFocus | null;

  /** The selected node, looked up in every graph of the analysis. */
  selectedNode: AnalyzeNode | null;
  /** The selected node or edge, as the details read it. */
  detailsTarget: DetailsTarget;
  /** The edges of the graph the selected node is part of. */
  targetEdges: AnalyzeEdge[];

  clearDiagnosticFocus: () => void;
  clearFieldFocus: () => void;
  clearFocusRequest: () => void;
  /** Open Graph on a node (Show on graph, a jump to another graph). */
  showNodeOnGraph: (nodeId: string, profileHint?: string | null) => void;
  /** World: Show on graph, for what is selected. */
  showSelectionOnGraph: () => void;
  /** World: a party was chosen in the list, or a row of the fields names one. */
  selectInWorld: (nodeId: string) => void;
  selectSection: (section: Section | null) => void;
  /** Graph: Open fields, for what is selected. */
  openFieldsOfSelection: () => void;
  /** Whether Open party has something to open for a diagnostic. */
  canOpenParty: (diag: Diagnostic) => boolean;
  openParty: (diag: Diagnostic) => void;
  showDiagnosticOnGraph: (diag: Diagnostic) => void;
  /** Another document is shown: nothing of the last one is left open. */
  reset: () => void;
}

/** The config section a diagnostic is about, when it names no party. */
function sectionOfDiagnostic(diag: Diagnostic): Section | null {
  return diag.section ?? sectionOfPath(diag.path);
}

export function useViewNavigation(graph: GraphModel, diagnostics: Diagnostic[]): ViewNavigation {
  // One view is open at a time (chapter 104). World is the home.
  const [openView, setOpenView] = useState<ViewName>(HOME_VIEW);
  const [activeSection, setActiveSection] = useState<Section | null>(null);
  const [focusedDiagIndex, setFocusedDiagIndex] = useState<number | null>(null);
  const [noTargetFallback, setNoTargetFallback] = useState<
    { code: string; reason: string } | null
  >(null);
  const [focusRequest, setFocusRequest] = useState<FocusRequest | null>(null);
  const focusRequestNonceRef = useRef(0);
  const [fieldFocus, setFieldFocus] = useState<FieldFocus | null>(null);
  const focusNonceRef = useRef(0);

  const selectedNodeId = graph.selectedNodeId;
  const knownNodeIds = graph.knownNodeIds;

  // -------------------------------------------------- the selection, in words
  // The selected node, looked up in the graph that is shown first and then in
  // every graph of the analysis: World shows a party whatever Graph shows.
  // The supernode of a profile is among them also while the profile is
  // expanded: pressing it selects the profile, and its stage nodes are drawn
  // in its place.
  const selectedNode: AnalyzeNode | null = useMemo(() => {
    if (!selectedNodeId) return null;
    const lists: AnalyzeNode[][] = [
      graph.activeNodes,
      graph.topologyNodes,
      ...graph.pipelineViews.map((view) => view.nodes),
      graph.profileSuperNodes,
    ];
    for (const nodes of lists) {
      const found = nodes.find((n) => n.id === selectedNodeId);
      if (found) return found;
    }
    return null;
  }, [
    selectedNodeId,
    graph.activeNodes,
    graph.topologyNodes,
    graph.pipelineViews,
    graph.profileSuperNodes,
  ]);

  const detailsTarget: DetailsTarget = useMemo(() => {
    if (selectedNode) return { kind: "node", node: selectedNode };
    if (graph.selectedEdge) return { kind: "edge", edge: graph.selectedEdge };
    return null;
  }, [selectedNode, graph.selectedEdge]);

  const targetEdges: AnalyzeEdge[] = useMemo(() => {
    if (!selectedNode) return graph.activeEdges;
    if (graph.activeNodes.some((n) => n.id === selectedNode.id)) return graph.activeEdges;
    if (graph.topologyNodes.some((n) => n.id === selectedNode.id)) return graph.topologyEdges;
    return (
      graph.pipelineViews.find((view) => view.nodes.some((n) => n.id === selectedNode.id))?.edges ??
      graph.activeEdges
    );
  }, [
    selectedNode,
    graph.activeNodes,
    graph.activeEdges,
    graph.topologyNodes,
    graph.topologyEdges,
    graph.pipelineViews,
  ]);

  // -------------------------------------------------- between the views
  /** What a diagnostic had opened is no longer what is shown. */
  const clearDiagnosticFocus = useCallback(() => {
    setFocusedDiagIndex(null);
    setNoTargetFallback(null);
    setFieldFocus(null);
  }, []);

  const clearFieldFocus = useCallback(() => setFieldFocus(null), []);
  const clearFocusRequest = useCallback(() => setFocusRequest(null), []);

  /** The node the canvas draws for a node id. The supernode of an expanded
   *  profile is drawn as the stage nodes of the profile: the first of them
   *  is where the viewport goes. Every other node is drawn as itself. */
  function drawnFor(nodeId: string): string {
    if (!isSuperNodeId(nodeId)) return nodeId;
    const profileId = profileIdFromAnyId(nodeId);
    if (profileId === null || !graph.expandedProfiles.has(profileId)) return nodeId;
    const stages = graph.pipelineViews.find((view) => view.profile_id === profileId)?.nodes ?? [];
    return stages.find((n) => !n.attrs?.stub_for_profile_id)?.id ?? nodeId;
  }

  /** Open Graph on a node: the graph that shows it, the node selected, the
   *  viewport on its neighborhood (chapter 104 §World, Show on graph). */
  function showNodeOnGraph(nodeId: string, profileHint?: string | null) {
    const shownIn = graph.revealNode(nodeId, profileHint);
    // The graph opens on this node, not on the viewport it was left at.
    graph.forgetViewport(shownIn);
    focusRequestNonceRef.current += 1;
    setFocusRequest({ nodeId: drawnFor(nodeId), nonce: focusRequestNonceRef.current });
    setOpenView("graph");
  }

  function showSelectionOnGraph() {
    if (selectedNodeId) {
      showNodeOnGraph(selectedNodeId, null);
      return;
    }
    // A selected edge is already the one the graph highlights.
    setOpenView("graph");
  }

  function selectInWorld(nodeId: string) {
    graph.selectNode(nodeId);
    setActiveSection(null);
    clearDiagnosticFocus();
  }

  function selectSection(section: Section | null) {
    setActiveSection(section);
    graph.selectNode(null);
    clearDiagnosticFocus();
  }

  function openFieldsOfSelection() {
    setActiveSection(null);
    setOpenView("world");
  }

  function canOpenParty(diag: Diagnostic): boolean {
    return (
      (Boolean(diag.node_id) && knownNodeIds.has(diag.node_id as string)) ||
      sectionOfDiagnostic(diag) !== null
    );
  }

  /** The field of a party (or a section) a diagnostic names is the one to open. */
  function focusFieldOf(nodeId: string, diag: Diagnostic) {
    focusNonceRef.current += 1;
    setFieldFocus({
      nodeId,
      path: diagnosticFieldPath(diag),
      code: diag.code,
      nonce: focusNonceRef.current,
    });
  }

  /** Checks: Open party. The party the diagnostic names opens in World; in
   *  Edit the field the diagnostic names is opened too, when the location is
   *  known: the field whose `data-path` is the diagnostic's `field_path`, or
   *  its `path` when it carries none (spec 97 §Editor UI). A diagnostic that
   *  names no party opens the config section it is about. */
  function openParty(diag: Diagnostic) {
    setFocusedDiagIndex(diagnostics.indexOf(diag));
    const nodeId = diag.node_id && knownNodeIds.has(diag.node_id) ? diag.node_id : null;
    const section = nodeId ? null : sectionOfDiagnostic(diag);
    if (!nodeId && !section) {
      setFieldFocus(null);
      setNoTargetFallback({
        code: diag.code,
        reason: "This diagnostic names no party and no config section of the draft.",
      });
      return;
    }
    setNoTargetFallback(null);
    graph.selectNode(nodeId);
    setActiveSection(section);
    focusFieldOf(nodeId ?? sectionNodeId(section as Section), diag);
    setOpenView("world");
  }

  /** Checks: Show on graph. Graph opens on the target of the diagnostic. The
   *  field the diagnostic names stays the one to open: Open fields on that
   *  selection shows it in World (in Edit). */
  function showDiagnosticOnGraph(diag: Diagnostic) {
    setFocusedDiagIndex(diagnostics.indexOf(diag));
    // Edge target hint takes precedence when both are present, since edges
    // are more specific.
    if (diag.edge_id) {
      setFieldFocus(null);
      setNoTargetFallback(null);
      if (diag.graph_view && diag.graph_view !== graph.viewMode) graph.setViewMode(diag.graph_view);
      graph.selectEdgeOnGraph(diag.edge_id);
      setOpenView("graph");
      return;
    }
    if (diag.node_id && knownNodeIds.has(diag.node_id)) {
      setNoTargetFallback(null);
      focusFieldOf(diag.node_id, diag);
      showNodeOnGraph(diag.node_id, null);
      return;
    }
    setFieldFocus(null);
    setNoTargetFallback({
      code: diag.code,
      reason: hasGraphTarget(diag)
        ? "The node this diagnostic names is not in the graph of the draft."
        : "This diagnostic has no graph target: its source field is not drawn on the graph.",
    });
  }

  const reset = useCallback(() => {
    setFocusedDiagIndex(null);
    setNoTargetFallback(null);
    setFieldFocus(null);
    setFocusRequest(null);
    setActiveSection(null);
  }, []);

  return {
    openView,
    setOpenView,
    activeSection,
    focusedDiagIndex,
    noTargetFallback,
    focusRequest,
    fieldFocus,
    selectedNode,
    detailsTarget,
    targetEdges,
    clearDiagnosticFocus,
    clearFieldFocus,
    clearFocusRequest,
    showNodeOnGraph,
    showSelectionOnGraph,
    selectInWorld,
    selectSection,
    openFieldsOfSelection,
    canOpenParty,
    openParty,
    showDiagnosticOnGraph,
    reset,
  };
}
