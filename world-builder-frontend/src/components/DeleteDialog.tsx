// The guided delete dialog (spec 97 §Delete and §Editor UI "A delete dialog";
// ADR-0012 decisions 22, 26, 27 and 29).
//
// App.tsx renders it inside the preview dialog when a previewed delete was
// refused with `references_remain` (or, for a vendor's last product that
// nothing references, `would_leave_vendor_without_product`), and keeps it
// there while the author chooses. It lists every remaining reference (path,
// kind, description) and offers the ways to settle them: Cancel, Rebind,
// Remove dependents and Cascade. Nothing is deleted here. A choice calls
// `onChoose`; App.tsx previews the same delete with that `on_reference` (and
// `rebind_map`), and the result opens in the ordinary preview dialog, which
// lists what will be removed and rebound before Confirm. When the service
// refuses the chosen path (a rebind target that is missing or invalid), the
// refusal is shown here with its message and the author chooses again.
// Cancel leaves the draft unchanged.
//
// Which paths. The service says it, before the author chooses, and for the
// batch the delete is in:
//   - a path among the refusal's `details.choices` can be used, when the
//     operation takes it (`choices`: the `on_reference` values of its catalog
//     entry);
//   - a path in `details.unavailable` cannot: its button is shown disabled,
//     with the reason beside it (what the references are, a vendor's last
//     product, where a later operation of the batch refuses, or why the
//     operation has no such path). This holds for every operation that opens
//     the dialog, whether or not its catalog entry lists the path;
//   - a path in neither is not shown: `delete_pop` has no Rebind, and its
//     refusal names none.
// When the cascade deletes more than the target (`details.also_deletes`: the
// vendor of a last product), the Cascade button says so.
//
// Rebind: each remaining reference has its own labeled picker of the targets
// the draft holds for it. The catalog entry of the delete publishes the
// closed shape of `rebind_map` (a target group of id fields, each with its
// `x-ref`), and `helpers.references` the entries; the picker is the combobox
// of the generated forms over the same lookup (components/forms/RefCombobox,
// lib/catalogSchema.ts), so an id that is not listed can be typed. When
// several references take the same field, one more picker gives a target to
// every one of them that has none of its own. That target goes under the key
// `*`, or, when a target of one kind would also fill the field another kind
// of reference takes (a product carries its vendor, and a reference to the
// vendor takes a vendor), under the path of each reference of its kind
// (lib/deleteFlow.ts `rebindMapOf`): what is sent is what each picker shows.
// The dialog sends that closed shape and no other; there is no raw input. A
// reference with no target yet is marked. The dialog judges no target: the
// service decides whether one is valid.
//
// The dialog belongs to one question. When another delete of the batch asks
// its own, the dialog starts again for it, with no target carried over.
//
// PROPS
//   refusal     the refusal of the delete
//   operation   the refused operation as submitted (`{op, args}`), or null
//   choices     the `on_reference` values the operation offers (its catalog
//               entry); "refuse" is the refusal itself
//   references  the references to list; defaults to `refusal.details.references`
//   catalog     the catalog of the open session: the shape of `rebind_map`
//               and the entries the pickers offer
//   attempt     the last chosen path, when the service refused it
//   unavailable paths the service said cannot be used, each with its reason;
//               defaults to `refusal.details.unavailable`
//   busy        disables the buttons while the next preview runs
//   onChoose    (on_reference, rebind_map?) => void
//   onCancel    close the dialog; the draft is unchanged

import { useId, useMemo, useState, type ReactNode } from "react";

import type { PickerOption } from "../lib/catalogSchema";
import {
  ALL_REFERENCES,
  DELETE_PATHS,
  alsoDeletesOf,
  choicesOf,
  describeDeleted,
  rebindField,
  rebindMapOf,
  rebindOptions,
  rebindShape,
  rebindTarget,
  referencesOf,
  unavailableOf,
  type DeleteAttempt,
  type DeleteReference,
  type RebindEntry,
  type RebindField,
  type RebindPart,
} from "../lib/deleteFlow";
import { formatValue } from "../lib/editorFormat";
import type {
  Catalog,
  OnReference,
  OperationCall,
  RebindMap,
  RebindTarget,
  Refusal,
} from "../lib/editorTypes";
import { RefCombobox } from "./forms/RefCombobox";

import "./forms/schemaForm.css";
import "./deleteDialog.css";

export interface DeleteDialogProps {
  refusal: Refusal;
  operation: OperationCall | null;
  choices?: OnReference[];
  references?: DeleteReference[];
  catalog?: Catalog | null;
  attempt?: DeleteAttempt | null;
  unavailable?: Record<string, string>;
  busy?: boolean;
  onChoose: (onReference: OnReference, rebindMap?: RebindMap) => void;
  onCancel: () => void;
}

const DEFAULT_CHOICES: OnReference[] = ["refuse", "rebind", "remove_dependents", "cascade"];

/** What the author typed or chose in one picker, and the target it stands
 *  for. */
interface Chosen {
  text: string;
  target: RebindTarget | null;
}

const CHOICE_LABEL: Record<string, string> = {
  rebind: "Rebind",
  remove_dependents: "Remove dependents",
  cascade: "Cascade",
};

/** What a usable path does, as the button's tooltip. */
const CHOICE_TITLE: Record<string, string> = {
  rebind: "Preview the delete with every reference pointed at its new target",
  remove_dependents:
    "Preview: remove the links, openings and bindings that name the target, then delete it",
  cascade: "Preview: also delete the dependents that cannot stand without the target",
};

const PATH_TEST_ID: Record<string, string> = {
  rebind: "delete-rebind",
  remove_dependents: "delete-remove-dependents",
  cascade: "delete-cascade",
};

/** The dialog of one question: a refused delete and the entity it removes. */
export function DeleteDialog(props: DeleteDialogProps) {
  const { refusal, operation } = props;
  const question = JSON.stringify([
    refusal.index ?? 0,
    operation?.op ?? refusal.operation ?? "",
    refusal.details?.target ?? null,
  ]);
  return <DeleteQuestion key={question} {...props} />;
}

function DeleteQuestion({
  refusal,
  operation,
  choices = DEFAULT_CHOICES,
  references,
  catalog = null,
  attempt = null,
  unavailable,
  busy = false,
  onChoose,
  onCancel,
}: DeleteDialogProps) {
  const formId = useId();
  // What is chosen for one reference, by its path, and for every reference
  // of a kind, by the field of the target group.
  const [picks, setPicks] = useState<Record<string, Chosen>>({});
  const [allPicks, setAllPicks] = useState<Record<string, Chosen>>({});

  const op = operation?.op ?? refusal.operation ?? "";
  const refs = useMemo(() => references ?? referencesOf(refusal), [references, refusal]);
  const count = Array.isArray(refusal.details?.references) || references ? refs.length : null;
  const deleted =
    refusal.details && typeof refusal.details.target === "object" && refusal.details.target !== null
      ? (refusal.details.target as Record<string, unknown>)
      : null;

  // A path can be used when the operation takes it and the refusal names it
  // among its choices (or names none) with no reason against it. A path the
  // service gave a reason for is shown disabled, whether or not the
  // operation takes it. Any other path is not shown.
  const stillOffered = choicesOf(refusal);
  const reasons = useMemo(() => unavailable ?? unavailableOf(refusal), [unavailable, refusal]);
  const reasonOf = (value: OnReference): string | null => reasons[value] ?? null;
  const offers = (value: OnReference) =>
    choices.includes(value) &&
    reasonOf(value) === null &&
    (stillOffered === null || stillOffered.includes(value));
  const shows = (value: OnReference) => offers(value) || reasonOf(value) !== null;
  const notAvailable = DELETE_PATHS.filter((value) => reasonOf(value) !== null);

  // What the cascade deletes beyond the target: the vendor of a last product.
  const alsoDeleted = useMemo(() => alsoDeletesOf(refusal).map(describeDeleted), [refusal]);
  const cascadeLabel =
    alsoDeleted.length === 0
      ? "Cascade"
      : alsoDeleted.length <= 2
        ? `Cascade: also delete ${alsoDeleted.join(" and ")}`
        : `Cascade: also delete ${alsoDeleted.length} more entities`;

  // Rebind: the closed shape of `rebind_map` and what its pickers offer.
  const pick = offers("rebind");
  const shape = useMemo(() => (pick ? rebindShape(catalog, op) : null), [pick, catalog, op]);
  const index = catalog?.helpers.references ?? null;
  const args = operation?.args ?? null;
  const fields = useMemo(
    () => refs.map((ref) => (shape ? rebindField(shape.each, ref.targetKind) : null)),
    [refs, shape],
  );
  const options = useMemo(
    () =>
      refs.map((ref, i) => {
        const field = fields[i];
        return shape && field
          ? rebindOptions(index, shape, shape.each, field, args, [ref.target], deleted)
          : [];
      }),
    [refs, fields, shape, index, args, deleted],
  );
  // The fields the references take their targets in, each with its
  // references; and one picker for all, per field that several take.
  const taken = useMemo(() => {
    const out: { field: RebindField; references: DeleteReference[] }[] = [];
    if (!shape) return out;
    for (const ref of refs) {
      const field = rebindField(shape.all, ref.targetKind);
      if (!field) continue;
      const known = out.find((entry) => entry.field.name === field.name);
      if (known) known.references.push(ref);
      else out.push({ field, references: [ref] });
    }
    return out;
  }, [refs, shape]);
  const forAll = useMemo(() => {
    if (!shape) return [];
    return taken
      .filter((entry) => entry.references.length > 1)
      .map((entry) => ({
        ...entry,
        options: rebindOptions(
          index,
          shape,
          shape.all,
          entry.field,
          args,
          entry.references.map((ref) => ref.target),
          deleted,
        ),
      }));
  }, [taken, shape, index, args, deleted]);

  // The targets chosen for all, each by the field it was chosen in. A target
  // goes to the references that take that field, and to no other kind: what
  // a chosen product fills beside its id (its vendor) is not a target for
  // the references to the vendor.
  const parts = useMemo(() => {
    const out: RebindPart[] = [];
    for (const { field } of forAll) {
      const target = allPicks[field.name]?.target;
      if (target) out.push({ field: field.name, target });
    }
    return out;
  }, [forAll, allPicks]);
  const rebindMap: RebindMap = useMemo(() => {
    const entries: RebindEntry[] = [];
    refs.forEach((ref, i) => {
      const field = fields[i];
      if (field) entries.push({ path: ref.path, field: field.name, target: picks[ref.path]?.target ?? null });
    });
    return rebindMapOf(
      entries,
      parts,
      taken.map((entry) => entry.field),
    );
  }, [refs, fields, picks, parts, taken]);

  /** The id the picker for all of a field gives the references that take it. */
  const forAllId = (field: RebindField | null): string | undefined => {
    const target = field ? parts.find((part) => part.field === field.name)?.target : undefined;
    return target ? String(target[field!.name]) : undefined;
  };
  /** Where the target of a reference comes from: its own picker, the one for
   *  all of its own field, or nowhere yet. */
  const sourceOf = (ref: DeleteReference, field: RebindField | null): "own" | "all" | "none" =>
    picks[ref.path]?.target ? "own" : forAllId(field) !== undefined ? "all" : "none";
  const withoutTarget = pick && shape ? refs.filter((ref, i) => sourceOf(ref, fields[i]) === "none") : [];

  const targetNoun = deleted ? formatValue(deleted.kind) : "target";

  return (
    <section
      className="wb-delete-dialog"
      data-testid="delete-dialog"
      data-op={op}
      data-reference-count={refs.length}
    >
      <h3 data-testid="delete-heading">
        {count === 0
          ? "No reference remains. Choose how to delete it"
          : `${
              count !== null
                ? `${count} reference${count === 1 ? " remains" : "s remain"}`
                : "References remain"
            }. Choose how to settle ${count === 1 ? "it" : "them"}`}
      </h3>
      <p className="wb-muted">
        Nothing is deleted yet. Each choice is previewed as one batch, and the preview lists
        what it removes{pick ? " and rebinds" : ""} before you confirm.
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
        <ul
          className="wb-delete-refs"
          data-testid="delete-references"
          data-pick={pick && shape ? "true" : "false"}
        >
          {refs.map((ref, idx) => (
            <ReferenceRow
              key={ref.path}
              reference={ref}
              refused={attempt?.path === ref.path}
            >
              {pick && shape && (
                <TargetPicker
                  id={`${formId}-ref-${idx}`}
                  testId="delete-rebind-target"
                  argPath={`rebind_map.${ref.path}`}
                  reference={ref}
                  field={fields[idx]}
                  options={options[idx]}
                  pick={picks[ref.path]}
                  source={sourceOf(ref, fields[idx])}
                  inherited={forAllId(fields[idx])}
                  busy={busy}
                  onPick={(next) => setPicks((held) => ({ ...held, [ref.path]: next }))}
                />
              )}
            </ReferenceRow>
          ))}
        </ul>
      )}

      {pick && (
        <div className="wb-delete-rebind" data-testid="delete-rebind-section">
          <h4>Rebind</h4>
          {shape ? (
            <>
              <p className="wb-field-help">
                Point every remaining reference at another {targetNoun} of the same kind: each
                reference above has its picker of the targets the draft holds
                {forAll.length > 0
                  ? ", and a target chosen here for every reference of a kind goes to each of them that has none of its own"
                  : ""}
                . An id that is not listed can be typed. The service checks every target.
              </p>
              {forAll.map(({ field, references: taking, options: offered }) => (
                <TargetPicker
                  key={field.name}
                  id={`${formId}-all-${field.name}`}
                  testId="delete-rebind-all"
                  argPath={`rebind_map.${ALL_REFERENCES}`}
                  count={taking.length}
                  field={field}
                  options={offered}
                  pick={allPicks[field.name]}
                  busy={busy}
                  onPick={(next) => setAllPicks((held) => ({ ...held, [field.name]: next }))}
                />
              ))}
              {withoutTarget.length > 0 && Object.keys(rebindMap).length > 0 && (
                <p
                  className="wb-field-help wb-delete-missing"
                  data-testid="delete-rebind-missing"
                  data-count={withoutTarget.length}
                >
                  {withoutTarget.length === 1
                    ? "1 reference has no target yet"
                    : `${withoutTarget.length} references have no target yet`}
                  : a rebind needs one for every reference.
                </p>
              )}
            </>
          ) : (
            <p className="wb-field-help" data-testid="delete-rebind-no-shape">
              The catalog publishes no rebind_map shape for this operation, so no target can be
              chosen here.
            </p>
          )}
        </div>
      )}

      {notAvailable.length > 0 && (
        <div className="wb-notice wb-delete-unavailable" data-testid="delete-unavailable">
          {notAvailable.map((value) => (
            <p
              key={value}
              id={`wb-delete-why-${value}`}
              data-testid="delete-unavailable-reason"
              data-path={value}
            >
              <strong>{CHOICE_LABEL[value]} cannot be used.</strong> {reasonOf(value)}
            </p>
          ))}
        </div>
      )}

      {offers("cascade") && alsoDeleted.length > 0 && (
        <p className="wb-field-help" data-testid="delete-cascade-also">
          Cascade also deletes {alsoDeleted.join(", ")}.
        </p>
      )}

      <div className="wb-delete-choices" data-testid="delete-choices">
        {DELETE_PATHS.filter((value) => shows(value)).map((value) => {
          const why = reasonOf(value);
          const waitsForTarget = value === "rebind" && Object.keys(rebindMap).length === 0;
          return (
            <button
              key={value}
              type="button"
              className={value === "cascade" ? "wb-btn-danger" : undefined}
              data-testid={PATH_TEST_ID[value]}
              data-unavailable={why !== null ? "true" : "false"}
              aria-describedby={why !== null ? `wb-delete-why-${value}` : undefined}
              disabled={busy || why !== null || waitsForTarget}
              title={
                why !== null
                  ? `Cannot be used: ${why}`
                  : waitsForTarget
                    ? "Choose a target first"
                    : CHOICE_TITLE[value]
              }
              onClick={value === "rebind" ? () => onChoose("rebind", rebindMap) : () => onChoose(value)}
            >
              {value === "cascade" ? cascadeLabel : CHOICE_LABEL[value]}
            </button>
          );
        })}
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
  refused,
  children,
}: {
  reference: DeleteReference;
  /** The service refused the last rebind at this reference. */
  refused: boolean;
  /** The picker of the reference's new target, when a rebind can be used. */
  children?: ReactNode;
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
      {children}
    </li>
  );
}

/**
 * The labeled picker of one target: of one reference (`reference`), or of
 * every reference that takes `field` (`count` of them). The control is the
 * combobox of the generated forms; what it holds is the id under `field`.
 */
function TargetPicker({
  id,
  testId,
  argPath,
  reference,
  count,
  field,
  options,
  pick,
  source,
  inherited,
  busy,
  onPick,
}: {
  id: string;
  testId: string;
  /** Dotted path of the entry of `rebind_map` the picker writes. */
  argPath: string;
  reference?: DeleteReference;
  count?: number;
  /** Null: the target group has no field for this kind of reference. */
  field: RebindField | null;
  options: PickerOption[];
  pick: Chosen | undefined;
  /** Where the reference's target comes from now. */
  source?: "own" | "all" | "none";
  /** The id the picker for all gives this reference, if any. */
  inherited?: string;
  busy: boolean;
  onPick: (next: Chosen) => void;
}) {
  if (!field) {
    return (
      <p
        className="wb-field-help wb-delete-pick"
        data-testid="delete-rebind-no-field"
        data-path={reference?.path}
      >
        The catalog names no target field for a reference to a{" "}
        {reference?.targetKind ?? "entity of this kind"}, so it has no picker here.
      </p>
    );
  }
  const path = `${argPath}.${field.name}`;
  const name = reference ? `Rebind ${reference.path} to` : `Rebind every ${field.mark.kind} reference to`;
  const filled = pick?.target
    ? Object.entries(pick.target).filter(([key]) => key !== field.name)
    : [];
  return (
    <div
      className="wb-delete-pick"
      data-testid={`${testId}-field`}
      data-path={reference?.path}
      data-field={field.name}
      data-target={source}
    >
      <div className="wb-field-label">
        <label htmlFor={id} className="wb-field-path">
          {reference ? (
            <span className="wb-field-name">
              rebind <span className="wb-sr-only">{reference.path} </span>to
            </span>
          ) : (
            <span className="wb-field-name">
              rebind every {field.mark.kind} reference to
            </span>
          )}
        </label>
        <span className="wb-field-type">
          {field.name} · picker: {field.mark.kind}
          {count !== undefined ? ` · ${count} references` : ""}
        </span>
      </div>
      <RefCombobox
        id={id}
        path={path}
        label={name}
        value={pick?.text ?? ""}
        options={options}
        onChange={(typed, option) => onPick({ text: typed, target: rebindTarget(field, typed, option) })}
        inputProps={{
          "data-testid": testId,
          "data-path": reference?.path,
          "data-field": field.name,
          "aria-describedby": field.schema.description ? `${id}-help` : undefined,
          disabled: busy,
          placeholder:
            source === "all" && inherited !== undefined
              ? `the target for all: ${inherited}`
              : options.length > 0
                ? "choose or type a target…"
                : "no other target in the draft; type an id",
        }}
      />
      {filled.length > 0 && (
        <span className="wb-field-help" data-testid={`${testId}-filled`}>
          with {filled.map(([key, value]) => `${key} ${value}`).join(", ")}
        </span>
      )}
      {source === "none" && (
        <span className="wb-delete-no-target" data-testid="delete-rebind-status">
          no target yet
        </span>
      )}
      {source === "all" && inherited !== undefined && (
        <span className="wb-field-help" data-testid="delete-rebind-status">
          takes the target for all: {inherited}
        </span>
      )}
      {field.schema.description && (
        <p id={`${id}-help`} className="wb-field-help">
          {field.schema.description}
        </p>
      )}
    </div>
  );
}
