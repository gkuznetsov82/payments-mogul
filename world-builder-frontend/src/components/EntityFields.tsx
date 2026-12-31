// Labeled fields of the inspect payload (`GET /session/{id}/inspect`,
// engine/world_builder/editor/inspect.py): how one field is shown read-only,
// which input it becomes in Edit, and how what was typed is read back.
//
// Nothing here knows the config schema. A field says its own type, its
// options and the operation that changes it; this file only turns that into
// text, an input and a value. The only checks are that what was typed can be
// read as the declared type; every world rule is the service's.
//
// A field whose value is an object or a list (a friction range, the
// destinations of an intent, a role selector, a coding table) is edited with
// the generated controls of the operation forms (components/forms/
// SchemaFields.tsx): its shape is the schema the catalog publishes for the
// argument its edit hint names (`edit.op`, `edit.arg`). Forms are structured
// at every depth (ADR-0012 decision 26): a raw JSON input is rendered only
// for a schema the catalog marks `x-open-shape`. A field the catalog
// publishes no shape for has no input here: it is shown as it is, with a
// button that opens the operation's form.

import { controlOf } from "../lib/catalogSchema";
import type { ArgumentSchema, Catalog, InspectField, ReferenceIndex } from "../lib/editorTypes";
import {
  groupFrame,
  groupFromValue,
  parseNumber,
  readField,
  stateFromValue,
  type FieldState,
  type FormReport,
  type RuntimeFrame,
} from "../lib/formState";
import { Field, FormEnvContext, type FormEnv } from "./forms/SchemaFields";

// ------------------------------------------------------------------ helpers

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `{amount, currency}`, the money object of chapter 40. */
export function isMoneyObject(value: unknown): value is { amount: unknown; currency?: unknown } {
  return isPlainObject(value) && "amount" in value;
}

function canonical(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonical);
  if (isPlainObject(value)) {
    const out: Record<string, unknown> = {};
    for (const key of Object.keys(value).sort()) out[key] = canonical(value[key]);
    return out;
  }
  return value === undefined ? null : value;
}

/** Deep equality of two JSON values; the key order of an object does not count. */
export function sameValue(a: unknown, b: unknown): boolean {
  return JSON.stringify(canonical(a)) === JSON.stringify(canonical(b));
}

/** A config key as a label, for a field that carries none: `product_class` -> `Product class`. */
export function humanize(key: string): string {
  const words = key.replace(/[_.]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : key;
}

// ------------------------------------------------------------- read-only text

function scalarText(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "string") return value === "" ? '""' : value;
  if (typeof value === "number") return String(value);
  return compactText(value);
}

/** A list or an object on one line: `a, b` and `key: value · key: value`. */
export function compactText(value: unknown, depth = 0): string {
  if (value === null || value === undefined) return "—";
  if (Array.isArray(value)) {
    if (value.length === 0) return "none";
    return value
      .map((item) => (isPlainObject(item) || Array.isArray(item) ? `(${compactText(item, depth + 1)})` : scalarText(item)))
      .join(", ");
  }
  if (isPlainObject(value)) {
    const entries = Object.entries(value);
    if (entries.length === 0) return "none";
    if (depth >= 2) return JSON.stringify(value);
    return entries
      .map(([key, item]) =>
        `${key}: ${isPlainObject(item) || Array.isArray(item) ? `(${compactText(item, depth + 1)})` : scalarText(item)}`,
      )
      .join(" · ");
  }
  return scalarText(value);
}

export function moneyText(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (isMoneyObject(value)) {
    const amount = value.amount === null || value.amount === undefined ? "—" : String(value.amount);
    return typeof value.currency === "string" && value.currency ? `${amount} ${value.currency}` : amount;
  }
  return scalarText(value);
}

/** A value that addresses something: an id, or the ids of a composite
 *  address (`{vendor_id, product_id}`) joined as `vendor / product`. */
export function refText(value: unknown): string {
  if (isPlainObject(value)) {
    const parts = Object.values(value);
    if (parts.length > 0 && parts.every((part) => typeof part === "string" || typeof part === "number")) {
      return parts.map(String).join(" / ");
    }
  }
  return scalarText(value);
}

/** The value of a field as one line of read-only text, by its declared type. */
export function fieldText(field: Pick<InspectField, "type" | "value">): string {
  const { value } = field;
  if (value === null || value === undefined) return "—";
  switch (field.type) {
    case "money":
      return moneyText(value);
    case "boolean":
      return typeof value === "boolean" ? (value ? "yes" : "no") : scalarText(value);
    case "list":
    case "object":
      return compactText(value);
    case "ref":
      return refText(value);
    default:
      return scalarText(value);
  }
}

/** The declared type of a field, or the type its value has when it declares none we know. */
export function inferType(value: unknown): string {
  if (typeof value === "boolean") return "boolean";
  if (typeof value === "number") return Number.isInteger(value) ? "integer" : "number";
  if (Array.isArray(value)) return "list";
  if (isPlainObject(value)) return "object";
  return "string";
}

/** Read-only value of one field. A list is shown item by item, so a list of
 *  needs or codes stays readable in a narrow pane. */
export function FieldValue({ field }: { field: InspectField }) {
  const { value } = field;
  if (value === null || value === undefined) {
    return (
      <span className="wb-entity-unset" title="Not authored">
        —
      </span>
    );
  }
  if (field.type === "list" && Array.isArray(value) && value.length > 0) {
    const scalars = value.every((item) => !isPlainObject(item) && !Array.isArray(item));
    if (scalars) {
      return (
        <span className="wb-entity-chips">
          {value.map((item, idx) => (
            <span key={idx} className="wb-entity-chip">
              {scalarText(item)}
            </span>
          ))}
        </span>
      );
    }
    // A list of objects (destinations, served needs): each item key by key.
    return (
      <ul className="wb-entity-list">
        {value.map((item, idx) => (
          <li key={idx}>
            {isPlainObject(item)
              ? Object.entries(item).map(([key, part]) => (
                  <span key={key} className="wb-entity-subline">
                    <span className="wb-entity-subkey">{key}</span> {compactText(part, 1)}
                  </span>
                ))
              : compactText(item, 1)}
          </li>
        ))}
      </ul>
    );
  }
  if (field.type === "object" && isPlainObject(value) && Object.keys(value).length > 0) {
    const entries = Object.entries(value);
    // A small flat object (a selector, a min-max range) reads on one line.
    if (entries.length <= 2 && entries.every(([, item]) => !isPlainObject(item) && !Array.isArray(item))) {
      return (
        <span className="wb-entity-inline">
          {entries.map(([key, item], idx) => (
            <span key={key}>
              {idx > 0 && " · "}
              <span className="wb-entity-subkey">{key}</span> {scalarText(item)}
            </span>
          ))}
        </span>
      );
    }
    return (
      <ul className="wb-entity-list">
        {Object.entries(value).map(([key, item]) => (
          <li key={key}>
            <span className="wb-entity-subkey">{key}</span> {compactText(item, 1)}
          </li>
        ))}
      </ul>
    );
  }
  return <>{fieldText(field)}</>;
}

// -------------------------------------------------------------------- inputs

export type InputKind =
  | "text"
  | "number"
  | "integer"
  | "boolean"
  | "money"
  | "select"
  | "multi"
  /** The generated controls of the argument's schema: groups, rows, pickers. */
  | "structured"
  /** A raw JSON input: only for a schema marked `x-open-shape`. */
  | "json"
  /** No input in the pane: the value, and a button that opens the form. */
  | "form";

/** What the user has typed for one field; `text` holds `true` / `false` for a
 *  checkbox, the option index for a select, and the chosen values as JSON for
 *  a list with options. A structured field holds the state of its generated
 *  controls instead. */
export interface FieldDraft {
  text: string;
  currency: string;
  state?: FieldState;
}

function optionsOf(field: InspectField): unknown[] {
  return Array.isArray(field.options) ? field.options : [];
}

/** What the catalog says about the argument a field's edit hint names: the
 *  schema of the argument, and the operation's other arguments as the hint
 *  gives them (the ids that address the entity), which the pickers and the
 *  conditions of the schema read. */
export interface FieldContext {
  schema: ArgumentSchema;
  /** The schema as the pane shows it: the pane has the field's own help. */
  shown: ArgumentSchema;
  frames: RuntimeFrame[];
  references: ReferenceIndex | null;
  suggestedIds: Record<string, string> | null;
}

const contexts = new WeakMap<InspectField, { catalog: Catalog; context: FieldContext | null }>();

/** The catalog's shape for a field, or null when it publishes none (no
 *  catalog yet, a field with no edit hint, an operation or an argument the
 *  catalog does not have). */
export function fieldContext(field: InspectField, catalog: Catalog | null | undefined): FieldContext | null {
  if (!catalog || !field.edit) return null;
  const cached = contexts.get(field);
  if (cached && cached.catalog === catalog) return cached.context;
  const { op, arg, args } = field.edit;
  const entry = [...catalog.operations, ...catalog.kits].find((e) => e.name === op);
  const schema = entry?.arguments.properties?.[arg];
  let context: FieldContext | null = null;
  if (entry && schema) {
    const { description: _description, ...shown } = schema;
    context = {
      schema,
      shown,
      frames: [groupFrame(entry.arguments, groupFromValue(entry.arguments, args ?? {}, true))],
      references: catalog.helpers?.references ?? null,
      suggestedIds: catalog.helpers?.suggested_ids ?? null,
    };
  }
  contexts.set(field, { catalog, context });
  return context;
}

/** The input of a field whose value is an object or a list: the generated
 *  controls of its schema, the raw input of an open shape, or none. */
function nestedKind(context: FieldContext | null | undefined): InputKind {
  if (!context) return "form";
  const control = controlOf(context.schema);
  if (control === "json") return "json";
  return control === "?" ? "form" : "structured";
}

export function inputKind(field: InspectField, context?: FieldContext | null): InputKind {
  switch (field.type) {
    case "boolean":
      return "boolean";
    case "number":
      return "number";
    case "integer":
      return "integer";
    case "money":
      return "money";
    case "enum":
      return optionsOf(field).length > 0 ? "select" : "text";
    case "ref":
      if (optionsOf(field).length > 0) return "select";
      // With nothing to choose from, a reference that is an object in the
      // catalog (a product with its vendor) takes the controls of that
      // object; a reference that is one id is typed.
      return context && controlOf(context.schema) === "group" ? "structured" : "text";
    case "list": {
      // A list of declared values is a set of checkboxes; any other list
      // takes the controls of its schema.
      const scalarItems =
        field.value === null ||
        field.value === undefined ||
        (Array.isArray(field.value) && field.value.every((item) => !isPlainObject(item) && !Array.isArray(item)));
      return optionsOf(field).length > 0 && scalarItems ? "multi" : nestedKind(context);
    }
    case "object":
      return nestedKind(context);
    case "string":
      return "text";
    default:
      return isPlainObject(field.value) || Array.isArray(field.value) ? nestedKind(context) : "text";
  }
}

const initialStates = new WeakMap<InspectField, { schema: ArgumentSchema; state: FieldState }>();

/** The state of a structured field's controls as authored. One state per
 *  field and schema: its rows keep their identity from one render to the next. */
export function structuredInitial(field: InspectField, context: FieldContext): FieldState {
  const cached = initialStates.get(field);
  if (cached && cached.schema === context.schema) return cached.state;
  // A group that is not authored starts as not added.
  const state = stateFromValue(context.schema, field.value, !isUnset(field.value));
  initialStates.set(field, { schema: context.schema, state });
  return state;
}

/** The options of a select: the declared ones, and the authored value first
 *  when it is not among them (the service decides whether it may stay). */
export function selectOptions(field: InspectField): unknown[] {
  const options = optionsOf(field);
  const { value } = field;
  if (value === null || value === undefined) return options;
  return options.some((option) => sameValue(option, value)) ? options : [value, ...options];
}

const isUnset = (value: unknown) => value === null || value === undefined;

export function initialDraft(field: InspectField, context?: FieldContext | null): FieldDraft {
  const { value } = field;
  switch (inputKind(field, context)) {
    case "structured":
      return { text: "", currency: "", state: structuredInitial(field, context as FieldContext) };
    case "form":
      return { text: "", currency: "" };
    case "boolean":
      return { text: value === true ? "true" : "false", currency: "" };
    case "money":
      if (isMoneyObject(value)) {
        return {
          text: isUnset(value.amount) ? "" : String(value.amount),
          currency: typeof value.currency === "string" ? value.currency : "",
        };
      }
      return { text: isUnset(value) ? "" : String(value), currency: "" };
    case "select": {
      if (isUnset(value)) return { text: "", currency: "" };
      const idx = selectOptions(field).findIndex((option) => sameValue(option, value));
      return { text: idx >= 0 ? String(idx) : "", currency: "" };
    }
    case "multi":
      return { text: JSON.stringify(Array.isArray(value) ? value : []), currency: "" };
    case "json":
      return { text: isUnset(value) ? "" : jsonText(value), currency: "" };
    default:
      return { text: isUnset(value) ? "" : String(value), currency: "" };
  }
}

/** JSON to type into: a small value on one line, anything longer indented. */
export function jsonText(value: unknown): string {
  const line = JSON.stringify(value);
  return line.length <= 40 ? line : JSON.stringify(value, null, 2);
}

/** The values a list-with-options draft has chosen. */
export function chosenValues(draft: FieldDraft): unknown[] {
  try {
    const parsed: unknown = JSON.parse(draft.text);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

/** A string that reads better in a multi-line box than in one line. */
export function isLongText(text: string): boolean {
  return text.length > 44 || text.includes("\n");
}

export type DraftReading =
  | { state: "unchanged" }
  | { state: "changed"; value: unknown }
  /** `errors`: for a structured field, why each of its controls cannot be
   *  read, by the path of the control. */
  | { state: "invalid"; error: string; errors?: Record<string, string> };

const EMPTY_HINT = "Give a value. An empty field is not sent; Reset keeps the authored value.";

/** What the generated controls of a structured field hold, against the
 *  authored value. */
function readStructured(field: InspectField, draft: FieldDraft, context: FieldContext): DraftReading {
  const initial = structuredInitial(field, context);
  const state = draft.state ?? initial;
  if (state === initial) return { state: "unchanged" };
  const path = field.edit?.arg ?? field.key;
  const report: FormReport = { errors: {}, warnings: [] };
  const result = readField(context.schema, state, context.frames, path, report);
  const errors = Object.entries(report.errors);
  if (errors.length > 0) {
    const [at, why] = errors[0];
    const more = errors.length > 1 ? ` (and ${errors.length - 1} more)` : "";
    return { state: "invalid", error: `${at}: ${why}${more}`, errors: report.errors };
  }
  const original = field.value;
  if (!result.given) return isUnset(original) ? { state: "unchanged" } : { state: "invalid", error: EMPTY_HINT };
  // What the controls read back for the authored value is the authored
  // value, also where the document holds a number as text reads it.
  const quiet: FormReport = { errors: {}, warnings: [] };
  const authored = readField(context.schema, initial, context.frames, path, quiet);
  if (sameValue(result.value, original) || (authored.given && sameValue(result.value, authored.value))) {
    return { state: "unchanged" };
  }
  return { state: "changed", value: result.value };
}

/** What a draft means against the authored value: nothing, a new value, or
 *  text that cannot be read as the field's type. */
export function readDraft(
  field: InspectField,
  draft: FieldDraft | undefined,
  context?: FieldContext | null,
): DraftReading {
  if (!draft) return { state: "unchanged" };
  const original = field.value;
  const kind = inputKind(field, context);
  if (kind === "form") return { state: "unchanged" };
  if (kind === "structured") return readStructured(field, draft, context as FieldContext);
  const start = initialDraft(field, context);
  if (draft.text === start.text && draft.currency === start.currency) return { state: "unchanged" };
  const raw = draft.text.trim();
  let value: unknown;

  switch (kind) {
    case "boolean":
      value = draft.text === "true";
      // An unauthored flag shows unchecked; leaving it unchecked changes nothing.
      if (isUnset(original) && value === false) return { state: "unchanged" };
      break;
    case "money": {
      const currency = draft.currency.trim();
      if (raw === "") {
        if (isUnset(original) && currency === "") return { state: "unchanged" };
        return {
          state: "invalid",
          error: currency !== "" && isUnset(original) ? "Give an amount with the currency." : EMPTY_HINT,
        };
      }
      const amount = parseNumber(raw);
      if (amount === null) return { state: "invalid", error: "Not a number." };
      // The catalog says which forms the argument takes: a number or a
      // money object, or the object alone. For the object alone an amount
      // with no currency is `{amount}`, never the bare number.
      const objectOnly = context ? controlOf(context.schema) === "group" : false;
      if (objectOnly && currency === "" && (context?.schema.required ?? []).includes("currency")) {
        return { state: "invalid", error: "Give a currency." };
      }
      value = currency !== "" ? { amount, currency } : objectOnly ? { amount } : amount;
      // `120` and `120.00` are the same authored amount.
      if (isMoneyObject(original) && isMoneyObject(value)) {
        if (Number(original.amount) === amount && (original.currency ?? "") === currency) {
          return { state: "unchanged" };
        }
      }
      break;
    }
    case "number":
    case "integer": {
      if (raw === "") return isUnset(original) ? { state: "unchanged" } : { state: "invalid", error: EMPTY_HINT };
      const n = parseNumber(raw);
      if (n === null) return { state: "invalid", error: "Not a number." };
      if (kind === "integer" && !Number.isInteger(n)) return { state: "invalid", error: "Not a whole number." };
      value = n;
      break;
    }
    case "select": {
      if (raw === "") return isUnset(original) ? { state: "unchanged" } : { state: "invalid", error: EMPTY_HINT };
      const options = selectOptions(field);
      const idx = Number(raw);
      if (!Number.isInteger(idx) || idx < 0 || idx >= options.length) {
        return { state: "invalid", error: "Not one of the listed values." };
      }
      value = options[idx];
      break;
    }
    case "multi":
      value = chosenValues(draft);
      // An unauthored list with nothing chosen is not a change.
      if (isUnset(original) && (value as unknown[]).length === 0) return { state: "unchanged" };
      break;
    case "json": {
      if (raw === "") return isUnset(original) ? { state: "unchanged" } : { state: "invalid", error: EMPTY_HINT };
      try {
        value = JSON.parse(raw);
      } catch (exc) {
        return { state: "invalid", error: `Not valid JSON: ${exc instanceof Error ? exc.message : String(exc)}` };
      }
      break;
    }
    default:
      if (raw === "") return isUnset(original) ? { state: "unchanged" } : { state: "invalid", error: EMPTY_HINT };
      value = raw;
  }
  if (sameValue(value, original)) return { state: "unchanged" };
  return { state: "changed", value };
}

function optionLabel(option: unknown): string {
  if (typeof option === "string") return option;
  if (option === null || option === undefined) return "—";
  if (typeof option === "number" || typeof option === "boolean") return String(option);
  return refText(option);
}

export interface FieldInputProps {
  field: InspectField;
  draft: FieldDraft;
  /** `id` of the main input, for the label's `htmlFor`. */
  inputId: string;
  onChange: (draft: FieldDraft) => void;
  /** The catalog's shape for the field (`fieldContext`). */
  context?: FieldContext | null;
  /** A structured field: why each control cannot be read, by its path. */
  errors?: Record<string, string>;
  /** A field with no input here: open the form of its operation. */
  onOpenForm?: () => void;
}

const NO_IDS: ReadonlySet<string> = new Set();

/** The input of one editable field. `data-testid` is `entity-input-<key>`;
 *  the currency of a money field is `entity-input-<key>-currency`. A
 *  structured field is a block with that test id (`data-control=
 *  "structured"`) that holds the generated controls, each named by its path
 *  from the argument (`destinations.0.destination_role`). */
export function FieldInput({ field, draft, inputId, onChange, context, errors, onOpenForm }: FieldInputProps) {
  const testId = `entity-input-${field.key}`;
  const kind = inputKind(field, context);
  const set = (text: string) => onChange({ ...draft, text });
  switch (kind) {
    case "structured": {
      const shape = context as FieldContext;
      const path = field.edit?.arg ?? field.key;
      const env: FormEnv = {
        formId: inputId,
        references: shape.references,
        suggestedIds: shape.suggestedIds,
        taken: NO_IDS,
        errors: errors ?? {},
        asked: {},
        touch: () => {},
        chooseCandidate: () => {},
      };
      const authored = field.value !== null && field.value !== undefined;
      return (
        <div className="wb-entity-structured" data-testid={testId} data-control="structured" data-arg={path}>
          <FormEnvContext.Provider value={env}>
            <Field
              name={path}
              path={path}
              uid="v"
              schema={shape.shown}
              state={draft.state ?? structuredInitial(field, shape)}
              frames={shape.frames}
              required={null}
              // An authored group cannot be taken away here (that is the
              // operation's `clear`); one that is not authored can be added.
              fixed={authored}
              onChange={(next) => onChange({ ...draft, state: next })}
            />
          </FormEnvContext.Provider>
        </div>
      );
    }
    case "form":
      return (
        <span className="wb-entity-inform" data-testid={testId} data-control="form">
          <FieldValue field={field} />
          <button
            type="button"
            className="wb-entity-open-form"
            data-testid={`${testId}-open`}
            title={`${field.edit?.op ?? "the operation"}: opens the form; the preview shows the change`}
            onClick={() => onOpenForm?.()}
          >
            Edit in the operation form
          </button>
        </span>
      );
    case "boolean":
      return (
        <label className="wb-entity-check">
          <input
            id={inputId}
            type="checkbox"
            data-testid={testId}
            checked={draft.text === "true"}
            onChange={(e) => set(e.target.checked ? "true" : "false")}
          />
          <span>{draft.text === "true" ? "yes" : "no"}</span>
        </label>
      );
    case "number":
    case "integer":
      // A text input: what is typed is what is held, so text that is not a
      // number is reported and not read as an empty box.
      return (
        <input
          id={inputId}
          type="text"
          inputMode={kind === "integer" ? "numeric" : "decimal"}
          autoComplete="off"
          spellCheck={false}
          data-testid={testId}
          value={draft.text}
          onChange={(e) => set(e.target.value)}
        />
      );
    case "money":
      return (
        <span className="wb-entity-money">
          <input
            id={inputId}
            type="text"
            inputMode="decimal"
            autoComplete="off"
            spellCheck={false}
            data-testid={testId}
            aria-label={`${field.label} amount`}
            value={draft.text}
            onChange={(e) => set(e.target.value)}
          />
          <input
            type="text"
            data-testid={`${testId}-currency`}
            aria-label={`${field.label} currency`}
            placeholder="currency"
            value={draft.currency}
            onChange={(e) => onChange({ ...draft, currency: e.target.value })}
          />
        </span>
      );
    case "select": {
      const options = selectOptions(field);
      const unset = field.value === null || field.value === undefined;
      return (
        <select id={inputId} data-testid={testId} value={draft.text} onChange={(e) => set(e.target.value)}>
          {unset && <option value="">— not set —</option>}
          {options.map((option, idx) => (
            <option key={idx} value={String(idx)}>
              {optionLabel(option)}
            </option>
          ))}
        </select>
      );
    }
    case "multi": {
      const chosen = chosenValues(draft);
      const has = (option: unknown) => chosen.some((item) => sameValue(item, option));
      // Every declared value, and any authored value that is not declared.
      const options = [
        ...optionsOf(field),
        ...chosen.filter((item) => !optionsOf(field).some((option) => sameValue(option, item))),
      ];
      const toggle = (option: unknown, on: boolean) =>
        set(JSON.stringify(on ? [...chosen, option] : chosen.filter((item) => !sameValue(item, option))));
      return (
        <span className="wb-entity-multi" id={inputId} data-testid={testId} role="group" aria-label={field.label}>
          {options.map((option, idx) => (
            <label key={idx} className="wb-entity-check">
              <input
                type="checkbox"
                data-testid={`${testId}-option`}
                data-value={optionLabel(option)}
                checked={has(option)}
                onChange={(e) => toggle(option, e.target.checked)}
              />
              <span>{optionLabel(option)}</span>
            </label>
          ))}
        </span>
      );
    }
    case "json":
      // The one raw input: a value whose shape chapter 40 leaves open.
      return (
        <textarea
          id={inputId}
          data-testid={testId}
          data-open-shape="true"
          spellCheck={false}
          rows={Math.min(12, Math.max(2, draft.text.split("\n").length))}
          value={draft.text}
          onChange={(e) => set(e.target.value)}
        />
      );
    default:
      if (isLongText(typeof field.value === "string" ? field.value : "")) {
        return (
          <textarea
            id={inputId}
            className="wb-entity-longtext"
            data-testid={testId}
            spellCheck={false}
            rows={3}
            value={draft.text}
            onChange={(e) => set(e.target.value)}
          />
        );
      }
      return (
        <input
          id={inputId}
          type="text"
          data-testid={testId}
          spellCheck={false}
          value={draft.text}
          onChange={(e) => set(e.target.value)}
        />
      );
  }
}
