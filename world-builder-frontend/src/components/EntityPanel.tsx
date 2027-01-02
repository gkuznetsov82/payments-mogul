// Labeled fields of the selected entity (spec 97 §Editor UI, ADR-0012
// decision 21): read-only in Inspect, a form in Edit. The raw analysis
// payload is a collapsed secondary view, never the main content.
//
// World renders this beside its list (views/WorldView.tsx, chapter 104)
// whenever a session is open: the fields of the party that is selected, on
// Graph or in the list. The pane fetches
// `GET /session/{id}/inspect` (lib/inspectApi.ts; the contract is the
// docstring of engine/world_builder/editor/inspect.py) and renders what the
// service answers without knowing the config schema: `sections[].fields[]`
// and `sections[].rows[]` as labeled fields, `shape` as the kit party shape,
// `actions[]` as buttons, `raw` as the collapsed "Raw analysis payload".
//
// PROPS
//   session          the open session state, or null. `session.session_id`
//                    addresses the route; the pane fetches again when
//                    `session.revision` changes (every confirm, undo, redo).
//   mode             "inspect" | "edit". Inspect is read-only: no input, no
//                    action. In Edit a field with `edit: {op, arg, args}` is
//                    an input; a field with `edit: null` stays read-only.
//   nodeId           the selected analysis node id, or null. A pipeline
//                    supernode (a collapsed profile of the aggregate Pipeline
//                    view) is a node the page makes, and the service does not
//                    know its id: the pane asks for the pipeline profile it
//                    stands for, and asks for nothing when the topology graph
//                    does not hold exactly one such profile (`inspectedNodeId`).
//   onPreview        (operations) => void. "Preview changes" builds the batch:
//                    the changed fields grouped by (edit.op, edit.args), one
//                    operation per group carrying every changed argument. The
//                    preview dialog opens; nothing changes until Confirm.
//   onOpenOperation  (op, args?) => void. Opens the operation form with `args`
//                    prefilled, for an `actions[]` entry of the entity or of
//                    one of its rows.
//   target           optional. The viewer's selection (`DetailsTarget` of
//                    DetailsPane). It gives the pane a selected EDGE, which a
//                    node id cannot: a Pop's product link or channel link is
//                    asked for by `edge_source` / `edge_target` / `edge_kind`.
//                    It is also what the pane shows when the service has no
//                    labeled fields for the selection.
//   onSelectNode     optional. (nodeId) => void. With it, a row that names a
//                    graph node (`rows[].node_id`) is a link that selects it.
//   catalog          optional. The operation catalog of the session
//                    (`GET /session/{id}/operations`). A field whose value is
//                    an object or a list is edited with the generated controls
//                    of the argument its edit hint names (ADR-0012 decision
//                    26: structured at every depth), and a raw JSON input is
//                    left only for a schema marked `x-open-shape`. Without a
//                    shape from the catalog such a field has no input here:
//                    it is shown as it is, with a button that opens the form
//                    of its operation.
//   local            optional. Labeled fields the page built itself, in the
//                    shape of the contract: the fields of a config section,
//                    read from the draft document (views/sectionFields.ts). A
//                    section is no node of the analysis, so nothing is asked
//                    of the service for it; the pane shows `local` as it
//                    shows an answer of the route, with the same inputs in
//                    Edit. `nodeId` and `target` are not read while it is set.
//
// When the route does not answer labeled fields (404 `node_not_found`: the
// draft has no such entity; 409 `document_unparsed`: the draft is not a YAML
// mapping; a network failure; an answer that is not the contract) the pane
// falls back to the fields of the analysis node, read-only, and says why.
//
// Every field element carries the document path of its field as `data-path`.
// That is how a selected diagnostic opens its field (lib/fieldFocus.ts,
// FieldFocusScope); the pane unfolds its sections first when one is named.

import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from "react";

import type {
  Catalog,
  EditorMode,
  InspectAction,
  InspectField,
  InspectPayload,
  InspectRow,
  InspectSection,
  OperationCall,
  SessionState,
} from "../lib/editorTypes";
import { isApiRefusal } from "../lib/editorApi";
import { useFieldFocus } from "../lib/fieldFocus";
import { fetchInspect, selectionKey, type InspectSelection } from "../lib/inspectApi";
import { isSuperNodeId, profileIdFromAnyId } from "../lib/supernodes";
import type { AnalysisReport, AnalyzeNode } from "../lib/types";
import type { DetailsTarget } from "./DetailsPane";
import {
  FieldInput,
  FieldValue,
  fieldContext,
  fieldText,
  humanize,
  inferType,
  initialDraft,
  inputKind,
  readDraft,
  type DraftReading,
  type FieldDraft,
} from "./EntityFields";
import "./entityPanel.css";

export interface EntityPanelProps {
  session: SessionState | null;
  mode: EditorMode;
  nodeId: string | null;
  onPreview: (operations: OperationCall[]) => void;
  onOpenOperation: (op: string, args?: Record<string, unknown>) => void;
  target?: DetailsTarget;
  onSelectNode?: (nodeId: string) => void;
  catalog?: Catalog | null;
  local?: InspectPayload | null;
}

// ------------------------------------------------------------------ wording

/** Display names of the analysis node kinds (spec 74) and of the edge kinds
 *  the inspect contract names. An unknown kind is shown as it is named. */
const KIND_LABELS: Record<string, string> = {
  vendor: "Vendor",
  product: "Product",
  pop: "Pop",
  region: "Region",
  calendar: "Calendar",
  pipeline_profile: "Pipeline profile",
  pv_intent: "Intent",
  pv_destination: "Destination",
  pv_outgoing_intent: "Outgoing intent",
  pv_ledger: "Ledger",
  pv_container: "Container",
  pv_posting: "Posting rule",
  pv_transfer: "Asset transfer",
  pv_fee: "Fee",
  pv_settlement_demand: "Settlement demand",
  pv_settlement_policy: "Payment policy",
  product_link: "Product link",
  channel_link: "Channel link",
  role_binding: "Role binding",
  binds_profile: "Profile binding",
  holds_claim_at: "Custodian claim",
  owns: "Ownership",
  in_region: "Region membership",
  uses_calendar: "Calendar use",
};

export function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? kind.replace(/^pv_/, "").replace(/_/g, " ");
}

/** Order of the action groups; a kind the contract adds later comes last. */
const ACTION_KINDS = ["create", "update", "rename", "clone", "kit", "delete"];

// ------------------------------------------------------------ batch building

interface Slot {
  uid: string;
  /** The fields shown together: those of one section, or those of one row. */
  scope: string;
  field: InspectField;
}

const scopeOf = (section: number, row: number | null) =>
  `s${section}:${row === null ? "f" : `r${row}`}`;

const fieldUid = (section: number, row: number | null, index: number, key: string) =>
  `${scopeOf(section, row)}:${index}:${key}`;

/** Every field of the payload, in the order the pane shows them. */
function slotsOf(payload: InspectPayload): Slot[] {
  const slots: Slot[] = [];
  payload.sections.forEach((section, si) => {
    (section.fields ?? []).forEach((field, fi) => {
      slots.push({ uid: fieldUid(si, null, fi, field.key), scope: scopeOf(si, null), field });
    });
    (section.rows ?? []).forEach((row, ri) => {
      (row.fields ?? []).forEach((field, fi) => {
        slots.push({ uid: fieldUid(si, ri, fi, field.key), scope: scopeOf(si, ri), field });
      });
    });
  });
  return slots;
}

function sortedJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(sortedJson).join(",")}]`;
  if (value !== null && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${sortedJson(record[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value ?? null);
}

export interface FormReading {
  /** The batch "Preview changes" sends: one operation per (edit.op, id arguments). */
  operations: OperationCall[];
  changed: number;
  invalid: number;
  readings: Record<string, DraftReading>;
}

/**
 * Read the drafts against the payload: which fields changed, which cannot be
 * read, and the batch the changed ones make.
 *
 * Changed fields are grouped by `edit.op` and the id arguments of
 * `edit.args`; each group is one operation that carries every changed
 * argument. An `edit.args` may also carry a COMPANION: the current value of
 * an argument the operation requires beside the one being changed (the
 * amount of an opening row when its currency changes). A companion is
 * recognised without knowing the operation: it is a key of `edit.args` that
 * is the `edit.arg` of another field shown with this one (same section, or
 * same row) under the same operation. Companions do not tell two operations
 * apart, and a changed value always wins over the companion that repeats the
 * old one, so changing both halves of such a pair sends both new values in
 * one operation.
 */
export function readForm(
  payload: InspectPayload,
  drafts: Record<string, FieldDraft>,
  catalog?: Catalog | null,
): FormReading {
  const slots = slotsOf(payload);
  // scope + operation -> the arguments its fields edit.
  const edited = new Map<string, Set<string>>();
  for (const { scope, field } of slots) {
    if (!field.edit) continue;
    const key = `${scope}\u0000${field.edit.op}`;
    let args = edited.get(key);
    if (!args) edited.set(key, (args = new Set<string>()));
    args.add(field.edit.arg);
  }

  interface Group {
    op: string;
    ids: Record<string, unknown>;
    companions: Record<string, unknown>;
    changes: Record<string, unknown>;
  }
  const readings: Record<string, DraftReading> = {};
  const groups = new Map<string, Group>();
  let changed = 0;
  let invalid = 0;
  for (const { uid, scope, field } of slots) {
    if (!field.edit) continue;
    const reading = readDraft(field, drafts[uid], fieldContext(field, catalog));
    readings[uid] = reading;
    if (reading.state === "invalid") invalid += 1;
    if (reading.state !== "changed") continue;
    changed += 1;
    const siblings = edited.get(`${scope}\u0000${field.edit.op}`) ?? new Set<string>();
    const ids: Record<string, unknown> = {};
    const companions: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(field.edit.args ?? {})) {
      if (key !== field.edit.arg && siblings.has(key)) companions[key] = value;
      else ids[key] = value;
    }
    const groupKey = `${field.edit.op}\u0000${sortedJson(ids)}`;
    let group = groups.get(groupKey);
    if (!group) groups.set(groupKey, (group = { op: field.edit.op, ids, companions: {}, changes: {} }));
    Object.assign(group.companions, companions);
    group.changes[field.edit.arg] = reading.value;
  }
  const operations = [...groups.values()].map((group) => ({
    op: group.op,
    args: { ...group.ids, ...group.companions, ...group.changes },
  }));
  return { operations, changed, invalid, readings };
}

// ------------------------------------------------------------------ fallback

function findAnalysisNode(analysis: AnalysisReport | undefined, nodeId: string): AnalyzeNode | null {
  if (!analysis) return null;
  const lists: (AnalyzeNode[] | undefined)[] = [
    analysis.graph?.nodes,
    analysis.pipeline_aggregate?.nodes,
    ...(analysis.pipeline_views ?? []).map((view) => view.nodes),
  ];
  for (const nodes of lists) {
    const found = nodes?.find((node) => node.id === nodeId);
    if (found) return found;
  }
  return null;
}

/**
 * The node the service is asked about for a selected node, or null when it
 * has none. Every node of the analysis is asked for by its own id. A pipeline
 * supernode is not a node of the analysis (lib/supernodes.ts makes one per
 * collapsed profile): it stands for the pipeline profile node of the topology
 * graph that carries its profile id, when there is exactly one.
 */
export function inspectedNodeId(
  nodeId: string,
  analysis: AnalysisReport | undefined,
): string | null {
  if (!isSuperNodeId(nodeId)) return nodeId;
  const profileId = profileIdFromAnyId(nodeId);
  if (profileId === null) return null;
  const profiles = (analysis?.graph?.nodes ?? []).filter(
    (node) =>
      node.kind === "pipeline_profile" && node.id.slice(node.id.indexOf(":") + 1) === profileId,
  );
  return profiles.length === 1 ? profiles[0].id : null;
}

function attrField(key: string, value: unknown): InspectField {
  return {
    key,
    label: humanize(key),
    value,
    type: inferType(value),
    options: null,
    path: "",
    edit: null,
    help: null,
  };
}

/** The viewer's own fields of the selection, in the shape of the contract,
 *  for when the service has no labeled fields: the attributes of the analysis
 *  node or edge, read-only. */
function fallbackPayload(
  selection: InspectSelection,
  target: DetailsTarget | undefined,
  analysis: AnalysisReport | undefined,
): InspectPayload {
  if (selection.type === "edge") {
    const attrs =
      target && target.kind === "edge" ? target.edge.attrs ?? {} : ({} as Record<string, unknown>);
    return {
      node_id: "",
      kind: selection.kind,
      id: `${selection.source} -> ${selection.target}`,
      title: `${kindLabel(selection.kind)} edge`,
      shape: null,
      sections: [
        {
          title: "Analysis fields",
          fields: [
            attrField("source", selection.source),
            attrField("target", selection.target),
            ...Object.entries(attrs).map(([key, value]) => attrField(key, value)),
          ],
          rows: null,
        },
      ],
      actions: [],
      raw: attrs,
    };
  }
  const node =
    target && target.kind === "node" && target.node.id === selection.nodeId
      ? target.node
      : findAnalysisNode(analysis, selection.nodeId);
  const attrs = node?.attrs ?? {};
  const fields = Object.entries(attrs).map(([key, value]) => attrField(key, value));
  return {
    node_id: selection.nodeId,
    kind: node?.kind ?? "",
    id: selection.nodeId,
    title: node?.label ?? selection.nodeId,
    shape: null,
    sections: fields.length > 0 ? [{ title: "Analysis fields", fields, rows: null }] : [],
    actions: [],
    raw: attrs,
  };
}

interface Failure {
  status: number | null;
  message: string;
}

function failureText(failure: Failure): string {
  if (failure.status === 404) return "The draft has no labeled fields for this selection.";
  return `Labeled fields could not be read: ${failure.message}`;
}

// --------------------------------------------------------------------- state

interface LoadState {
  /** The selection the state belongs to. */
  key: string | null;
  loading: boolean;
  payload: InspectPayload | null;
  failure: Failure | null;
}

const NOTHING: LoadState = { key: null, loading: false, payload: null, failure: null };

export function EntityPanel({
  session,
  mode,
  nodeId,
  onPreview,
  onOpenOperation,
  target,
  onSelectNode,
  catalog = null,
  local = null,
}: EntityPanelProps) {
  const sessionId = session?.session_id ?? null;
  const revision = session?.revision ?? null;

  const edge = !nodeId && target && target.kind === "edge" ? target.edge : null;
  const edgeSource = edge?.source ?? null;
  const edgeTarget = edge?.target ?? null;
  const edgeKind = edge?.kind ?? null;
  // The node the service knows the selected node by; null for a selected node
  // the service cannot inspect, which is then not asked for.
  const inspectId = nodeId ? inspectedNodeId(nodeId, session?.analysis) : null;
  const localKey = local ? `local:${local.node_id}` : null;
  const selection = useMemo<InspectSelection | null>(() => {
    if (localKey) return null;
    if (nodeId) return inspectId ? { type: "node", nodeId: inspectId } : null;
    if (edgeSource !== null && edgeTarget !== null && edgeKind !== null) {
      return { type: "edge", source: edgeSource, target: edgeTarget, kind: edgeKind };
    }
    return null;
  }, [localKey, nodeId, inspectId, edgeSource, edgeTarget, edgeKind]);
  const key = selectionKey(selection);

  const [load, setLoad] = useState<LoadState>(NOTHING);
  const [drafts, setDrafts] = useState<Record<string, FieldDraft>>({});
  const requestSeq = useRef(0);

  useEffect(() => {
    if (!sessionId || !selection || !key) {
      requestSeq.current += 1;
      setLoad(NOTHING);
      setDrafts({});
      return;
    }
    // Only the newest request may answer: a slow answer for an earlier
    // selection or revision is dropped.
    const mine = ++requestSeq.current;
    setLoad((prev) =>
      prev.key === key
        ? { ...prev, loading: true }
        : { key, loading: true, payload: null, failure: null },
    );
    fetchInspect(sessionId, selection).then(
      (payload) => {
        if (requestSeq.current !== mine) return;
        setLoad({ key, loading: false, payload, failure: null });
        setDrafts({});
      },
      (err: unknown) => {
        if (requestSeq.current !== mine) return;
        setLoad({
          key,
          loading: false,
          payload: null,
          failure: {
            status: isApiRefusal(err) ? err.status : null,
            message: err instanceof Error ? err.message : String(err),
          },
        });
        setDrafts({});
      },
    );
    return () => {
      // A later effect or the unmount makes this request stale.
      if (requestSeq.current === mine) requestSeq.current += 1;
    };
    // `selection` is rebuilt only when `key` changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId, revision, key]);

  // What was typed for one section is not carried to another, nor to another
  // revision of the draft.
  useEffect(() => {
    if (localKey) setDrafts({});
  }, [localKey, revision]);

  // A draft belongs to the selection it was typed for.
  const current = load.key === key ? load : NOTHING;
  const fetched = local ?? current.payload;
  const analysis = session?.analysis;
  const fallback = useMemo(
    () => (selection && !fetched ? fallbackPayload(selection, target, analysis) : null),
    [selection, fetched, target, analysis],
  );
  const payload = fetched ?? fallback;
  const editing = mode === "edit" && fetched !== null;
  const form = useMemo(
    () => (fetched ? readForm(fetched, drafts, catalog) : null),
    [fetched, drafts, catalog],
  );
  const formId = useId();

  // A diagnostic that names a field of this entity opens it (lib/fieldFocus.ts;
  // FieldFocusScope marks and focuses the field by its `data-path`). A section
  // the author folded would hide it, so every section is unfolded first.
  const rootRef = useRef<HTMLDivElement>(null);
  const focus = useFieldFocus(local ? local.node_id : nodeId);
  const focusNonce = focus?.nonce ?? null;
  useEffect(() => {
    if (focusNonce === null) return;
    rootRef.current
      ?.querySelectorAll<HTMLDetailsElement>("details.wb-entity-fold:not([open])")
      .forEach((fold) => {
        fold.open = true;
      });
  }, [focusNonce, fetched]);

  if (!session) return null;

  const rootProps = {
    ref: rootRef,
    className: "wb-entity-panel",
    "data-testid": "entity-panel",
    "data-mode": mode,
    "data-node-id": local ? local.node_id : (nodeId ?? ""),
    "data-revision": session.revision,
  };

  if ((!selection && !local) || !payload) {
    return <div {...rootProps} data-state="empty" />;
  }

  const state = fetched ? "ready" : current.failure ? "fallback" : "loading";
  const touched = Object.keys(drafts).length > 0;

  const submit = (ev: FormEvent) => {
    ev.preventDefault();
    if (!form || form.changed === 0 || form.invalid > 0) return;
    onPreview(form.operations);
  };

  const renderField = (field: InspectField, uid: string) => {
    const editable = editing && field.edit !== null && field.edit !== undefined;
    const reading = form?.readings[uid];
    const changed = reading?.state === "changed";
    const invalid = reading?.state === "invalid";
    const inputId = `${formId}-${uid}`;
    const context = editable ? fieldContext(field, catalog) : null;
    const kind = editable ? inputKind(field, context) : null;
    // The generated controls and the read-only value with its button are
    // blocks of several controls: no single input for the label to point at.
    const block = kind === "structured" || kind === "form";
    const classes = [
      "wb-entity-field",
      editable ? "wb-entity-field-editable" : "",
      kind === "structured" ? "wb-entity-field-structured" : "",
      changed ? "wb-entity-field-changed" : "",
      invalid ? "wb-entity-field-invalid" : "",
    ]
      .filter(Boolean)
      .join(" ");
    const changedMark = changed && (
      <span className="wb-entity-changed-mark" title="Changed; not previewed yet">
        {" "}
        ●
      </span>
    );
    return (
      <div
        key={uid}
        className={classes}
        data-testid="entity-field"
        data-key={field.key}
        data-type={field.type}
        data-path={field.path || undefined}
        data-editable={editable ? "true" : "false"}
        data-changed={changed ? "true" : "false"}
        data-input={kind ?? undefined}
      >
        {editable && !block ? (
          <label
            className="wb-entity-field-label"
            data-testid="entity-field-label"
            htmlFor={inputId}
            title={field.help ?? field.path ?? undefined}
          >
            {field.label}
            {changedMark}
          </label>
        ) : editable ? (
          <span
            className="wb-entity-field-label"
            data-testid="entity-field-label"
            title={field.help ?? field.path ?? undefined}
          >
            {field.label}
            {changedMark}
          </span>
        ) : (
          <span
            className="wb-entity-field-label"
            data-testid="entity-field-label"
            title={field.help ?? field.path ?? undefined}
          >
            {field.label}
          </span>
        )}
        <div className="wb-entity-field-value" data-testid="entity-field-value" title={field.path || undefined}>
          {editable ? (
            <>
              <FieldInput
                field={field}
                inputId={inputId}
                context={context}
                errors={reading?.state === "invalid" ? reading.errors : undefined}
                draft={drafts[uid] ?? initialDraft(field, context)}
                onChange={(draft) => setDrafts((prev) => ({ ...prev, [uid]: draft }))}
                onOpenForm={() => {
                  if (!field.edit) return;
                  const held = field.value === null || field.value === undefined ? {} : { [field.edit.arg]: field.value };
                  onOpenOperation(field.edit.op, { ...(field.edit.args ?? {}), ...held });
                }}
              />
              {changed && (
                <span className="wb-entity-was" data-testid="entity-field-was">
                  was {fieldText(field)}
                </span>
              )}
              {invalid && reading?.state === "invalid" && (
                <span className="wb-entity-error" data-testid="entity-field-error">
                  {reading.error}
                </span>
              )}
            </>
          ) : (
            <FieldValue field={field} />
          )}
        </div>
        {/* Always in the flow, focused or not: a line that came and went with
            the focus moved everything under it between the press and the
            release of a click, and the click was lost. */}
        {editable && field.help && (
          <span className="wb-entity-help" data-testid="entity-field-help">
            {field.help}
          </span>
        )}
      </div>
    );
  };

  const renderActions = (actions: InspectAction[] | undefined, where: string) => {
    if (!editing || !actions || actions.length === 0) return null;
    const kinds = [
      ...ACTION_KINDS.filter((kind) => actions.some((a) => a.kind === kind)),
      ...[...new Set(actions.map((a) => a.kind))].filter((kind) => !ACTION_KINDS.includes(kind)),
    ];
    return (
      <div className="wb-entity-actions" data-testid={`entity-actions-${where}`}>
        {kinds.map((kind) => (
          <span key={kind} className="wb-entity-action-group" data-kind={kind}>
            {actions
              .filter((action) => action.kind === kind)
              .map((action, idx) => (
                <button
                  key={`${action.op}-${idx}`}
                  type="button"
                  className={kind === "delete" ? "wb-btn-danger" : undefined}
                  data-testid="entity-action"
                  data-op={action.op}
                  data-kind={action.kind}
                  title={`${action.op}: opens the form; the preview shows the change`}
                  onClick={() => onOpenOperation(action.op, { ...(action.args ?? {}) })}
                >
                  {action.label}
                </button>
              ))}
          </span>
        ))}
      </div>
    );
  };

  const renderRow = (row: InspectRow, si: number, ri: number) => (
    <div
      key={`r${ri}`}
      className="wb-entity-row"
      data-testid="entity-row"
      data-node-id={row.node_id ?? ""}
    >
      <div className="wb-entity-row-head">
        {row.node_id && onSelectNode ? (
          <button
            type="button"
            className="wb-entity-row-link"
            data-testid="entity-row-link"
            title={`Select ${row.node_id}`}
            onClick={() => onSelectNode(row.node_id as string)}
          >
            {row.title}
          </button>
        ) : (
          <span className="wb-entity-row-title" data-testid="entity-row-title">
            {row.title}
          </span>
        )}
        {renderActions(row.actions, "row")}
      </div>
      {(row.fields ?? []).length > 0 && (
        <div className="wb-entity-fields">
          {(row.fields ?? []).map((field, fi) => renderField(field, fieldUid(si, ri, fi, field.key)))}
        </div>
      )}
    </div>
  );

  const renderSection = (section: InspectSection, si: number) => {
    const fields = section.fields ?? [];
    const rows = section.rows ?? null;
    return (
      <section
        key={`s${si}`}
        className="wb-entity-section"
        data-testid="entity-section"
        data-title={section.title}
      >
        {/* Open by default; the author may fold a long section away. */}
        <details open className="wb-entity-fold">
          <summary>
            <h4>
              {section.title}
              {rows && <span className="wb-entity-count"> ({rows.length})</span>}
            </h4>
          </summary>
          {fields.length > 0 && (
            <div className="wb-entity-fields">
              {fields.map((field, fi) => renderField(field, fieldUid(si, null, fi, field.key)))}
            </div>
          )}
          {rows && rows.length > 0 && (
            <div className="wb-entity-rows">{rows.map((row, ri) => renderRow(row, si, ri))}</div>
          )}
          {fields.length === 0 && (!rows || rows.length === 0) && (
            <div className="wb-entity-none">None authored.</div>
          )}
        </details>
      </section>
    );
  };

  // While the first answer is on its way the pane shows the header only, so
  // the analysis fields do not flash before the labeled ones replace them.
  const body =
    state === "loading" ? null : (
      <>
        {payload.sections.map(renderSection)}
        {renderActions(payload.actions, "entity")}
      </>
    );

  return (
    <div {...rootProps} data-state={state} data-kind={payload.kind}>
      <header className="wb-entity-header" data-testid="entity-header">
        {payload.kind && (
          <span className="wb-kind-tag" data-testid="entity-kind" title={payload.kind}>
            {kindLabel(payload.kind)}
          </span>
        )}
        <h3 data-testid="entity-title">{payload.title}</h3>
        <code className="wb-entity-id" data-testid="entity-id">
          {payload.id}
        </code>
      </header>
      {payload.shape && (
        <div
          className="wb-entity-shape"
          data-testid="entity-shape"
          data-kit={payload.shape.kit}
          title={payload.shape.why}
        >
          <span className="wb-entity-shape-label">{payload.shape.label}</span>
          {" · "}
          <code>{payload.shape.kit}</code>
        </div>
      )}
      {state === "loading" && (
        <div className="wb-entity-note" data-testid="entity-loading">
          Reading labeled fields…
        </div>
      )}
      {state === "fallback" && current.failure && (
        <div
          className="wb-entity-note"
          data-testid="entity-fallback"
          data-status={current.failure.status ?? ""}
        >
          {failureText(current.failure)} Showing the fields of the analysis graph
          {mode === "edit" ? "; use the Operations menu to change this entity." : "."}
        </div>
      )}
      {editing ? (
        <form className="wb-entity-form" data-testid="entity-form" onSubmit={submit} noValidate>
          {body}
          <div className="wb-entity-formbar">
            <button
              type="submit"
              className="wb-btn-primary"
              data-testid="entity-preview"
              disabled={!form || form.changed === 0 || form.invalid > 0}
              title="Preview the changed fields as one batch; nothing changes until Confirm"
            >
              Preview changes{form && form.changed > 0 ? ` (${form.changed})` : ""}
            </button>
            <button
              type="button"
              data-testid="entity-reset"
              disabled={!touched}
              onClick={() => setDrafts({})}
            >
              Reset
            </button>
            <span className="wb-entity-batch" data-testid="entity-batch-summary">
              {form && form.invalid > 0
                ? `${form.invalid} field${form.invalid === 1 ? "" : "s"} cannot be read`
                : form && form.changed > 0
                  ? `${form.operations.length} operation${form.operations.length === 1 ? "" : "s"}: ${form.operations
                      .map((call) => call.op)
                      .join(", ")}`
                  : "No changes"}
            </span>
          </div>
        </form>
      ) : (
        body
      )}
      <details className="wb-entity-raw" data-testid="entity-raw">
        <summary>{local ? "Raw section of the draft" : "Raw analysis payload"}</summary>
        <pre data-testid="entity-raw-json">{JSON.stringify(payload.raw ?? {}, null, 2)}</pre>
      </details>
    </div>
  );
}
