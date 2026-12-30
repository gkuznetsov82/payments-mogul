// Labeled fields of the inspect payload (`GET /session/{id}/inspect`,
// engine/world_builder/editor/inspect.py): how one field is shown read-only,
// which input it becomes in Edit, and how what was typed is read back.
//
// Nothing here knows the config schema. A field says its own type, its
// options and the operation that changes it; this file only turns that into
// text, an input and a value. The only checks are that what was typed can be
// read as the declared type; every world rule is the service's.

import type { InspectField } from "../lib/editorTypes";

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
  | "json";

/** What the user has typed for one field; `text` holds `true` / `false` for a
 *  checkbox, the option index for a select, and the chosen values as JSON for
 *  a list with options. */
export interface FieldDraft {
  text: string;
  currency: string;
}

function optionsOf(field: InspectField): unknown[] {
  return Array.isArray(field.options) ? field.options : [];
}

export function inputKind(field: InspectField): InputKind {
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
    case "ref":
      return optionsOf(field).length > 0 ? "select" : "text";
    case "list": {
      // A list of declared values is a set of checkboxes; any other list is JSON.
      const scalarItems =
        field.value === null ||
        field.value === undefined ||
        (Array.isArray(field.value) && field.value.every((item) => !isPlainObject(item) && !Array.isArray(item)));
      return optionsOf(field).length > 0 && scalarItems ? "multi" : "json";
    }
    case "object":
      return "json";
    case "string":
      return "text";
    default:
      return isPlainObject(field.value) || Array.isArray(field.value) ? "json" : "text";
  }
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

export function initialDraft(field: InspectField): FieldDraft {
  const { value } = field;
  switch (inputKind(field)) {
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
  | { state: "invalid"; error: string };

const EMPTY_HINT = "Give a value. An empty field is not sent; Reset keeps the authored value.";

/** What a draft means against the authored value: nothing, a new value, or
 *  text that cannot be read as the field's type. */
export function readDraft(field: InspectField, draft: FieldDraft | undefined): DraftReading {
  if (!draft) return { state: "unchanged" };
  const original = field.value;
  const start = initialDraft(field);
  if (draft.text === start.text && draft.currency === start.currency) return { state: "unchanged" };
  const kind = inputKind(field);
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
      const amount = Number(raw);
      if (!Number.isFinite(amount)) return { state: "invalid", error: "Not a number." };
      value = currency === "" ? amount : { amount, currency };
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
      const n = Number(raw);
      if (!Number.isFinite(n)) return { state: "invalid", error: "Not a number." };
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
}

/** The input of one editable field. `data-testid` is `entity-input-<key>`;
 *  the currency of a money field is `entity-input-<key>-currency`. */
export function FieldInput({ field, draft, inputId, onChange }: FieldInputProps) {
  const testId = `entity-input-${field.key}`;
  const kind = inputKind(field);
  const set = (text: string) => onChange({ ...draft, text });
  switch (kind) {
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
      return (
        <input
          id={inputId}
          type="number"
          step={kind === "integer" ? 1 : "any"}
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
            type="number"
            step="any"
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
      return (
        <textarea
          id={inputId}
          data-testid={testId}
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
