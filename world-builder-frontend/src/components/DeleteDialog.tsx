// The guided delete dialog (spec 97 §Delete and §Editor UI "A delete dialog";
// ADR-0012 decision 22).
//
// App.tsx renders it inside the preview dialog when a previewed delete was
// refused with `references_remain`, and keeps it there while the author
// chooses. It lists every remaining reference (path, kind, description) and
// offers the four ways to settle them: Cancel, Rebind, Remove dependents and
// Cascade. Nothing is deleted here. A choice calls `onChoose`; App.tsx
// previews the same delete with that `on_reference` (and `rebind_map`), and
// the result opens in the ordinary preview dialog, which lists what will be
// removed and rebound before Confirm. When the service refuses the chosen
// path (a rebind target that is missing or invalid, a dependent that cannot
// be removed), the refusal is shown here with its message and the author
// chooses again. Cancel leaves the draft unchanged.
//
// Rebind: each reference has a picker of other targets of the same kind that
// the open draft holds (`document`), and, when every reference can take the
// same target, one picker for all. The picks write the `rebind_map` shown
// under them; that text is what is sent, and it can be edited for a target
// the pickers do not list. The dialog checks nothing: the service decides
// whether a target is valid.
//
// PROPS
//   refusal     the `references_remain` refusal of the delete
//   operation   the refused operation as submitted (`{op, args}`), or null
//   choices     the `on_reference` values the catalog offers
//               (`catalog.helpers.on_reference`); "refuse" is the refusal itself
//   references  the references to list; defaults to `refusal.details.references`
//   document    the open draft (`session.document.parsed`), for the pickers
//   attempt     the last chosen path, when the service refused it
//   blocked     paths the service said cannot settle these references
//   busy        disables the buttons while the next preview runs
//   onChoose    (on_reference, rebind_map?) => void
//   onCancel    close the dialog; the draft is unchanged

import { useMemo, useState } from "react";

import {
  choicesOf,
  commonCandidates,
  parseRebindMap,
  rebindCandidates,
  rebindMapText,
  referencesOf,
  targetKey,
  type DeleteAttempt,
  type DeleteReference,
  type RebindCandidate,
} from "../lib/deleteFlow";
import { formatValue } from "../lib/editorFormat";
import type { OnReference, OperationCall, Refusal } from "../lib/editorTypes";

import "./deleteDialog.css";

export interface DeleteDialogProps {
  refusal: Refusal;
  operation: OperationCall | null;
  choices?: OnReference[];
  references?: DeleteReference[];
  document?: Record<string, unknown> | null;
  attempt?: DeleteAttempt | null;
  blocked?: string[];
  busy?: boolean;
  onChoose: (onReference: OnReference, rebindMap?: Record<string, unknown>) => void;
  onCancel: () => void;
}

const DEFAULT_CHOICES: OnReference[] = ["refuse", "rebind", "remove_dependents", "cascade"];

/** The key of `rebind_map` that gives one target to every reference. */
const ALL = "*";

/** Value of a picker option that stands for a target the pickers do not list. */
const CUSTOM = "__custom__";

const CHOICE_LABEL: Record<string, string> = {
  rebind: "Rebind",
  remove_dependents: "Remove dependents",
  cascade: "Cascade",
};

export function DeleteDialog({
  refusal,
  operation,
  choices = DEFAULT_CHOICES,
  references,
  document: draft = null,
  attempt = null,
  blocked = [],
  busy = false,
  onChoose,
  onCancel,
}: DeleteDialogProps) {
  const [rebindText, setRebindText] = useState("");
  const [rebindError, setRebindError] = useState<string | null>(null);

  const refs = useMemo(() => references ?? referencesOf(refusal), [references, refusal]);
  const count = Array.isArray(refusal.details?.references) || references ? refs.length : null;
  const deleted =
    refusal.details && typeof refusal.details.target === "object" && refusal.details.target !== null
      ? (refusal.details.target as Record<string, unknown>)
      : null;

  // Offered: what the catalog names and the refusal did not withdraw.
  const stillOffered = choicesOf(refusal);
  const offers = (value: OnReference) =>
    choices.includes(value) && (stillOffered === null || stillOffered.includes(value));
  const isBlocked = (value: OnReference) => blocked.includes(value);

  const candidates = useMemo(
    () => refs.map((ref) => rebindCandidates(draft, ref, deleted)),
    [refs, draft, deleted],
  );
  const forAll = useMemo(
    () => (refs.length > 1 ? commonCandidates(candidates) : []),
    [refs.length, candidates],
  );

  const parsed = parseRebindMap(rebindText);
  const map = parsed.map ?? {};

  /** Set or clear one entry of the map the author sees. */
  function writeEntry(key: string, target: Record<string, unknown> | null) {
    const next: Record<string, unknown> = { ...map };
    if (target === null) delete next[key];
    else next[key] = target;
    setRebindText(rebindMapText(next));
    setRebindError(null);
  }

  function chooseRebind() {
    const result = parseRebindMap(rebindText);
    if (result.map === null) {
      setRebindError(result.error);
      return;
    }
    setRebindError(null);
    onChoose("rebind", result.map);
  }

  const targetNoun = deleted ? formatValue(deleted.kind) : "target";

  return (
    <section
      className="wb-delete-dialog"
      data-testid="delete-dialog"
      data-op={operation?.op ?? refusal.operation ?? ""}
      data-reference-count={refs.length}
    >
      <h3>
        {count !== null
          ? `${count} reference${count === 1 ? " remains" : "s remain"}`
          : "References remain"}
        . Choose how to settle {count === 1 ? "it" : "them"}
      </h3>
      <p className="wb-muted">
        Nothing is deleted yet. Each choice is previewed as one batch, and the preview lists
        what it removes and rebinds before you confirm.
      </p>

      {attempt && (
        <div
          className="wb-notice wb-notice-error wb-delete-attempt"
          role="alert"
          data-testid="delete-attempt-error"
          data-reason={attempt.reason ?? ""}
          data-on-reference={attempt.onReference}
        >
          <p>
            <strong>
              {CHOICE_LABEL[attempt.onReference] ?? attempt.onReference} was refused
              {attempt.reason ? ` (${attempt.reason})` : ""}.
            </strong>{" "}
            <span data-testid="delete-attempt-message">{attempt.message}</span>
          </p>
          <p className="wb-muted">The draft is unchanged. Choose again.</p>
        </div>
      )}

      {refs.length > 0 && (
        <ul className="wb-delete-refs" data-testid="delete-references">
          {refs.map((ref, idx) => (
            <ReferenceRow
              key={ref.path}
              reference={ref}
              candidates={candidates[idx]}
              entry={map[ref.path]}
              inherited={map[ALL]}
              refused={attempt?.path === ref.path}
              pick={offers("rebind")}
              busy={busy}
              onPick={(target) => writeEntry(ref.path, target)}
            />
          ))}
        </ul>
      )}

      {offers("rebind") && (
        <div className="wb-delete-rebind" data-testid="delete-rebind-section">
          <h4>Rebind</h4>
          <p className="wb-field-help">
            Point every remaining reference at another {targetNoun} of the same kind: pick one
            per reference above
            {forAll.length > 0 ? ", or one for all here" : ""}. The service checks every target.
          </p>
          {forAll.length > 0 && (
            <label className="wb-delete-pick">
              <span className="wb-field-name">every reference</span>
              <TargetSelect
                testId="delete-rebind-all"
                candidates={forAll}
                entry={map[ALL]}
                placeholder="one target for all…"
                disabled={busy}
                onPick={(target) => writeEntry(ALL, target)}
              />
            </label>
          )}
          <div className="wb-field">
            <label className="wb-field-label" htmlFor="wb-delete-rebind-map">
              <span className="wb-field-name">rebind_map</span>
              <span className="wb-field-type">object (JSON), as it is sent</span>
            </label>
            <textarea
              id="wb-delete-rebind-map"
              data-testid="delete-rebind-map"
              rows={Math.min(10, Math.max(3, rebindText.split("\n").length))}
              spellCheck={false}
              placeholder={'{"*": {...the other target...}}'}
              value={rebindText}
              onChange={(e) => {
                setRebindText(e.target.value);
                setRebindError(null);
              }}
            />
            <p className="wb-field-help">
              One target for all (<code>{'{"*": target}'}</code>) or one per reference path. Edit
              the text for a target the pickers do not list.
            </p>
            {rebindError && (
              <p className="wb-field-error" role="alert" data-testid="delete-rebind-error">
                {rebindError}
              </p>
            )}
          </div>
        </div>
      )}

      <div className="wb-delete-choices" data-testid="delete-choices">
        {offers("rebind") && (
          <button
            type="button"
            data-testid="delete-rebind"
            disabled={busy || rebindText.trim() === ""}
            title="Preview the delete with every reference pointed at its new target"
            onClick={chooseRebind}
          >
            Rebind
          </button>
        )}
        {offers("remove_dependents") && (
          <button
            type="button"
            data-testid="delete-remove-dependents"
            data-blocked={isBlocked("remove_dependents") ? "true" : "false"}
            disabled={busy || isBlocked("remove_dependents")}
            title={
              isBlocked("remove_dependents")
                ? "The service refused this path: a reference has no dependent row to remove"
                : "Preview: remove the links, openings and bindings that name the target, then delete it"
            }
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
            data-blocked={isBlocked("cascade") ? "true" : "false"}
            disabled={busy || isBlocked("cascade")}
            title="Preview: also delete the dependents that cannot stand without the target"
            onClick={() => onChoose("cascade")}
          >
            Cascade
          </button>
        )}
        <button
          type="button"
          data-testid="delete-cancel"
          title="Close without deleting; the draft is unchanged"
          onClick={onCancel}
        >
          Cancel delete
        </button>
      </div>
    </section>
  );
}

function ReferenceRow({
  reference,
  candidates,
  entry,
  inherited,
  refused,
  pick,
  busy,
  onPick,
}: {
  reference: DeleteReference;
  candidates: RebindCandidate[];
  /** The target the map gives this path, if any. */
  entry: unknown;
  /** The target the map gives every reference, if any. */
  inherited: unknown;
  /** The service refused the last rebind at this reference. */
  refused: boolean;
  pick: boolean;
  busy: boolean;
  onPick: (target: Record<string, unknown> | null) => void;
}) {
  return (
    <li
      className={`wb-delete-ref${refused ? " wb-delete-ref-refused" : ""}`}
      data-testid="delete-reference"
      data-path={reference.path}
      data-kind={reference.kind ?? ""}
      data-refused={refused ? "true" : "false"}
    >
      <div className="wb-delete-ref-what">
        {reference.kind && (
          <span className="wb-kind-tag" data-testid="delete-reference-kind">
            {reference.kind}
          </span>
        )}{" "}
        <span data-testid="delete-reference-description">
          {reference.description ?? formatValue(reference.current)}
        </span>
        <div>
          <code className="wb-path" data-testid="delete-reference-path">
            {reference.path}
          </code>
        </div>
      </div>
      {pick && (
        <label className="wb-delete-pick">
          <span className="wb-muted">rebind to</span>
          <TargetSelect
            testId="delete-rebind-target"
            path={reference.path}
            candidates={candidates}
            entry={entry}
            placeholder={
              inherited !== undefined
                ? `the target for all (${describeTarget(inherited)})`
                : candidates.length > 0
                  ? "choose a target…"
                  : "no other target in the draft"
            }
            disabled={busy}
            onPick={onPick}
          />
        </label>
      )}
    </li>
  );
}

function describeTarget(target: unknown): string {
  if (target !== null && typeof target === "object" && !Array.isArray(target)) {
    return Object.values(target as Record<string, unknown>)
      .map((v) => formatValue(v))
      .join("/");
  }
  return formatValue(target);
}

/** A picker over candidate targets. The value shown is read back from the
 *  map: a target the map holds that is no candidate shows as "as typed". */
function TargetSelect({
  testId,
  path,
  candidates,
  entry,
  placeholder,
  disabled,
  onPick,
}: {
  testId: string;
  path?: string;
  candidates: RebindCandidate[];
  entry: unknown;
  placeholder: string;
  disabled: boolean;
  onPick: (target: Record<string, unknown> | null) => void;
}) {
  const index =
    entry === undefined
      ? -1
      : candidates.findIndex((c) => targetKey(c.target) === targetKey(entry));
  const value = entry === undefined ? "" : index >= 0 ? String(index) : CUSTOM;
  const groups: { group: string | null; items: { candidate: RebindCandidate; idx: number }[] }[] = [];
  candidates.forEach((candidate, idx) => {
    const last = groups[groups.length - 1];
    if (last && last.group === candidate.group) last.items.push({ candidate, idx });
    else groups.push({ group: candidate.group, items: [{ candidate, idx }] });
  });
  return (
    <select
      data-testid={testId}
      data-path={path}
      data-candidate-count={candidates.length}
      aria-label={path ? `Rebind ${path} to` : "Rebind every reference to"}
      value={value}
      disabled={disabled}
      onChange={(e) => {
        const chosen = e.target.value;
        if (chosen === CUSTOM) return;
        onPick(chosen === "" ? null : (candidates[Number(chosen)]?.target ?? null));
      }}
    >
      <option value="">{placeholder}</option>
      {groups.map(({ group, items }, gi) =>
        group === null ? (
          items.map(({ candidate, idx }) => (
            <option key={idx} value={String(idx)}>
              {candidate.label}
            </option>
          ))
        ) : (
          <optgroup key={`g-${gi}`} label={group}>
            {items.map(({ candidate, idx }) => (
              <option key={idx} value={String(idx)}>
                {candidate.label}
              </option>
            ))}
          </optgroup>
        ),
      )}
      {value === CUSTOM && <option value={CUSTOM}>as typed: {describeTarget(entry)}</option>}
    </select>
  );
}
