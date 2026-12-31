// Client of `GET /session/{id}/inspect` for the details pane (spec 97 §Editor
// UI; contract: the docstring of engine/world_builder/editor/inspect.py).
//
// The route takes a selected node by its analysis node id (`node_id`). A
// selected edge (a Pop's product link or channel link) has no node id, so the
// route also takes an edge by its ends and kind: `edge_source`,
// `edge_target`, `edge_kind`. Both lookups go through one function here, so
// the pane asks the same way for either selection.

import { ApiRefusal } from "./editorApi";
import type { InspectPayload, RefusalBody } from "./editorTypes";

/** What the pane has selected on the graph. */
export type InspectSelection =
  | { type: "node"; nodeId: string }
  | { type: "edge"; source: string; target: string; kind: string };

/** A stable key of a selection, to tell two selections apart. */
export function selectionKey(selection: InspectSelection | null): string | null {
  if (!selection) return null;
  return selection.type === "node"
    ? `node:${selection.nodeId}`
    : `edge:${selection.source}->${selection.target}:${selection.kind}`;
}

export function inspectPath(sessionId: string, selection: InspectSelection): string {
  const query = new URLSearchParams();
  if (selection.type === "node") {
    query.set("node_id", selection.nodeId);
  } else {
    query.set("edge_source", selection.source);
    query.set("edge_target", selection.target);
    query.set("edge_kind", selection.kind);
  }
  // `URLSearchParams` writes a space as `+`; the route reads both. `%20` is
  // what `encodeURIComponent` writes, as in every other editor path.
  return `/session/${encodeURIComponent(sessionId)}/inspect?${query.toString().replace(/\+/g, "%20")}`;
}

/** The labeled fields of the selection. Any non-2xx answer is thrown as an
 *  `ApiRefusal` (404 `node_not_found`: the draft has no such entity; 409
 *  `document_unparsed`: the draft is not a YAML mapping), as every editor
 *  route does. */
export async function fetchInspect(
  sessionId: string,
  selection: InspectSelection,
): Promise<InspectPayload> {
  const path = inspectPath(sessionId, selection);
  const res = await fetch(path, { method: "GET" });
  const text = await res.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }
  const isObject = parsed !== null && typeof parsed === "object" && !Array.isArray(parsed);
  if (!res.ok) {
    throw new ApiRefusal(
      res.status,
      isObject ? (parsed as RefusalBody) : null,
      `GET ${path} failed: ${res.status}`,
    );
  }
  if (!isObject || !Array.isArray((parsed as { sections?: unknown }).sections)) {
    throw new ApiRefusal(res.status, null, "the service answered without labeled fields");
  }
  return parsed as InspectPayload;
}
