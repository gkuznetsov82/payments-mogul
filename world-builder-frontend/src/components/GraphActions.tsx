// Graph actions (spec 97 §Editor UI): add vendor, add product, add Pop,
// connect a product link, connect a channel link, bind a role. Each action
// opens the form for that operation.
//
// EXTENSION POINT. App.tsx renders this in the left pane in Edit mode.
//
// PROPS
//   mode             "inspect" | "edit"; the actions are Edit actions
//   catalog          the operation catalog; an action is offered only when the
//                    catalog names its operation
//   selectedNodeId   the analysis node selected on the graph, or null. Topology
//                    node ids are `vendor:<vendor_id>`,
//                    `product:<vendor_id>/<product_id>`, `pop:<pop_id>`.
//   analysis         the session's analysis report (the graph the ids come from)
//   onOpenOperation  (op, args?) => void. Opens the operation form with the id
//                    arguments of the selected node prefilled.
//
// This first version is a row of buttons. It prefills only the ids the
// selected node carries, and only the arguments the operation declares.

import type { Catalog, EditorMode } from "../lib/editorTypes";
import type { AnalysisReport } from "../lib/types";

export interface GraphActionsProps {
  mode: EditorMode;
  catalog: Catalog | null;
  selectedNodeId: string | null;
  analysis: AnalysisReport | null;
  onOpenOperation: (op: string, args?: Record<string, unknown>) => void;
}

/** The six actions spec 97 names, by the operation each opens, and which ids
 *  of the selected node that operation is addressed by. */
const ACTIONS: { label: string; op: string; takes: ("vendor_id" | "product_id" | "pop_id")[] }[] = [
  { label: "Add vendor", op: "create_vendor", takes: [] },
  { label: "Add product", op: "create_product", takes: ["vendor_id"] },
  { label: "Add Pop", op: "create_pop", takes: [] },
  { label: "Connect product link", op: "create_product_link", takes: ["pop_id", "vendor_id", "product_id"] },
  { label: "Connect channel link", op: "create_channel_link", takes: ["pop_id", "vendor_id", "product_id"] },
  { label: "Bind role", op: "set_role_binding", takes: ["vendor_id", "product_id"] },
];

/** Ids carried by a topology node id. */
export function idsOfNode(nodeId: string | null): Record<string, string> {
  if (!nodeId) return {};
  const sep = nodeId.indexOf(":");
  if (sep < 0) return {};
  const kind = nodeId.slice(0, sep);
  const rest = nodeId.slice(sep + 1);
  if (kind === "vendor") return { vendor_id: rest };
  if (kind === "pop") return { pop_id: rest };
  if (kind === "product") {
    const slash = rest.indexOf("/");
    if (slash < 0) return { product_id: rest };
    return { vendor_id: rest.slice(0, slash), product_id: rest.slice(slash + 1) };
  }
  return {};
}

export function GraphActions({
  mode,
  catalog,
  selectedNodeId,
  analysis,
  onOpenOperation,
}: GraphActionsProps) {
  if (mode !== "edit" || !catalog) return null;
  const byName = new Map(
    [...catalog.operations, ...catalog.kits].map((e) => [e.name, e] as const),
  );
  const offered = ACTIONS.filter((a) => byName.has(a.op));
  if (offered.length === 0) return null;
  // Only a node of the current graph is a selection to prefill from.
  const known =
    selectedNodeId !== null &&
    Boolean(analysis?.graph.nodes.some((n) => n.id === selectedNodeId));
  const ids = known ? idsOfNode(selectedNodeId) : {};

  return (
    <div className="wb-graph-actions" data-testid="graph-actions" role="group" aria-label="Graph actions">
      {offered.map((action) => {
        const declared = byName.get(action.op)!.arguments.properties;
        const args: Record<string, unknown> = {};
        for (const key of action.takes) {
          if (key in declared && ids[key] !== undefined) args[key] = ids[key];
        }
        return (
          <button
            key={action.op}
            type="button"
            data-testid="graph-action"
            data-op={action.op}
            onClick={() => onOpenOperation(action.op, args)}
          >
            {action.label}
          </button>
        );
      })}
    </div>
  );
}
