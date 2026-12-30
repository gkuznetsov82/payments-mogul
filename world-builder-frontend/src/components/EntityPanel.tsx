// Labeled fields of the selected entity (spec 97 §Editor UI, ADR-0012
// decision 21): read-only in Inspect, a form in Edit.
//
// EXTENSION POINT. App.tsx renders this in the right pane, under the
// "Details" heading, whenever a session is open. The next delivery stage
// fills it: it fetches `GET /session/{id}/inspect?node_id=` (client:
// `editorApi.inspect`, type `InspectPayload` in lib/editorTypes.ts; the
// contract is the docstring of engine/world_builder/editor/inspect.py) and
// renders `sections[].fields[]` and `sections[].rows[]` as labeled fields,
// `shape` as the kit party shape, `actions[]` as buttons, and `raw` as the
// collapsed "Raw analysis payload" view.
//
// PROPS
//   session          the open session state, or null. Read `session.session_id`
//                    for the route and `session.revision` to know when to fetch
//                    again (it changes on every confirm, undo and redo).
//   mode             "inspect" | "edit". Inspect is read-only. In Edit a field
//                    with `edit: {op, arg, args}` is an input.
//   nodeId           the selected analysis node id, or null
//   onPreview        (operations) => void. Preview a batch built by the form,
//                    for example one operation per changed field
//                    (`{op: edit.op, args: {...edit.args, [edit.arg]: value}}`).
//                    The preview dialog opens; nothing changes until Confirm.
//   onOpenOperation  (op, args?) => void. Open the generic operation form with
//                    `args` prefilled, for an `actions[]` entry.
//
// Until then this renders an empty slot, so the pane keeps the viewer's
// details of spec 74.

import type { EditorMode, OperationCall, SessionState } from "../lib/editorTypes";

export interface EntityPanelProps {
  session: SessionState | null;
  mode: EditorMode;
  nodeId: string | null;
  onPreview: (operations: OperationCall[]) => void;
  onOpenOperation: (op: string, args?: Record<string, unknown>) => void;
}

export function EntityPanel({ session, mode, nodeId }: EntityPanelProps) {
  if (!session) return null;
  return (
    <div
      className="wb-entity-panel"
      data-testid="entity-panel"
      data-mode={mode}
      data-node-id={nodeId ?? ""}
      data-revision={session.revision}
    />
  );
}
