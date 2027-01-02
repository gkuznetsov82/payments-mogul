// Where a selected node went when a confirmed batch renamed it, and where it
// was before (spec 97 §Rename). The page follows its selection with these
// after a confirm, an undo and a redo; nothing here knows an id of a world.

import type { PreviewBody } from "../lib/editorTypes";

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
