// Graph: the topology graph or the pipeline graph, on the full width of the
// view (chapter 104 §Graph; spec 74 §Visualization interaction minimums).
//
// The view is the toolbar of the graph, the canvas, the selection strip and,
// in Edit, the graph actions of spec 97. What the graph shows is the page's
// graph model (views/useGraphModel.ts), which outlasts this view: the canvas
// is mounted only while Graph is open, and opens again on the viewport it
// was left at. A graph that has no viewport yet opens on the canvas's own
// opening camera: a readable zoom on the neighborhood of the selection, or of
// the first vendor. Fit is the author's action and nothing here calls it on
// its own.
//
// Find a node lists the matches under its input and fades the other nodes.
// Fading alone would not find a node that is off screen, so once the typed
// text has settled the viewport goes to the first match unless a listed match
// is already wholly in view. Enter, or a press on a match, also selects the
// node.
//
// Selecting a node or an edge names it in the selection strip (id, kind,
// label). Open fields opens that selection in World: the fields are not
// shown beside the graph.
//
// The viewport follows what the author asked to see when the layout under it
// changes as a whole or grows out of sight: Focus mode turned on or off (the
// neighborhood layout has coordinates of its own), a supernode that gave way
// to stage nodes drawn outside the pane, a node an edit added outside it.

import { useEffect, useRef, type KeyboardEvent, type RefObject } from "react";

import { EdgeFilters } from "../components/EdgeFilters";
import { GraphActions } from "../components/GraphActions";
import { GraphCanvas, type GraphCanvasHandle } from "../components/GraphCanvas";
import { PipelineScopeControl } from "../components/PipelineScopeControl";
import type { Catalog, EditorMode, OperationCall, SessionState } from "../lib/editorTypes";
import { SECTIONS } from "../lib/sections";
import { isSuperNodeId, profileIdFromAnyId } from "../lib/supernodes";
import type { AnalyzeNode, Section } from "../lib/types";
import { FIND_LIMIT, type GraphModel, type Spacing } from "./useGraphModel";
import { viewPanelId, viewTabId } from "./ViewTabs";

export interface FocusRequest {
  nodeId: string;
  /** Changes with every request, so the same node can be asked for twice. */
  nonce: number;
}

export interface GraphViewProps {
  model: GraphModel;
  canvasRef: RefObject<GraphCanvasHandle>;
  session: SessionState | null;
  mode: EditorMode;
  catalog: Catalog | null;
  /** The selected node, looked up in every graph of the analysis. */
  selectedNode: AnalyzeNode | null;
  /** The viewport is asked to go to a node (Show on graph, a jump along a
   *  cross-pipeline edge). Carried out once the canvas is there. */
  focusRequest: FocusRequest | null;
  onFocusHandled: () => void;
  /** The author chose something on the canvas: what a diagnostic had opened
   *  is no longer what is shown. */
  onSelectionByHand: () => void;
  /** Go to a node of another graph (a cross-pipeline edge was pressed). */
  onNavigate: (nodeId: string, profileHint?: string | null) => void;
  /** Open the selection in World. */
  onOpenFields: () => void;
  onOpenOperation: (op: string, args?: Record<string, unknown>) => void;
  onPreview: (operations: OperationCall[]) => void;
}

/** Where the drawn nodes of `ids` are: wholly inside the graph pane, or in
 *  whole or in part outside it; in the order they are drawn. Null when the
 *  pane has no size to measure against. */
/** How long the text of Find a node rests before the viewport follows it. */
export const FIND_SETTLE_MS = 300;

function placesInPane(
  pane: HTMLElement | null,
  ids: ReadonlySet<string>,
): { inside: string[]; outside: string[] } | null {
  if (!pane) return null;
  const frame = pane.getBoundingClientRect();
  if (frame.width === 0 || frame.height === 0) return null;
  const places = { inside: [] as string[], outside: [] as string[] };
  for (const el of Array.from(pane.querySelectorAll<HTMLElement>(".react-flow__node"))) {
    const id = el.getAttribute("data-id") ?? "";
    if (!ids.has(id)) continue;
    const r = el.getBoundingClientRect();
    const out =
      r.left < frame.left || r.top < frame.top || r.right > frame.right || r.bottom > frame.bottom;
    (out ? places.outside : places.inside).push(id);
  }
  return places;
}

export function GraphView(props: GraphViewProps) {
  const { model, canvasRef, session, mode, selectedNode } = props;
  const paneRef = useRef<HTMLElement>(null);

  // A request to show a node is carried out when the canvas of the graph
  // that shows it is mounted: in the effect of the render that opened Graph,
  // or that switched the graph. The canvas keeps a request it cannot carry
  // out yet (the node not drawn, no size), so one call is enough.
  const request = props.focusRequest;
  const onFocusHandled = props.onFocusHandled;
  useEffect(() => {
    if (!request) return;
    canvasRef.current?.focusNode(request.nodeId);
    onFocusHandled();
  }, [request, canvasRef, onFocusHandled]);

  // The nodes that join the graph that is shown must be in sight.
  //   - A node a new revision of the draft added: the viewport goes to it
  //     when it is drawn outside the pane, and stays where it is otherwise.
  //   - The stage nodes a pressed supernode gave way to (spec 74
  //     §Progressive disclosure, expand on demand): the layout draws them in
  //     a band of their own, which may be far from the supernode. When none
  //     of them is inside the pane the viewport goes to the first; when the
  //     author can see one, it stays.
  const revision = session ? `${session.session_id}|${session.revision}` : "";
  const shownRef = useRef<{ canvas: string; revision: string; ids: Set<string> } | null>(null);
  useEffect(() => {
    const before = shownRef.current;
    const ids = new Set(model.activeNodes.map((n) => n.id));
    shownRef.current = { canvas: model.canvasKey, revision, ids };
    if (!before || before.canvas !== model.canvasKey) return;
    const added = new Set([...ids].filter((id) => !before.ids.has(id)));
    if (added.size === 0) return;
    const edited = before.revision !== revision;
    const timer = setTimeout(() => {
      const places = placesInPane(paneRef.current, added);
      if (!places) return;
      const goTo = edited
        ? places.outside[0]
        : places.inside.length === 0
          ? places.outside[0]
          : undefined;
      if (goTo) canvasRef.current?.focusNode(goTo);
    }, 150);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model.activeNodes]);

  // Focus mode lays the neighborhood of the selected node out around the
  // origin, in coordinates of its own. When it starts, the viewport goes to
  // the node it is about; when it ends, to what is selected then (a node,
  // else an end of the selected edge, else the node the focus was on), so
  // neither layout is left out of sight.
  const focusSeenRef = useRef({
    canvas: model.canvasKey,
    active: model.focusActive,
    nodeId: model.focusActive ? model.selectedNodeId : null,
  });
  useEffect(() => {
    const before = focusSeenRef.current;
    focusSeenRef.current = {
      canvas: model.canvasKey,
      active: model.focusActive,
      nodeId: model.focusActive ? model.selectedNodeId : before.nodeId,
    };
    if (before.canvas !== model.canvasKey || before.active === model.focusActive) return;
    const goTo = model.focusActive
      ? model.selectedNodeId
      : [model.selectedNodeId, model.selectedEdge?.source, before.nodeId].find(
          (id) => id != null && model.activeNodes.some((n) => n.id === id),
        );
    if (goTo) canvasRef.current?.focusNode(goTo);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model.focusActive, model.canvasKey, model.selectedNodeId]);

  // Find a node: the typed text alone brings a match into view. It waits for
  // the text to settle, so the viewport does not jump at every letter, and it
  // acts on text the author typed on this visit, not on text found on return.
  const findSeenRef = useRef(model.findText);
  const firstMatches = model.findMatches.map((n) => n.id).join("\n");
  useEffect(() => {
    if (findSeenRef.current === model.findText) return;
    if (model.findText.trim() === "" || firstMatches === "") {
      findSeenRef.current = model.findText;
      return;
    }
    const timer = setTimeout(() => {
      findSeenRef.current = model.findText;
      canvasRef.current?.revealAny(firstMatches.split("\n"));
    }, FIND_SETTLE_MS);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model.findText, firstMatches, model.canvasKey]);

  /** Select a match of Find a node and move the viewport to it. */
  const goToMatch = (nodeId: string) => {
    props.onSelectionByHand();
    model.selectNode(nodeId);
    canvasRef.current?.focusNode(nodeId);
  };

  const onFindKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const first = model.findMatches[0];
    if (first) goToMatch(first.id);
  };

  const hasGraph = model.topologyNodes.length > 0 || model.pipelineViews.length > 0;
  const selectedEdge = model.selectedEdge;
  const onGraph = selectedNode ? model.activeNodes.some((n) => n.id === selectedNode.id) : false;
  // A pressed supernode gives way to the stage nodes of its profile: the
  // selection is still that profile, drawn in its expanded form.
  const expandedHere =
    selectedNode !== null &&
    isSuperNodeId(selectedNode.id) &&
    model.viewMode === "pipeline" &&
    model.isAggregateScope &&
    model.expandedProfiles.has(profileIdFromAnyId(selectedNode.id) ?? "");
  const nodeElsewhere = selectedNode !== null && !onGraph && !expandedHere;

  return (
    <section
      role="tabpanel"
      id={viewPanelId("graph")}
      aria-labelledby={viewTabId("graph")}
      className="wb-view wb-view-graph"
      data-testid="view-graph"
      data-graph={model.viewMode}
    >
      <div className="wb-toolbar wb-graph-toolbar" data-testid="graph-toolbar">
        <button
          type="button"
          data-testid="btn-view-topology"
          data-active={model.viewMode === "topology" ? "true" : "false"}
          className={model.viewMode === "topology" ? "wb-btn-active" : ""}
          onClick={() => {
            props.onSelectionByHand();
            model.setViewMode("topology");
          }}
        >
          Topology
        </button>
        <button
          type="button"
          data-testid="btn-view-pipeline"
          data-active={model.viewMode === "pipeline" ? "true" : "false"}
          className={model.viewMode === "pipeline" ? "wb-btn-active" : ""}
          onClick={() => {
            props.onSelectionByHand();
            model.setViewMode("pipeline");
          }}
          disabled={model.pipelineViews.length === 0}
        >
          Pipeline
        </button>

        {model.viewMode === "pipeline" && (
          <PipelineScopeControl
            scope={model.pipelineScope}
            views={model.pipelineViews}
            onChange={(scope) => {
              props.onSelectionByHand();
              model.setPipelineScope(scope);
            }}
            counts={{
              aggregate: model.pipelineAggregate
                ? {
                    nodes: model.pipelineAggregate.nodes.length,
                    edges: model.pipelineAggregate.edges.length,
                    cross: Number(
                      (model.pipelineAggregate.summary as { cross_pipeline_edge_count?: number })
                        .cross_pipeline_edge_count ?? 0,
                    ),
                  }
                : undefined,
              perProfile: Object.fromEntries(
                model.pipelineViews.map((v) => [
                  v.profile_id,
                  { nodes: v.nodes.length, edges: v.edges.length },
                ]),
              ),
            }}
          />
        )}

        <span className="wb-toolbar-sep" />

        <button
          type="button"
          data-testid="btn-fit-view"
          title="Bring the whole graph into the view"
          onClick={() => canvasRef.current?.fitView()}
        >
          Fit
        </button>
        <button type="button" data-testid="btn-auto-layout" onClick={model.reapplyAutoLayout}>
          Auto layout
        </button>
        <button type="button" data-testid="btn-reset-layout" onClick={model.resetManualLayout}>
          Reset manual layout
        </button>
        <button
          type="button"
          data-testid="btn-toggle-lock"
          data-locked={model.dragLocked ? "true" : "false"}
          onClick={() => model.setDragLocked(!model.dragLocked)}
        >
          {model.dragLocked ? "Unlock drag" : "Lock drag"}
        </button>
        <label className="wb-inline-label" data-testid="spacing-control">
          <span>Spacing</span>
          <select
            data-testid="spacing-select"
            data-spacing={model.spacing}
            value={model.spacing}
            onChange={(e) => model.setSpacing(e.target.value as Spacing)}
          >
            <option value="compact">Compact</option>
            <option value="normal">Normal</option>
            <option value="spacious">Spacious</option>
            <option value="roomy">Roomy</option>
          </select>
        </label>
        {model.viewMode === "pipeline" && model.isAggregateScope && model.pipelineViews.length > 0 && (
          <>
            <span className="wb-toolbar-sep" />
            <button
              type="button"
              data-testid="btn-expand-all"
              onClick={model.expandAllProfiles}
              disabled={model.expandedProfiles.size === model.pipelineViews.length}
            >
              Expand all
            </button>
            <button
              type="button"
              data-testid="btn-collapse-all"
              onClick={model.collapseAllProfiles}
              disabled={model.expandedProfiles.size === 0}
            >
              Collapse all
            </button>
            <span className="wb-meta" data-testid="expand-state">
              {model.expandedProfiles.size}/{model.pipelineViews.length} expanded
            </span>
          </>
        )}

        <span className="wb-toolbar-sep" />

        <EdgeFilters visible={model.edgeClassFilter} onChange={model.setEdgeClassFilter} />
        <label className="wb-inline-label" data-testid="focus-mode-label">
          <input
            type="checkbox"
            data-testid="toggle-neighborhood"
            checked={model.neighborhoodMode}
            onChange={(e) => model.setNeighborhoodMode(e.target.checked)}
          />
          Focus mode (depth{" "}
          <input
            type="number"
            min={1}
            max={6}
            value={model.neighborhoodDepth}
            aria-label="Focus depth"
            data-testid="neighborhood-depth"
            onChange={(e) => model.setNeighborhoodDepth(Number(e.target.value) || 1)}
            style={{ width: 40 }}
          />
          )
          {model.focusActive && (
            <span className="wb-focus-active" data-testid="focus-active-pill">
              radial · {model.selectedNodeId}
            </span>
          )}
        </label>
        {model.viewMode === "topology" && (
          <label className="wb-inline-label" data-testid="highlight-section">
            <span>Highlight</span>
            <select
              data-testid="highlight-section-select"
              aria-label="Highlight the nodes of a config section"
              value={model.highlightSection ?? ""}
              onChange={(e) => model.setHighlightSection((e.target.value || null) as Section | null)}
            >
              <option value="">all nodes</option>
              {SECTIONS.filter((s) => s.nodeKinds.length > 0).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
            </select>
          </label>
        )}

        <span className="wb-find" data-testid="find-node">
          <input
            type="search"
            placeholder="Find a node…"
            aria-label="Find a node"
            title="Type part of a label or an id. The view moves to the first match; Enter also selects it."
            data-testid="search-input"
            value={model.findText}
            onChange={(e) => model.setFindText(e.target.value)}
            onKeyDown={onFindKeyDown}
          />
          {model.findText.trim() !== "" && (
            <span
              className="wb-find-matches"
              role="group"
              aria-label="Matching nodes"
              data-testid="find-matches"
              data-count={model.findMatchCount}
            >
              {model.findMatchCount === 0 && (
                <span className="wb-muted" data-testid="find-none">
                  no node matches
                </span>
              )}
              {model.findMatches.map((node) => (
                <button
                  key={node.id}
                  type="button"
                  data-testid="find-match"
                  data-node-id={node.id}
                  title={`Go to ${node.id}`}
                  onClick={() => goToMatch(node.id)}
                >
                  {node.label}
                </button>
              ))}
              {model.findMatchCount > FIND_LIMIT && (
                <span className="wb-muted" data-testid="find-more">
                  +{model.findMatchCount - FIND_LIMIT} more
                </span>
              )}
            </span>
          )}
        </span>
      </div>

      {model.viewMode === "pipeline" && (
        <div
          className="wb-pipeline-summary wb-graph-scope"
          data-testid="pipeline-active-scope"
          data-scope={model.pipelineScope}
        >
          <dl className="wb-details-fields">
            <dt>scope</dt>
            <dd>{model.isAggregateScope ? "All profiles (aggregate)" : model.pipelineScope}</dd>
            <dt>nodes</dt>
            <dd>{model.activeNodes.length}</dd>
            <dt>edges</dt>
            <dd>{model.activeEdges.length}</dd>
            {model.isAggregateScope && model.pipelineAggregate && (
              <>
                <dt>cross-pipeline</dt>
                <dd>
                  {String(
                    (model.pipelineAggregate.summary as { cross_pipeline_edge_count?: number })
                      .cross_pipeline_edge_count ?? 0,
                  )}{" "}
                  edges
                </dd>
              </>
            )}
          </dl>
        </div>
      )}

      {/* Graph actions of spec 97: add vendor, add product, add Pop, connect
          a link, bind a role; rename and delete of the selection. */}
      {session && mode === "edit" && (
        <div className="wb-graph-actions-bar" data-testid="slot-graph-actions">
          <GraphActions
            mode={mode}
            catalog={props.catalog}
            selectedNodeId={model.selectedNodeId}
            analysis={session.analysis}
            onOpenOperation={props.onOpenOperation}
            onPreview={props.onPreview}
          />
        </div>
      )}

      <div
        className="wb-selection-strip"
        data-testid="selection-strip"
        data-selected={selectedNode ? "node" : selectedEdge ? "edge" : "none"}
        aria-live="polite"
      >
        {selectedNode ? (
          <>
            <span className="wb-kind-tag" data-testid="selection-kind">
              {selectedNode.kind}
            </span>
            <strong data-testid="selection-label">{selectedNode.label}</strong>
            <code data-testid="selection-id">{selectedNode.id}</code>
            {expandedHere && (
              <span className="wb-muted" data-testid="selection-expanded">
                expanded: its stage nodes are drawn
              </span>
            )}
            {nodeElsewhere && (
              <span className="wb-muted" data-testid="selection-elsewhere">
                not on this graph
              </span>
            )}
          </>
        ) : selectedEdge ? (
          <>
            <span className="wb-kind-tag" data-testid="selection-kind">
              {selectedEdge.kind}
            </span>
            <strong data-testid="selection-label">
              {selectedEdge.source} → {selectedEdge.target}
            </strong>
            <code data-testid="selection-id">
              {`${selectedEdge.source}->${selectedEdge.target}:${selectedEdge.kind}`}
            </code>
            {!model.selectedEdgeDrawn && (
              <span className="wb-muted" data-testid="selection-elsewhere">
                not drawn on this graph
              </span>
            )}
          </>
        ) : (
          <span className="wb-muted" data-testid="selection-none">
            {hasGraph
              ? "Nothing selected. Press a node or an edge to see its id, kind and label."
              : session
                ? mode === "edit"
                  ? "This draft has no party yet, so there is nothing to draw. Add a vendor or a Pop with the actions above."
                  : "This draft has no party yet, so there is nothing to draw. Switch to Edit to add a vendor or a Pop."
                : "No graph yet: open a draft, or analyze YAML on Draft."}
          </span>
        )}
        {(selectedNode || selectedEdge) && (
          <button
            type="button"
            data-testid="open-fields"
            title="Open the labeled fields of this selection in World"
            onClick={props.onOpenFields}
          >
            Open fields
          </button>
        )}
        {selectedNode && nodeElsewhere && (
          <button
            type="button"
            data-testid="selection-reveal"
            title="Show the graph this node is on"
            onClick={() => props.onNavigate(selectedNode.id, null)}
          >
            Show it
          </button>
        )}
      </div>

      <section
        ref={paneRef}
        className="wb-pane wb-pane-graph"
        data-testid="graph-pane"
        data-flavor={model.flavor}
        data-focus-active={model.focusActive ? "true" : "false"}
        aria-label="Graph canvas"
      >
        <GraphCanvas
          key={model.canvasKey}
          ref={canvasRef}
          nodes={model.laidOut.nodes}
          edges={model.laidOut.edges}
          focusedNodeId={model.focusedNodeId}
          focusedEdgeId={model.focusedEdgeId}
          fadedNodeIds={model.fadedNodeIds}
          dragLocked={model.dragLocked}
          initialViewport={model.savedViewport}
          openOnNodeId={model.openOnNodeId}
          onViewportChange={model.saveViewport}
          onSelectNode={(id) => {
            props.onSelectionByHand();
            model.selectNodeOnGraph(id);
          }}
          onSelectEdge={(id) => {
            // The edge the canvas drew under that id, whatever layout drew it.
            const edge = model.selectEdgeOnGraph(id);
            // Cross-pipeline edges navigate to their resolved target.
            if (edge && edge.kind === "pv_cross_pipeline") {
              props.onNavigate(
                String(edge.attrs.target_node_id ?? edge.target),
                edge.attrs.target_profile_id ? String(edge.attrs.target_profile_id) : null,
              );
            }
          }}
          onNodeMoved={model.moveNode}
        />
      </section>
    </section>
  );
}
