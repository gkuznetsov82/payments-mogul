// World: the home view (chapter 104 §World; ADR-0012 decision 39).
//
// A list of the parties of the world (vendors with their products, Pops) and
// of the config sections of spec 74, and beside it the labeled fields of what
// is selected. Nothing of the graph is here: a party or a section opens
// without it. In Inspect the fields are read-only; in Edit the same place is
// the form, and saving it previews the operation (spec 97 §Editor UI).
//
// The view holds no state of the draft. The selection is the page's (one
// selection for World and Graph), the fields come from the session's inspect
// route through EntityPanel, and the fields of a config section are read
// from the draft document (views/sectionFields.ts).
//
// Below 1100 CSS pixels of width the list sits above the fields
// (`data-layout="stacked"`). Both stay on the page, the list in a region of
// its own height, so selecting a party still shows its fields, and Back to
// list returns to the list.

import { useMemo, useRef, type ChangeEvent, type ReactNode } from "react";

import { DetailsPane, type DetailsTarget } from "../components/DetailsPane";
import { DiagnosticsList } from "../components/DiagnosticsList";
import { EntityPanel } from "../components/EntityPanel";
import { FieldFocusScope } from "../components/FieldFocusScope";
import { OperationsMenu } from "../components/OperationsMenu";
import { SectionNav, type SectionEntry } from "../components/SectionNav";
import type { Catalog, EditorMode, OperationCall, SessionState } from "../lib/editorTypes";
import { FieldFocusProvider, type FieldFocus } from "../lib/fieldFocus";
import { diagnosticBelongsToSection, SECTIONS } from "../lib/sections";
import {
  sectionForNodeKind,
  type AnalysisReport,
  type AnalyzeEdge,
  type AnalyzeNode,
  type Diagnostic,
  type Section,
} from "../lib/types";
import { sectionLabel, sectionPayload } from "./sectionFields";
import { useViewLayout } from "./useViewLayout";
import { viewPanelId, viewTabId } from "./ViewTabs";

export interface WorldViewProps {
  session: SessionState | null;
  mode: EditorMode;
  catalog: Catalog | null;
  busy: boolean;
  /** The world that is shown: the session's analysis, or the viewer's. */
  analysis: AnalysisReport | null;
  /** The parsed document of the draft (or the viewer's normalized document). */
  document: Record<string, unknown> | null;
  /** Every diagnostic of the world. */
  diagnostics: Diagnostic[];
  selectedNodeId: string | null;
  /** The selected node or edge, as the details read it. */
  target: DetailsTarget;
  /** The edges of the graph the selection is part of. */
  targetEdges: AnalyzeEdge[];
  /** The config section that is open, when the selection is a section. */
  activeSection: Section | null;
  fieldFocus: FieldFocus | null;
  templates: string[];
  onSelectNode: (nodeId: string) => void;
  onSelectEdge: (edge: AnalyzeEdge) => void;
  onSelectSection: (section: Section | null) => void;
  /** Open Graph on the selection. */
  onShowOnGraph: () => void;
  onPreview: (operations: OperationCall[]) => void;
  onOpenOperation: (op: string, args?: Record<string, unknown>) => void;
  onOpenParty: (diag: Diagnostic) => void;
  canOpenParty: (diag: Diagnostic) => boolean;
  onShowDiagnosticOnGraph: (diag: Diagnostic) => void;
  onNewWorld: () => void;
  onOpenTemplate: (template: string) => void;
  onOpenFile: (e: ChangeEvent<HTMLInputElement>) => void;
  onOpenDraftView: () => void;
}

interface VendorGroup {
  vendor: AnalyzeNode;
  products: AnalyzeNode[];
}

/** The parties of a world, as the list shows them: each vendor with the
 *  products it owns (the `owns` edges of the analysis), the products no
 *  vendor owns, and the Pops. */
export function partiesOf(analysis: AnalysisReport | null): {
  vendors: VendorGroup[];
  loose: AnalyzeNode[];
  pops: AnalyzeNode[];
} {
  const nodes = analysis?.graph.nodes ?? [];
  const byId = new Map(nodes.map((n) => [n.id, n] as const));
  const owned = new Map<string, AnalyzeNode[]>();
  const hasOwner = new Set<string>();
  for (const edge of analysis?.graph.edges ?? []) {
    if (edge.kind !== "owns") continue;
    const product = byId.get(edge.target);
    if (!product || product.kind !== "product") continue;
    hasOwner.add(product.id);
    const list = owned.get(edge.source) ?? [];
    list.push(product);
    owned.set(edge.source, list);
  }
  return {
    vendors: nodes
      .filter((n) => n.kind === "vendor")
      .map((vendor) => ({ vendor, products: owned.get(vendor.id) ?? [] })),
    loose: nodes.filter((n) => n.kind === "product" && !hasOwner.has(n.id)),
    pops: nodes.filter((n) => n.kind === "pop"),
  };
}

export function WorldView(props: WorldViewProps) {
  const { session, mode, analysis, selectedNodeId, activeSection, target } = props;
  const { layout, ref: layoutRef } = useViewLayout();
  const listRef = useRef<HTMLDivElement>(null);

  const parties = useMemo(() => partiesOf(analysis), [analysis]);
  const topologyNodes = analysis?.graph.nodes;

  // Nodes and diagnostics per section, for the navigator.
  const sectionCounts = useMemo(() => {
    const counts: Partial<Record<Section, { nodes: number; diagnostics: number }>> = {};
    const at = (section: Section) => (counts[section] ??= { nodes: 0, diagnostics: 0 });
    for (const n of topologyNodes ?? []) {
      const section = sectionForNodeKind(n.kind);
      if (section) at(section).nodes += 1;
    }
    for (const d of props.diagnostics) {
      if (d.section) at(d.section).diagnostics += 1;
    }
    return counts;
  }, [topologyNodes, props.diagnostics]);

  // The entities of a section that are parties of their own. The vendors,
  // products and Pops of `world` are the list above the sections.
  const sectionEntries = useMemo(() => {
    const entries: Partial<Record<Section, SectionEntry[]>> = {};
    for (const n of topologyNodes ?? []) {
      const section = sectionForNodeKind(n.kind);
      if (!section || section === "world") continue;
      (entries[section] ??= []).push({ id: n.id, label: n.label, kind: n.kind });
    }
    return entries;
  }, [topologyNodes]);

  const sectionDiagnostics = useMemo(
    () =>
      activeSection === null
        ? []
        : props.diagnostics.filter((d) => diagnosticBelongsToSection(d, activeSection)),
    [props.diagnostics, activeSection],
  );
  const localFields = useMemo(
    () =>
      activeSection !== null && session
        ? sectionPayload(activeSection, props.document, props.catalog)
        : null,
    [activeSection, session, props.document, props.catalog],
  );

  const panelProps = {
    role: "tabpanel" as const,
    id: viewPanelId("world"),
    "aria-labelledby": viewTabId("world"),
    className: "wb-view wb-view-world",
    "data-testid": "view-world",
  };

  if (!session && !analysis) {
    return (
      <section {...panelProps} data-layout={layout} data-state="no-draft" ref={layoutRef}>
        <div className="wb-view-empty" data-testid="world-empty">
          <h2>No draft is open</h2>
          <p>
            Open a world to see its parties and their fields here. A draft can have hard errors:
            it can still be edited, saved and visualized.
          </p>
          <div className="wb-view-empty-actions">
            <button
              type="button"
              data-testid="world-new-world"
              disabled={props.busy}
              onClick={props.onNewWorld}
            >
              New world
            </button>
            <label className="wb-inline-label">
              <span>Open a template</span>
              <select
                data-testid="world-select-template"
                aria-label="Open a template (World)"
                value=""
                disabled={props.busy}
                onChange={(e) => props.onOpenTemplate(e.target.value)}
              >
                <option value="">template…</option>
                {props.templates.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
            </label>
            <label className="wb-inline-label" data-testid="world-open-yaml">
              <span>Open YAML</span>
              <input
                type="file"
                accept=".yaml,.yml"
                aria-label="Open a YAML file as a draft (World)"
                data-testid="world-file-input"
                disabled={props.busy}
                onChange={props.onOpenFile}
              />
            </label>
            <button type="button" data-testid="world-paste-yaml" onClick={props.onOpenDraftView}>
              Paste YAML on Draft
            </button>
          </div>
        </div>
      </section>
    );
  }

  const item = (node: AnalyzeNode, nested = false): ReactNode => {
    const selected = selectedNodeId === node.id;
    return (
      <button
        type="button"
        className={`wb-world-item wb-world-item-${node.kind}${nested ? " wb-world-item-nested" : ""}${
          selected ? " wb-world-item-selected" : ""
        }`}
        data-testid="world-item"
        data-node-id={node.id}
        data-kind={node.kind}
        data-selected={selected ? "true" : "false"}
        aria-current={selected ? "true" : undefined}
        onClick={() => props.onSelectNode(node.id)}
      >
        <span className="wb-world-item-label">{node.label}</span>
        <span className="wb-world-item-kind">{node.kind}</span>
      </button>
    );
  };

  const nothingSelected = target === null && activeSection === null;
  const partyCount = parties.vendors.length + parties.loose.length + parties.pops.length;

  return (
    <section
      {...panelProps}
      data-layout={layout}
      data-state="world"
      data-mode={mode}
      ref={layoutRef}
    >
      <div
        className="wb-world-list"
        data-testid="world-list"
        ref={listRef}
        tabIndex={-1}
        aria-label="Parties and config sections"
      >
        <h2>Parties</h2>
        {partyCount === 0 && (
          <p className="wb-empty" data-testid="world-no-parties">
            This world has no vendor and no Pop yet.
          </p>
        )}
        <ul className="wb-world-parties" data-testid="world-parties">
          {parties.vendors.map(({ vendor, products }) => (
            <li key={vendor.id} data-testid="world-vendor" data-node-id={vendor.id}>
              {item(vendor)}
              {products.length > 0 && (
                <ul className="wb-world-products">
                  {products.map((product) => (
                    <li key={product.id}>{item(product, true)}</li>
                  ))}
                </ul>
              )}
            </li>
          ))}
          {parties.loose.map((product) => (
            <li key={product.id}>{item(product)}</li>
          ))}
        </ul>
        {parties.pops.length > 0 && (
          <>
            <h2>Pops</h2>
            <ul className="wb-world-parties" data-testid="world-pops">
              {parties.pops.map((pop) => (
                <li key={pop.id}>{item(pop)}</li>
              ))}
            </ul>
          </>
        )}

        <h2>Config sections</h2>
        <SectionNav
          active={activeSection}
          onSelect={props.onSelectSection}
          counts={sectionCounts}
          totals={{ nodes: topologyNodes?.length ?? 0, diagnostics: props.diagnostics.length }}
          entries={sectionEntries}
          selectedEntryId={selectedNodeId}
          onSelectEntry={props.onSelectNode}
        />

        {/* The operation catalogue (spec 97 §Editor UI): every operation is
            reachable from here in Edit. */}
        {session && mode === "edit" && (
          <aside className="wb-slot" data-testid="slot-operations">
            <h2>Operations</h2>
            <OperationsMenu catalog={props.catalog} onOpenOperation={props.onOpenOperation} />
          </aside>
        )}
      </div>

      <div className="wb-world-fields" data-testid="world-fields">
        <div className="wb-world-fields-bar">
          <button
            type="button"
            className="wb-back-to-list"
            data-testid="back-to-list"
            title="Return to the list of parties and sections"
            onClick={() => {
              const list = listRef.current;
              if (!list) return;
              if (typeof list.scrollIntoView === "function") list.scrollIntoView({ block: "start" });
              list.scrollTop = 0;
              list.focus({ preventScroll: true });
            }}
          >
            ← Back to list
          </button>
          <h2>
            {activeSection !== null && target === null
              ? `Section · ${sectionLabel(activeSection)}`
              : "Fields"}
          </h2>
          {target !== null && (
            <button
              type="button"
              data-testid="show-on-graph"
              title="Open Graph with this selection, the viewport on its neighborhood"
              onClick={props.onShowOnGraph}
            >
              Show on graph
            </button>
          )}
        </div>

        {nothingSelected && (
          <p className="wb-empty" data-testid="world-nothing-selected">
            Select a party or a config section to see its fields.
          </p>
        )}

        {(target !== null || (session !== null && activeSection === null)) && (
          <>
            {/* Labeled fields of the selected entity (Inspect: read-only;
                Edit: a form that previews operations). With a session open
                this is the main content; DetailsPane keeps the connections. */}
            <FieldFocusProvider value={props.fieldFocus}>
              <FieldFocusScope className="wb-slot" testId="slot-entity" focus={props.fieldFocus}>
                <EntityPanel
                  session={session}
                  mode={mode}
                  nodeId={selectedNodeId}
                  target={target}
                  onSelectNode={props.onSelectNode}
                  onPreview={props.onPreview}
                  onOpenOperation={props.onOpenOperation}
                  catalog={props.catalog}
                />
              </FieldFocusScope>
            </FieldFocusProvider>
            {target !== null && (
              <DetailsPane
                target={target}
                edges={props.targetEdges}
                connectionsOnly={Boolean(session)}
                onRelatedEdgeClick={props.onSelectEdge}
                onRelatedNodeClick={props.onSelectNode}
              />
            )}
          </>
        )}

        {target === null && activeSection !== null && (
          <div
            className="wb-section-fields"
            data-testid="section-fields"
            data-section={activeSection}
          >
            {localFields ? (
              <FieldFocusProvider value={props.fieldFocus}>
                <FieldFocusScope className="wb-slot" testId="slot-section" focus={props.fieldFocus}>
                  <EntityPanel
                    session={session}
                    mode={mode}
                    nodeId={null}
                    local={localFields}
                    onPreview={props.onPreview}
                    onOpenOperation={props.onOpenOperation}
                    catalog={props.catalog}
                  />
                </FieldFocusScope>
              </FieldFocusProvider>
            ) : (
              <p className="wb-muted" data-testid="section-no-fields">
                {sectionNote(
                  activeSection,
                  session,
                  props.document,
                  (sectionEntries[activeSection] ?? []).length,
                )}
              </p>
            )}
            {(sectionEntries[activeSection] ?? []).length > 0 && (
              <div className="wb-section-entities" data-testid="section-entities">
                <h3>{sectionLabel(activeSection)} of this world</h3>
                <ul>
                  {(sectionEntries[activeSection] ?? []).map((entry) => (
                    <li key={entry.id}>
                      <button
                        type="button"
                        className="wb-link-btn"
                        data-testid="section-entity"
                        data-node-id={entry.id}
                        onClick={() => props.onSelectNode(entry.id)}
                      >
                        {entry.label}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <h3>Diagnostics of this section</h3>
            <DiagnosticsList
              diagnostics={sectionDiagnostics}
              onOpenParty={props.onOpenParty}
              canOpenParty={props.canOpenParty}
              onShowOnGraph={props.onShowDiagnosticOnGraph}
            />
          </div>
        )}
      </div>
    </section>
  );
}

/** Why a section shows no labeled fields of its own. `entryCount` is how
 *  many entries of the section the list shows under it. */
export function sectionNote(
  section: Section,
  session: SessionState | null,
  document: Record<string, unknown> | null,
  entryCount: number,
): string {
  const label = sectionLabel(section);
  if (section === "world") {
    return "The vendors, products and Pops of the world are the parties in the list.";
  }
  if (SECTIONS.find((s) => s.id === section)?.nodeKinds.length) {
    return entryCount > 0
      ? `Each entry of ${label} is a party of its own: choose one under the section.`
      : `This world has no entry under ${label}.`;
  }
  if (!session) {
    return `The fields of ${label} are listed once the text is open as a draft.`;
  }
  if (document === null) {
    return "The draft text is not a YAML mapping, so it has no section to read.";
  }
  return `The draft has no ${section} section.`;
}
