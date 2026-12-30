// The choices of a guided delete (spec 97 §Delete, ADR-0012 decision 22).
//
// EXTENSION POINT. App.tsx renders this inside the preview dialog when a
// previewed batch was refused with reason `references_remain` and the refused
// operation takes `on_reference`. The preview dialog above it already lists
// the remaining references (`refusal.details.references`). Nothing is deleted
// here: a choice previews the same batch again with `on_reference` set, and
// that preview lists what it removes and rebinds before Confirm.
//
// PROPS
//   refusal    the refusal of the delete (`reason`, `message`, `operation`,
//              `index`, `details.references`)
//   operation  the refused operation as submitted (`{op, args}`), or null
//   choices    the `on_reference` values the catalog offers
//              (`catalog.helpers.on_reference`); "refuse" is the refusal itself
//   busy       disables the buttons while the next preview runs
//   onChoose   (on_reference, rebind_map?) => void. App.tsx previews the batch
//              again with those arguments merged into the refused operation.
//   onCancel   close the dialog; the draft is unchanged
//
// This first version offers the three paths as buttons, with the rebind map
// typed as JSON (`{"*": <target>}` or one target per reference path).

import { useState } from "react";

import type { OnReference, OperationCall, Refusal } from "../lib/editorTypes";

export interface DeleteDialogProps {
  refusal: Refusal;
  operation: OperationCall | null;
  choices?: OnReference[];
  busy?: boolean;
  onChoose: (onReference: OnReference, rebindMap?: Record<string, unknown>) => void;
  onCancel: () => void;
}

const DEFAULT_CHOICES: OnReference[] = ["refuse", "rebind", "remove_dependents", "cascade"];

export function DeleteDialog({
  refusal,
  operation,
  choices = DEFAULT_CHOICES,
  busy = false,
  onChoose,
  onCancel,
}: DeleteDialogProps) {
  const [rebindText, setRebindText] = useState("");
  const [rebindError, setRebindError] = useState<string | null>(null);
  const offers = (value: OnReference) => choices.includes(value);
  const count = Array.isArray(refusal.details?.references)
    ? refusal.details.references.length
    : null;

  function chooseRebind() {
    let parsed: unknown;
    try {
      parsed = JSON.parse(rebindText);
    } catch (exc) {
      setRebindError(`not valid JSON: ${exc instanceof Error ? exc.message : String(exc)}`);
      return;
    }
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
      setRebindError("the rebind map is a JSON object");
      return;
    }
    setRebindError(null);
    onChoose("rebind", parsed as Record<string, unknown>);
  }

  return (
    <section
      className="wb-delete-dialog"
      data-testid="delete-dialog"
      data-op={operation?.op ?? refusal.operation ?? ""}
    >
      <h3>
        {count !== null ? `${count} reference${count === 1 ? "" : "s"} remain` : "References remain"}
        . Choose how to settle them
      </h3>
      <p className="wb-muted">
        Each choice is previewed as one batch before anything is deleted.
      </p>
      <div className="wb-delete-choices">
        {offers("remove_dependents") && (
          <button
            type="button"
            data-testid="delete-remove-dependents"
            disabled={busy}
            title="Remove the links, openings and bindings that name the target, then delete it"
            onClick={() => onChoose("remove_dependents")}
          >
            Remove dependents
          </button>
        )}
        {offers("cascade") && (
          <button
            type="button"
            className="wb-btn-danger"
            data-testid="delete-cascade"
            disabled={busy}
            title="Also delete dependents that cannot stand without the target"
            onClick={() => onChoose("cascade")}
          >
            Cascade
          </button>
        )}
        <button type="button" data-testid="delete-cancel" onClick={onCancel}>
          Cancel delete
        </button>
      </div>
      {offers("rebind") && (
        <div className="wb-field">
          <label className="wb-field-label" htmlFor="wb-delete-rebind-map">
            <span className="wb-field-name">rebind_map</span>
            <span className="wb-field-type">object (JSON)</span>
          </label>
          <textarea
            id="wb-delete-rebind-map"
            data-testid="delete-rebind-map"
            rows={3}
            spellCheck={false}
            placeholder={'{"*": {...the other target...}}'}
            value={rebindText}
            onChange={(e) => {
              setRebindText(e.target.value);
              setRebindError(null);
            }}
          />
          <p className="wb-field-help">
            Point every remaining reference at another valid target of the same kind: one
            target for all (<code>{'{"*": target}'}</code>) or one per reference path.
          </p>
          {rebindError && (
            <p className="wb-field-error" role="alert" data-testid="delete-rebind-error">
              {rebindError}
            </p>
          )}
          <button
            type="button"
            data-testid="delete-rebind"
            disabled={busy || rebindText.trim() === ""}
            onClick={chooseRebind}
          >
            Rebind
          </button>
        </div>
      )}
    </section>
  );
}
