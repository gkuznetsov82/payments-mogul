// Mirrors the editor envelopes of engine/world_builder/editor (spec 97
// §Session API). Shapes are those of `EditorSession.state()`,
// `EditorSession.preview()`, `OperationSpec.to_catalog()`, `drafts.list_drafts()`
// and the `inspect_node` contract. Keep these in sync when the service
// contract changes; the UI holds no schema of its own.

import type { AnalysisReport, Diagnostic, ValidationReport } from "./types";

/** Inspect shows labeled fields read-only; Edit turns them into forms. */
export type EditorMode = "inspect" | "edit";

/** One operation of a batch, as `POST /session/{id}/preview` takes it. */
export interface OperationCall {
  op: string;
  args: Record<string, unknown>;
}

/** The assistant connection of a session; never the key, not even masked.
 *  `SessionState.assistant` is `{connected: false}` while no connection was
 *  made, and otherwise the status without `supported_provider_kinds`;
 *  `GET /session/{id}/assistant` and the connect / disconnect answers carry
 *  every field. */
export interface AssistantStatus {
  ok?: boolean;
  session_id?: string;
  connected: boolean;
  provider_kind?: string | null;
  base_url?: string | null;
  model?: string | null;
  /** User messages and final replies the service holds for this connection. */
  message_count?: number;
  /** Whether the service masks the held key where the endpoint repeats it (a
   *  reply, a tool call, an error). False while a connection holds a key
   *  shorter than 8 characters: the service treats that as a placeholder for
   *  an endpoint that needs no key and does not mask it. An answer without
   *  the field is read as true. */
  key_scrubbed?: boolean;
  /** The provider kinds `POST .../assistant/connect` accepts (assistant routes only). */
  supported_provider_kinds?: string[];
  [extra: string]: unknown;
}

export interface SessionDocument {
  yaml_text: string;
  /** False when the draft text is not a YAML mapping; no operation applies then. */
  parses: boolean;
  parsed: Record<string, unknown> | null;
}

export interface PendingPreview {
  preview_id: string;
  origin: string;
  base_revision: number;
  /** Operation names only. */
  operations: string[];
  valid: boolean;
}

export interface SessionSource {
  kind: "template" | "draft" | "yaml" | "empty" | string;
  template?: string;
  draft_id?: string;
}

/** `GET /session/{id}` and the body of open / apply / undo / redo. */
export interface SessionState {
  ok?: boolean;
  session_id: string;
  label: string;
  origin?: string;
  source: SessionSource;
  draft_id: string | null;
  revision: number;
  dirty: boolean;
  valid: boolean;
  exportable: boolean;
  undo_depth: number;
  redo_depth: number;
  undo_label: string | null;
  redo_label: string | null;
  document: SessionDocument;
  validation: ValidationReport;
  analysis: AnalysisReport;
  pending_previews: PendingPreview[];
  assistant: AssistantStatus;
  /** Present on the body `POST /session/{id}/apply` returns. */
  applied_preview_id?: string;
  applied_operations?: OperationCall[];
}

export type DiffChange = "added" | "removed" | "changed";

export interface DiffEntry {
  path: string;
  change: DiffChange | string;
  before: unknown;
  after: unknown;
}

export interface GraphDiff {
  nodes_added: string[];
  nodes_removed: string[];
  nodes_changed: string[];
  edges_added: string[];
  edges_removed: string[];
}

export interface ExpandedOperation extends OperationCall {
  /** The kit this primitive was expanded from, when it was. */
  from_kit: string | null;
}

/** One amount the batch writes (spec 97 §Money facts the editor must be able to name). */
export interface MoneyFact {
  amount: string;
  profile_and_field: string;
  holder: string;
  opening_amount: unknown;
  payment_source: string;
  runtime_resolution: string;
  operation?: string | null;
  from_kit?: string | null;
  [extra: string]: unknown;
}

export interface PreviewNote {
  kind: string;
  message: string;
  operation?: string | null;
  [extra: string]: unknown;
}

export interface RemovedEntry {
  kind: string;
  id: string;
  path: string;
  why: string;
  operation?: string | null;
}

export interface ReboundEntry {
  path: string;
  from: unknown;
  to: unknown;
  operation?: string | null;
}

/** `POST /session/{id}/preview` (200) and `GET /session/{id}/preview/{preview_id}`. */
export interface PreviewBody {
  ok?: boolean;
  session_id: string;
  preview_id: string;
  base_revision: number;
  origin: string;
  operations: OperationCall[];
  expanded_operations: ExpandedOperation[];
  money_facts: MoneyFact[];
  notes: PreviewNote[];
  removed: RemovedEntry[];
  rebound: ReboundEntry[];
  document: SessionDocument;
  valid: boolean;
  validation: ValidationReport;
  analysis: AnalysisReport;
  diff: DiffEntry[];
  graph_diff: GraphDiff;
}

/** Why one operation of a batch could not be applied (`OperationError.to_dict`). */
export interface Refusal {
  reason: string;
  message: string;
  operation: string | null;
  index: number | null;
  from_kit: string | null;
  details: Record<string, unknown>;
}

/** The JSON body of every non-2xx editor response (`EditorError.to_dict`). */
export interface RefusalBody {
  ok?: false;
  reason?: string;
  message?: string;
  session_id?: string;
  /** 422 operation_refused. */
  refusal?: Refusal;
  /** 409 export_refused: the hard errors that stop the export. */
  errors?: Diagnostic[];
  /** 409 unsaved_changes. */
  choices?: string[];
  dirty?: boolean;
  [extra: string]: unknown;
}

/** A JSON Schema property object, in the subset the registry declares. */
export interface ArgumentSchema {
  type?: string | string[];
  enum?: unknown[];
  items?: ArgumentSchema;
  properties?: Record<string, ArgumentSchema>;
  required?: string[];
  anyOf?: ArgumentSchema[];
  description?: string;
  default?: unknown;
}

export interface CatalogEntry {
  name: string;
  group: string;
  summary: string;
  kit: boolean;
  arguments: {
    type: "object";
    properties: Record<string, ArgumentSchema>;
    required: string[];
    additionalProperties?: boolean;
  };
  required_companions: string[];
  validation_codes: string[];
  /** Kits only: the party shape the kit creates, as Inspect names it. */
  shape?: string | null;
  /** Kits only: what the kit authors, in words. */
  authors?: string | null;
}

export type OnReference = "refuse" | "rebind" | "remove_dependents" | "cascade";

/** One entity a cascade deletes beyond the target: its kind and its key
 *  fields (`vendor_id`, `product_id`, `pipeline_profile_id`, ...). */
export interface AlsoDeleted {
  kind: string;
  [keyField: string]: unknown;
}

/** `Refusal.details` of a refused delete that offers paths (spec 97 §Delete):
 *  reason `references_remain`, or `would_leave_vendor_without_product` for a
 *  vendor's last product. */
export interface DeleteRefusalDetails {
  /** The entity the delete removes: `kind` and its key fields. */
  target?: Record<string, unknown>;
  references?: unknown[];
  /** `cancel` and the `on_reference` paths that can be used. */
  choices?: string[];
  /** The paths that cannot be used, each with the reason. A path the delete
   *  does not offer at all (`rebind` of `delete_pop`) is in neither list. */
  unavailable?: Record<string, string>;
  /** What `cascade` deletes beyond the target (the vendor of a last product). */
  also_deletes?: AlsoDeleted[];
}

export interface CatalogHelpers {
  /** One unused id per entity kind. A suggestion is applied only when a preview names it. */
  suggested_ids: Record<string, string>;
  templates: string[];
  on_reference: OnReference[];
}

/** `GET /session/{id}/operations` and `GET /operations`. */
export interface Catalog {
  ok?: boolean;
  session_id: string | null;
  operations: CatalogEntry[];
  kits: CatalogEntry[];
  groups: string[];
  helpers: CatalogHelpers;
}

export interface DraftListing {
  draft_id: string;
  label: string;
  saved_at: string;
  valid: boolean;
  error_codes: string[];
  autosave: boolean;
  includes_history?: boolean;
}

export interface DraftsResponse {
  ok?: boolean;
  drafts: DraftListing[];
  directory: string;
}

/** `POST /session/{id}/save`. */
export interface SaveResult extends DraftListing {
  ok?: boolean;
  session_id: string;
  dirty: boolean;
  path: string;
}

/** `POST /session/{id}/export` (200). */
export interface ExportResult {
  ok?: boolean;
  session_id: string;
  exported: boolean;
  normalized_yaml: string;
  warnings: Diagnostic[];
  dirty: boolean;
}

export type DirtyChoice = "save" | "discard" | "cancel";

/** `POST /session/{id}/close` (200). */
export interface CloseResult {
  ok?: boolean;
  session_id: string;
  closed: boolean;
  saved?: SaveResult | null;
  dirty?: boolean;
}

export interface ConfirmTokenResult {
  ok?: boolean;
  session_id: string;
  preview_id: string;
  confirm_token: string;
}

// ------------------------------------------------------------------ inspect
// Contract of `GET /session/{id}/inspect?node_id=` (engine/world_builder/
// editor/inspect.py). The UI renders it without knowing the config schema.

export type InspectFieldType =
  | "string"
  | "number"
  | "integer"
  | "boolean"
  | "money"
  | "enum"
  | "ref"
  | "list"
  | "object";

export interface InspectFieldEdit {
  /** The operation that changes this field. */
  op: string;
  /** The argument the new value goes in. */
  arg: string;
  /** The id arguments that address the entity. */
  args: Record<string, unknown>;
}

export interface InspectField {
  key: string;
  label: string;
  value: unknown;
  type: InspectFieldType | string;
  options: unknown[] | null;
  path: string;
  /** Null for a read-only field. */
  edit: InspectFieldEdit | null;
  help: string | null;
}

export type InspectActionKind = "create" | "update" | "delete" | "rename" | "clone" | "kit";

export interface InspectAction {
  label: string;
  op: string;
  args: Record<string, unknown>;
  kind: InspectActionKind | string;
}

export interface InspectRow {
  title: string;
  node_id: string | null;
  fields: InspectField[];
  actions: InspectAction[];
}

export interface InspectSection {
  title: string;
  fields: InspectField[];
  rows: InspectRow[] | null;
}

export interface InspectShape {
  kit: string;
  label: string;
  why: string;
}

export interface InspectPayload {
  ok?: boolean;
  node_id: string;
  kind: string;
  id: string;
  title: string;
  shape: InspectShape | null;
  sections: InspectSection[];
  actions: InspectAction[];
  raw: Record<string, unknown>;
  /** Present when a selected edge was asked for (`edge_source`, `edge_target`,
   *  `edge_kind`): the edge the payload is about. `node_id` is then
   *  `<source>-><target>:<kind>`. */
  edge?: { source: string; target: string; kind: string };
}

// ---------------------------------------------------------------- assistant
// Routes of engine/world_builder/assistant.py. A refusal is a `RefusalBody`
// with a `reason`: `assistant_not_connected` (409), `assistant_busy` (409),
// `assistant_upstream_error` (502, with `upstream_status` and a scrubbed
// `upstream_detail`), `unsupported_provider_kind` (400, with
// `supported_provider_kinds`), `invalid_request` (400, with `field` or
// `missing`).

/** Body of `POST /session/{id}/assistant/connect`. The key goes to the local
 *  service in this body only; no response carries it. */
export interface AssistantConnectRequest {
  provider_kind: "openai_compatible" | string;
  base_url: string;
  api_key: string;
  model: string;
}

/** One batch the assistant previewed while it answered a message. */
export interface AssistantProposal {
  preview_id: string;
  /** Whether the loader accepts the proposed document. */
  valid: boolean;
  /** Operation names of the batch, in order. */
  operations: string[];
  /** Hard error codes of the proposed document. */
  error_codes: string[];
}

/** `POST /session/{id}/assistant/message` (200). */
export interface AssistantMessageResult {
  ok?: boolean;
  session_id?: string;
  /** The assistant's text reply. */
  reply: string;
  /** Every batch previewed for this message, in order. */
  proposals: AssistantProposal[];
  /** The full preview body of the last proposal that is still pending, or null. */
  preview: PreviewBody | null;
  /** Names of the tools the model called, in order. */
  tool_calls: string[];
  /** Model calls this message took. */
  rounds: number;
  /** `completed`, or `round_limit` when the model was stopped with calls open. */
  stopped: "completed" | "round_limit" | string;
  [extra: string]: unknown;
}
