// Graph actions (spec 97 §Editor UI): add vendor, add product, add Pop,
// connect a product link, connect a channel link, bind a role. Each action
// opens the form for that operation, with the arguments the current selection
// already answers prefilled. For a selected vendor, product, Pop, pipeline
// profile, region or calendar it also offers Rename (the form asks for the
// new id) and Delete. Delete previews the delete operation with the default
// `on_reference`; when references remain the service refuses it and the
// guided delete dialog takes over (spec 97 §Delete).
//
// Graph renders this above the canvas in Edit mode (views/GraphView.tsx,
// chapter 104 §Graph). It changes nothing by
// itself: an action opens a form or a preview, and only Confirm applies.
//
// PROPS
//   mode             "inspect" | "edit"; the actions are Edit actions
//   catalog          the operation catalog; an action is offered only when the
//                    catalog names its operation, and only the arguments that
//                    operation declares are prefilled
//   selectedNodeId   the analysis node selected on the graph, or null
//   analysis         the session's analysis report (the graph the node is in)
//   onOpenOperation  (op, args?) => void. Opens the operation form.
//   onPreview        optional (operations) => void. Previews a batch. Without
//                    it Delete opens the delete operation's form instead.
//
// The ids come from the selected node of the analysis graph (its kind, its
// attributes and its id), never from a known id.

import type { Catalog, CatalogEntry, EditorMode, OperationCall } from "../lib/editorTypes";
import type { AnalysisReport, AnalyzeNode } from "../lib/types";

import "./graphActions.css";

export interface GraphActionsProps {
  mode: EditorMode;
  catalog: Catalog | null;
  selectedNodeId: string | null;
  analysis: AnalysisReport | null;
  onOpenOperation: (op: string, args?: Record<string, unknown>) => void;
  onPreview?: (operations: OperationCall[]) => void;
}

type IdKey = "vendor_id" | "product_id" | "pop_id";

/** The six actions spec 97 names, by the operation each opens, and which ids
 *  of the selection that operation is addressed by. */
const ACTIONS: { label: string; op: string; takes: IdKey[] }[] = [
  { label: "Add vendor", op: "create_vendor", takes: [] },
  { label: "Add product", op: "create_product", takes: ["vendor_id"] },
  { label: "Add Pop", op: "create_pop", takes: [] },
  { label: "Connect product link", op: "create_product_link", takes: ["pop_id", "vendor_id", "product_id"] },
  { label: "Connect channel link", op: "create_channel_link", takes: ["pop_id", "vendor_id", "product_id"] },
  { label: "Bind role", op: "set_role_binding", takes: ["vendor_id", "product_id"] },
];

/** What can be renamed and deleted from the graph, by the kind of the
 *  analysis node: the argument that carries the entity's id, and the
 *  operations of the catalog that rename and delete it. */
const ENTITY_KINDS: Record<
  string,
  { noun: string; idKey: string; deleteOp?: string; renameOp?: string }
> = {
  vendor: { noun: "vendor", idKey: "vendor_id", deleteOp: "delete_vendor", renameOp: "rename_vendor" },
  product: { noun: "product", idKey: "product_id", deleteOp: "delete_product", renameOp: "rename_product" },
  pop: { noun: "Pop", idKey: "pop_id", deleteOp: "delete_pop", renameOp: "rename_pop" },
  pipeline_profile: {
    noun: "profile",
    idKey: "pipeline_profile_id",
    deleteOp: "delete_profile",
    renameOp: "rename_profile",
  },
  region: { noun: "region", idKey: "region_id", deleteOp: "delete_region" },
  calendar: { noun: "calendar", idKey: "calendar_id", deleteOp: "delete_calendar" },
};

/** Ids carried by a topology node id (`vendor:<vendor_id>`,
 *  `product:<vendor_id>/<product_id>`, `pop:<pop_id>`). */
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

/** The entity a selected analysis node stands for. */
export interface GraphSelection {
  /** The node's kind: `vendor`, `product`, `pop`, `pipeline_profile`, ... */
  kind: string;
  label: string;
  /** The id arguments that address it, named as the operations name them. */
  ids: Record<string, string>;
}

/** Read the selection off an analysis node: its kind, and its ids from the
 *  node's attributes and id. A node that is no authored entity gives null. */
export function selectionOf(node: AnalyzeNode | null | undefined): GraphSelection | null {
  if (!node) return null;
  const spec = ENTITY_KINDS[node.kind];
  if (!spec) return null;
  const prefix = `${node.kind}:`;
  if (!node.id.startsWith(prefix)) return null;
  const rest = node.id.slice(prefix.length);
  if (rest === "") return null;
  if (node.kind === "product") {
    // The node says which vendor owns it; what follows that in the id is the product.
    const vendorId = typeof node.attrs?.vendor_id === "string" ? node.attrs.vendor_id : null;
    if (vendorId !== null && rest.startsWith(`${vendorId}/`)) {
      const productId = rest.slice(vendorId.length + 1);
      if (productId === "") return null;
      return { kind: node.kind, label: node.label, ids: { vendor_id: vendorId, product_id: productId } };
    }
    const ids = idsOfNode(node.id);
    return ids.product_id ? { kind: node.kind, label: node.label, ids } : null;
  }
  return { kind: node.kind, label: node.label, ids: { [spec.idKey]: rest } };
}

/** The entries of `ids` an operation declares as arguments. */
function declaredArgs(entry: CatalogEntry, ids: Record<string, string>, keys?: string[]) {
  const declared = entry.arguments.properties;
  const args: Record<string, unknown> = {};
  for (const key of keys ?? Object.keys(ids)) {
    if (key in declared && ids[key] !== undefined) args[key] = ids[key];
  }
  return args;
}

export function GraphActions({
  mode,
  catalog,
  selectedNodeId,
  analysis,
  onOpenOperation,
  onPreview,
}: GraphActionsProps) {
  if (mode !== "edit" || !catalog) return null;
  const byName = new Map(
    [...catalog.operations, ...catalog.kits].map((e) => [e.name, e] as const),
  );
  const offered = ACTIONS.filter((a) => byName.has(a.op));

  // Only a node of the current graph is a selection to act on.
  const node =
    selectedNodeId !== null
      ? (analysis?.graph.nodes.find((n) => n.id === selectedNodeId) ?? null)
      : null;
  const selection = selectionOf(node);
  const ids = selection?.ids ?? {};
  const spec = selection ? ENTITY_KINDS[selection.kind] : null;
  const renameEntry = spec?.renameOp ? byName.get(spec.renameOp) : undefined;
  const deleteEntry = spec?.deleteOp ? byName.get(spec.deleteOp) : undefined;

  if (offered.length === 0 && !renameEntry && !deleteEntry) return null;

  function startDelete(entry: CatalogEntry) {
    const args = declaredArgs(entry, ids);
    // The default `on_reference` is left to the service: it refuses while
    // references remain and lists them, and the delete dialog takes over.
    if (onPreview) onPreview([{ op: entry.name, args }]);
    else onOpenOperation(entry.name, args);
  }

  return (
    <div
      className="wb-graph-actions"
      data-testid="graph-actions"
      role="group"
      aria-label="Graph actions"
      data-selected-kind={selection?.kind ?? ""}
    >
      {offered.map((action) => (
        <button
          key={action.op}
          type="button"
          data-testid="graph-action"
          data-op={action.op}
          onClick={() =>
            onOpenOperation(action.op, declaredArgs(byName.get(action.op)!, ids, action.takes))
          }
        >
          {action.label}
        </button>
      ))}
      {selection && spec && (renameEntry || deleteEntry) && (
        <div
          className="wb-graph-selection"
          data-testid="graph-selection-actions"
          data-kind={selection.kind}
          data-node-id={selectedNodeId ?? ""}
        >
          <span className="wb-graph-selection-label" title={selectedNodeId ?? undefined}>
            <span className="wb-kind-tag">{spec.noun}</span> {selection.label}
          </span>
          {renameEntry && (
            <button
              type="button"
              data-testid="graph-action"
              data-action="rename"
              data-op={renameEntry.name}
              title={`Rename this ${spec.noun}; every reference is rewritten`}
              onClick={() => onOpenOperation(renameEntry.name, declaredArgs(renameEntry, ids))}
            >
              Rename
            </button>
          )}
          {deleteEntry && (
            <button
              type="button"
              className="wb-btn-danger"
              data-testid="graph-action"
              data-action="delete"
              data-op={deleteEntry.name}
              title={`Delete this ${spec.noun}. The delete is previewed; while references remain you choose how to settle them`}
              onClick={() => startDelete(deleteEntry)}
            >
              Delete
            </button>
          )}
        </div>
      )}
    </div>
  );
}
