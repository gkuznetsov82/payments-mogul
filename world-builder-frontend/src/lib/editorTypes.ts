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
  /**
   * On an opening row several operations of the batch wrote: the other
   * operations, in the order they ran. The row is named once, with the
   * amount the batch leaves.
   */
  also_written_by?: { operation?: string | null; from_kit?: string | null }[];
  [extra: string]: unknown;
}

/** One note of a preview (spec 97 §Companion fixes: "A preview note carries
 *  `kind`, `message`, and `operation`"). */
export interface PreviewNote {
  kind: string;
  message: string;
  /** The operation that wrote the note: the primitive, or the kit. */
  operation: string;
  /** The kit a note was written inside, when it was. */
  from_kit?: string | null;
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

/** A vendor's product, as a route mismatch names its two ends. */
export interface RouteParty {
  vendor_id: string;
  product_id: string;
}

/** One route on which a money-moving message reaches an instrument under an
 *  id its issuer profile does not post on (spec 97 §Fitting kits to existing
 *  routes, Mismatch report). An editor finding: it is no validation code, does
 *  not change `valid`, and blocks neither confirm nor export. */
export interface RouteMismatch {
  channel: RouteParty;
  instrument: RouteParty;
  /** `Spend` / `Return` on a single-message channel, `Spend-Clearing` /
   *  `Return-Clearing` on a dual-message one. */
  message: string;
  direction: "purchase" | "refund" | string;
  /** The ids the message arrives under at the instrument. */
  arriving_ids: string[];
  /** The issuer profile the instrument binds. */
  pipeline_profile_id: string;
  /** That profile's ids for the direction; may be empty. */
  posted_ids: string[];
  /** In words: the purchase does not lower the balance, or the refund does not raise it. */
  consequence: string;
  /** One sentence naming all of the above. */
  text: string;
}

/** What every entry of `companion_fixes[]` carries (spec 97 §Companion
 *  fixes). The editor never applies one unasked: the author accepts it by
 *  previewing the batch plus `operations` again. */
interface CompanionEntry {
  /** Stable for the same document. */
  fix_id: string;
  /** What changes, in words. */
  text: string;
  /** Catalog operations, valid as they stand. */
  operations: OperationCall[];
}

/** Operations that repair one loader code the batch leaves. */
export interface CompanionRepair extends CompanionEntry {
  kind: "fix";
  /** The loader code the fix repairs. */
  code: string;
}

/** An optional change (ADR-0012 decision 34): it repairs no code, the batch
 *  is as valid without it, and nothing changes unless the author accepts it
 *  (a rail fee that does not accrue on a banked load until `Load-Funding` is
 *  one of its triggers). */
export interface CompanionOffer extends CompanionEntry {
  kind: "offer";
  code: null;
}

export type CompanionFix = CompanionRepair | CompanionOffer;

/** A companion fix the preview does not offer, and why (ADR-0012 decision
 *  38). It has no operations: there is nothing to accept. */
export interface WithheldFix {
  /** The validation code a fix would have repaired. */
  code: string;
  /** A stable token (`would_add_product_to_settlement_chain`). */
  reason: string;
  /** No fix is offered, for which contract sides, and why. */
  text: string;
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
  /** Editor findings on the document the whole batch leaves. The three lists
   *  are in every preview the service makes, whoever asked for it, possibly
   *  empty. */
  route_mismatches: RouteMismatch[];
  /** Repairs (`kind: "fix"`) and optional changes (`kind: "offer"`). */
  companion_fixes: CompanionFix[];
  /** The fixes that are not offered, each with its reason. */
  withheld_fixes: WithheldFix[];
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

/** `x-ref`: the argument names an existing entity of the draft. Besides the
 *  keys below it may carry scope keys (`vendor`, `product`, `profile`, `pop`,
 *  `intent`, `holder`), each naming the argument whose value narrows the
 *  entries. */
export interface RefMark {
  /** A key of `CatalogHelpers.references`. */
  kind: string;
  /** Product only: keep entries of these classes. */
  classes?: string[];
  /** Keep entries whose field equals the value. */
  where?: Record<string, unknown>;
  /** Role only: also offer the context references. */
  context?: boolean;
  /** Literal tokens offered beside the entries. */
  also?: string[];
  /** Also offer the keys typed in that map argument of the call. */
  keys_of?: string;
  /** On a vendor: it is the vendor part of that product reference. */
  of?: string;
  [scope: string]: unknown;
}

/** One alternative of an `x-choice`: the keys given together, and the keys
 *  that may accompany them. */
export interface ChoiceOption {
  label: string;
  keys: string[];
  with?: string[];
}

/** `x-choice`: one choice among keys of an object. */
export interface ChoiceMark {
  options: ChoiceOption[];
  /** True: exactly one option. False: at most one. */
  required: boolean;
}

/** `x-any-of`: at least one of `keys` of an object is given. With `when`
 *  the entry applies only while that condition holds. */
export interface AnyOfMark {
  keys: string[];
  text: string;
  /** A condition, or the bare `true` (the entry always applies). */
  when?: ConditionMark | true;
}

/** `x-when` / `x-required`: argument name -> the values it holds, or `true`
 *  for any value, `false` for none. */
export type ConditionMark = Record<string, unknown[] | boolean>;

/** `x-money-fact`: the argument carries a money fact of spec 97. */
export interface MoneyFactMark {
  amount: string;
  required: "always" | "conditional" | string;
  condition?: string;
}

/** A JSON Schema property object, in the subset the registry declares, with
 *  the form annotations of the catalog (`x-...`). */
export interface ArgumentSchema {
  type?: string | string[];
  enum?: unknown[];
  items?: ArgumentSchema;
  properties?: Record<string, ArgumentSchema>;
  required?: string[];
  anyOf?: ArgumentSchema[];
  /** `false` for a closed group; a schema for a map with authored keys. */
  additionalProperties?: boolean | ArgumentSchema;
  /** The key of a map with authored keys. */
  propertyNames?: ArgumentSchema;
  format?: string;
  description?: string;
  default?: unknown;
  "x-ref"?: RefMark;
  "x-new-id"?: string;
  "x-choice"?: ChoiceMark[];
  "x-any-of"?: AnyOfMark[];
  "x-shape"?: string;
  /** A condition, or the bare `true` (always shown). */
  "x-when"?: ConditionMark | true;
  "x-required"?: ConditionMark | boolean;
  "x-money-fact"?: MoneyFactMark;
  "x-from-document"?: string;
  "x-open-shape"?: boolean;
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
    "x-choice"?: ChoiceMark[];
    "x-any-of"?: AnyOfMark[];
  };
  required_companions: string[];
  validation_codes: string[];
  /** Kits only: the party shape the kit creates, as Inspect names it. */
  shape?: string | null;
  /** Kits only: what the kit authors, in words. */
  authors?: string | null;
}

export type OnReference = "refuse" | "rebind" | "remove_dependents" | "cascade";

/** One target of a rebind: the closed group the catalog entry of the delete
 *  declares under `rebind_map`, id field -> id (`{product_id, vendor_id}` for
 *  a product, `{ledger_ref}` for a ledger, ...). A bare id is not a target. */
export type RebindTarget = Record<string, string>;

/** `rebind_map` of a delete: the path of a remaining reference, as the
 *  refusal lists it, to its new target. The key `*` gives the target of every
 *  reference the map does not name. */
export type RebindMap = Record<string, RebindTarget>;

/** One entity a cascade deletes beyond the target: its kind and its key
 *  fields (`vendor_id`, `product_id`, `pipeline_profile_id`, ...). */
export interface AlsoDeleted {
  kind: string;
  [keyField: string]: unknown;
}

/** `Refusal.details` of a refused delete that offers paths (spec 97 §Delete):
 *  reason `references_remain`, or `would_leave_vendor_without_product` for a
 *  vendor's last product. `choices` and `unavailable` hold for the batch the
 *  refusal was raised in: the service tries each path with the other
 *  operations of the batch. */
export interface DeleteRefusalDetails {
  /** The entity the delete removes: `kind` and its key fields. */
  target?: Record<string, unknown>;
  references?: unknown[];
  /** `cancel` and the `on_reference` paths that can be used. */
  choices?: string[];
  /** The paths that cannot be used, each with the reason: what the references
   *  are, a vendor's last product, or where the batch is refused with that
   *  path. A path the delete does not offer at all (`rebind` of `delete_pop`)
   *  is in neither list. */
  unavailable?: Record<string, string>;
  /** What `cascade` deletes beyond the target (the vendor of a last product). */
  also_deletes?: AlsoDeleted[];
}

/** One entity of the draft a picker offers: its id, a label, and the fields
 *  a scope or a `where` of an `x-ref` reads (`vendor`, `product`, `profile`,
 *  `product_class`, ...). Among them, for the narrowed pickers of ADR-0012
 *  decision 38: `posts_customer_funds` on a profile (it has a posting rule on
 *  the `customer_funds` ledger), `declares_load` on a product (the profile it
 *  binds declares the intent `Load`), and `resolves_to_class` on a role (the
 *  class of the product its selector names by `product_id`, else null). */
export interface ReferenceEntry {
  id: string;
  label: string;
  [field: string]: unknown;
}

/** `helpers.references`: the entries of the draft by reference kind, and the
 *  context references under `context_role`. */
export type ReferenceIndex = Record<string, ReferenceEntry[]>;

export interface CatalogHelpers {
  /** One unused id per entity kind. A suggestion is applied only when a preview names it. */
  suggested_ids: Record<string, string>;
  /** What the pickers of the generated forms offer. */
  references?: ReferenceIndex;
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
