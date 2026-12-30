// A form for one operation or kit of the catalog (spec 97 §Editor UI:
// "Operation and kit forms generated from the catalog schema, at every
// depth"; ADR-0012 decision 26).
//
// The form is generated from the catalog entry alone: the JSON Schema of its
// arguments, the form annotations beside it (`x-...`) and the entries of the
// draft (`helpers.references`). It holds no schema of its own and names no
// operation, so an operation or a kit the service adds is reachable without
// a UI change. The controls are in components/forms/SchemaFields.tsx, the
// reading of the vocabulary in lib/catalogSchema.ts, the state and how it
// becomes arguments in lib/formState.ts.
//
// PROPS
//   entry          the catalog entry (`GET /session/{id}/operations`)
//   initialValues  argument values to start from, at any depth (ids
//                  prefilled by a graph action, the arguments of a call the
//                  author edits again)
//   references     `catalog.helpers.references`: what the pickers offer
//   suggestedIds   `catalog.helpers.suggested_ids`: one unused id per entity
//                  kind, offered as a button on an `x-new-id` field and
//                  applied only when the author takes it
//   refusal        the refusal of the last preview of this form, when it
//                  names arguments (`details.missing`, `details.argument`,
//                  `details.fields`, `details.candidates`): the form shows
//                  those fields, says what was asked, and offers the
//                  candidates as choices
//   busy           disables Submit while a preview is running
//   submitLabel    text of the submit button (default "Preview")
//   onSubmit       called with `{op, args}`; `args` holds only what the
//                  author gave (an empty input is "not given"; a field hidden
//                  by `x-when` or by an unchosen alternative is not sent)
//   onAddToBatch   optional; renders "Add to batch" beside the submit button.
//                  Called with the same `{op, args}` instead of `onSubmit`
//   onCancel       optional; renders a Cancel button
//
// What stops a submit: a `required` argument that is not given, and text
// that cannot be read as its type. What is only marked and named: a field
// `x-required` asks for, a required money fact, an `x-any-of` group with no
// key given, a required choice not made. Those are listed under the fields
// from the start and again, as a warning, when the author submits; the
// operation keeps the refusal, so the submit goes through.

import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from "react";

import type {
  CatalogEntry,
  OperationCall,
  ReferenceIndex,
  Refusal,
} from "../lib/editorTypes";
import { textsOf } from "../lib/catalogSchema";
import {
  groupFromValue,
  pathExists,
  readForm,
  revealPaths,
  setAtPath,
  type FormWarning,
  type GroupState,
} from "../lib/formState";
import { FormEnvContext, GroupFields, type AskedField, type FormEnv } from "./forms/SchemaFields";

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string" && v !== "") : [];
}

/** The arguments a refusal names, by dotted path, with what it asks for at
 *  each: the candidates to choose from, the money fact, or its message. */
export function askedFields(refusal: Refusal | null | undefined): Record<string, AskedField> {
  if (!refusal) return {};
  const details = isObject(refusal.details) ? refusal.details : {};
  const candidates = isObject(details.candidates) ? details.candidates : {};
  const missing = strings(details.missing);
  const facts = Array.isArray(details.facts) ? details.facts : [];
  const out: Record<string, AskedField> = {};
  const paths = [
    ...missing,
    ...Object.keys(candidates),
    ...strings(details.fields),
    ...(typeof details.argument === "string" && details.argument !== "" ? [details.argument] : []),
  ];
  for (const path of paths) {
    if (path in out) continue;
    const listed = Array.isArray(candidates[path]) ? (candidates[path] as unknown[]) : null;
    const fact = facts[missing.indexOf(path)];
    let message = refusal.message;
    if (listed && listed.length > 0) {
      message = "The draft gives more than one answer here. Choose one, or give another value.";
    } else if (!listed && typeof fact === "string" && fact !== "") {
      message = `Not given: ${fact}`;
    }
    out[path] = { message, candidates: listed };
  }
  return out;
}

function warningText(warning: FormWarning): string {
  const where = warning.path === "" ? "" : `${warning.path}: `;
  switch (warning.kind) {
    case "money-fact":
      return `${where}required money fact (${warning.text})`;
    case "any-of":
      return `${where}${warning.text}`;
    case "choice":
      return `${where}${warning.text}`;
    default:
      return `${where}${warning.text}`;
  }
}

export interface OperationFormProps {
  entry: CatalogEntry;
  initialValues?: Record<string, unknown>;
  references?: ReferenceIndex | null;
  suggestedIds?: Record<string, string> | null;
  refusal?: Refusal | null;
  busy?: boolean;
  submitLabel?: string;
  onSubmit: (call: OperationCall) => void;
  onAddToBatch?: (call: OperationCall) => void;
  onCancel?: () => void;
}

export function OperationForm({
  entry,
  initialValues,
  references = null,
  suggestedIds = null,
  refusal = null,
  busy = false,
  submitLabel = "Preview",
  onSubmit,
  onAddToBatch,
  onCancel,
}: OperationFormProps) {
  const formId = useId();
  const formRef = useRef<HTMLFormElement>(null);
  const schema = entry.arguments;
  const [state, setState] = useState<GroupState>(() => groupFromValue(schema, initialValues ?? {}, true));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitted, setSubmitted] = useState(false);

  const asked = useMemo(() => askedFields(refusal), [refusal]);

  // A refusal that names arguments puts the form back on them: their groups
  // are added, a row of a map is added for a key that is not there, and the
  // first of them takes the focus once it is rendered.
  const focusPath = useRef<string | null>(null);
  useEffect(() => {
    const paths = Object.keys(asked);
    if (paths.length === 0) return;
    focusPath.current = paths[0];
    setState((current) => revealPaths(schema, current, paths));
  }, [asked, schema]);
  useEffect(() => {
    const path = focusPath.current;
    const form = formRef.current;
    if (!path || !form) return;
    const holder = Array.from(form.querySelectorAll<HTMLElement>("[data-arg-path]")).find(
      (el) => el.getAttribute("data-arg-path") === path,
    );
    if (!holder) return;
    const input = holder.matches("input, select, textarea")
      ? holder
      : holder.querySelector<HTMLElement>("input, select, textarea, button");
    focusPath.current = null;
    input?.focus();
  });

  const live = readForm(schema, state);
  // The ids the form holds, as one text: the set below changes only with them.
  const heldTexts = [...textsOf(live.args)].sort().join("\u0000");
  const taken = useMemo(() => {
    const ids = new Set<string>(heldTexts === "" ? [] : heldTexts.split("\u0000"));
    for (const entries of Object.values(references ?? {})) {
      for (const entry of entries ?? []) if (typeof entry?.id === "string") ids.add(entry.id);
    }
    return ids;
  }, [heldTexts, references]);

  const env: FormEnv = useMemo(
    () => ({
      formId,
      references,
      suggestedIds,
      taken,
      errors,
      asked,
      touch: (path: string) =>
        setErrors((prev) => {
          if (!(path in prev)) return prev;
          const next = { ...prev };
          delete next[path];
          return next;
        }),
      chooseCandidate: (path: string, candidate: unknown) =>
        setState((current) => setAtPath(schema, current, path, candidate)),
    }),
    [formId, references, suggestedIds, taken, errors, asked, schema],
  );

  const warnings = live.report.warnings;
  const names = Object.keys(schema.properties ?? {});
  const strayAsked = Object.keys(asked).filter((path) => !pathExists(schema, path));

  /** The operation as typed, or null (with the errors shown) when a required
   *  argument is missing or an input cannot be read. */
  function readCall(): OperationCall | null {
    const { args, report } = readForm(schema, state);
    setErrors(report.errors);
    setSubmitted(true);
    if (Object.keys(report.errors).length > 0) return null;
    return { op: entry.name, args };
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const call = readCall();
    if (call) onSubmit(call);
  }

  function handleAddToBatch() {
    const call = readCall();
    if (call) onAddToBatch?.(call);
  }

  const errorCount = Object.keys(errors).length;

  return (
    <form
      ref={formRef}
      className="wb-opform"
      data-testid="operation-form"
      data-op={entry.name}
      noValidate
      onSubmit={handleSubmit}
    >
      <header className="wb-opform-header">
        <h3>
          <span data-testid="operation-form-name">{entry.name}</span>
          {entry.kit && <span className="wb-kind-tag">kit</span>}
        </h3>
        <p className="wb-opform-summary" data-testid="operation-summary">
          {entry.summary}
        </p>
        {entry.kit && entry.shape && (
          <p className="wb-opform-meta" data-testid="operation-shape">
            Creates: {entry.shape}
          </p>
        )}
        {entry.kit && entry.authors && (
          <p className="wb-opform-meta" data-testid="operation-authors">
            Authors: {entry.authors}
          </p>
        )}
        {entry.required_companions.length > 0 && (
          <div className="wb-opform-meta" data-testid="operation-companions">
            <span className="wb-opform-meta-label">Required companions</span>
            <ul>
              {entry.required_companions.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          </div>
        )}
        {entry.validation_codes.length > 0 && (
          <details
            className="wb-opform-meta"
            data-testid="operation-codes"
            open={entry.validation_codes.length <= 4}
          >
            <summary className="wb-opform-meta-label">
              Written to satisfy ({entry.validation_codes.length} validation code
              {entry.validation_codes.length === 1 ? "" : "s"})
            </summary>
            <span className="wb-code-list">
              {entry.validation_codes.map((code) => (
                <code key={code} className="wb-code">
                  {code}
                </code>
              ))}
            </span>
          </details>
        )}
      </header>

      {refusal && (
        <div
          className="wb-opform-refusal"
          role="alert"
          data-testid="operation-form-refusal"
          data-reason={refusal.reason}
        >
          <p>
            The preview was refused (<code>{refusal.reason}</code>). Nothing changed.
          </p>
          <p data-testid="operation-form-refusal-message">{refusal.message}</p>
          {strayAsked.length > 0 && (
            <p data-testid="operation-form-refusal-stray">It names: {strayAsked.join(", ")}</p>
          )}
        </div>
      )}

      {names.length === 0 && (
        <p className="wb-empty" data-testid="operation-no-arguments">
          This operation takes no arguments.
        </p>
      )}

      <FormEnvContext.Provider value={env}>
        <div className="wb-opform-fields">
          <GroupFields
            schema={schema}
            state={state}
            onChange={setState}
            frames={[]}
            path=""
            uid="a"
          />
        </div>
      </FormEnvContext.Provider>

      {warnings.length > 0 && (
        <div
          className="wb-opform-warnings"
          role={submitted ? "alert" : "status"}
          data-testid="operation-form-warnings"
          data-submitted={submitted ? "true" : "false"}
          data-count={warnings.length}
        >
          <p>
            {submitted
              ? "Sent without these. The operation refuses the preview if it needs them:"
              : "Marked required and not given yet. The preview is not held back for them:"}
          </p>
          <ul>
            {warnings.map((warning, i) => (
              <li
                key={`${warning.kind}-${warning.path}-${i}`}
                data-testid="form-warning"
                data-kind={warning.kind}
                data-path={warning.path}
              >
                {warningText(warning)}
              </li>
            ))}
          </ul>
        </div>
      )}

      {errorCount > 0 && (
        <p className="wb-field-error" role="alert" data-testid="operation-form-errors">
          {errorCount} field{errorCount === 1 ? "" : "s"} must be corrected before the preview.
        </p>
      )}

      <footer className="wb-opform-actions">
        <button type="submit" data-testid="operation-form-submit" disabled={busy}>
          {busy ? "Previewing…" : submitLabel}
        </button>
        {onAddToBatch && (
          <button
            type="button"
            data-testid="operation-form-add-to-batch"
            title="Queue this operation, to preview it with others as one batch"
            onClick={handleAddToBatch}
          >
            Add to batch
          </button>
        )}
        {onCancel && (
          <button type="button" data-testid="operation-form-cancel" onClick={onCancel}>
            Cancel
          </button>
        )}
        <span className="wb-field-help">
          Nothing changes until you confirm the preview.
        </span>
      </footer>
    </form>
  );
}
