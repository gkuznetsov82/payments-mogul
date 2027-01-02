// The preview of one batch (spec 97 §Session API: "Every mutation is
// previewed, then confirmed"), or the refusal of a batch that could not be
// applied.
//
// A proposed batch shows: the operations as submitted and the expanded batch
// (a kit expands to primitives), the field-level diff, the validation result
// of the PROPOSED document with its error and warning codes, the money facts
// the batch names (profile and field, holder, opening amount, payment source,
// runtime resolution), what a delete removes and rebinds, and Confirm /
// Cancel. The session document is unchanged until Confirm. Confirming a
// preview that still has hard errors is allowed, because a draft may be
// invalid; the dialog says so, and that such a draft cannot be exported.
//
// Above the operations and the diff it shows the editor findings of the
// preview (spec 97 §Fitting kits to existing routes, §Companion fixes):
//
//   route mismatches  a warning per route on which a purchase would not lower
//                     the balance or a refund would not raise it: the channel,
//                     the instrument, the message, the id that arrives, the
//                     ids the issuer profile posts on, and the consequence.
//                     A warning only: it changes neither the verdict nor
//                     Confirm.
//   companion fixes   per fix the loader code it repairs, the sentence that
//                     says what changes, the operations it would add, and one
//                     action that adds them to the batch and previews again.
//                     Nothing is added unless the author chooses it; the new
//                     preview then replaces this one.
//   optional changes  the entries of `companion_fixes[]` of kind `offer`
//                     (ADR-0012 decision 34): a change that repairs no code
//                     and that the batch is as valid without, as a rail fee
//                     that does not accrue on a banked load until
//                     `Load-Funding` is one of its triggers. Said to be
//                     optional, with its text, its operations and the same
//                     action as a fix. None is chosen beforehand, and Confirm
//                     does not wait for one.
//   withheld fixes    the fixes the preview does not offer (`withheld_fixes[]`,
//                     decision 38): the code a fix would have repaired, that
//                     no fix is offered, and why. Nothing to accept: the block
//                     has no action.
//
// The lists are the service's and are shown for every preview, whoever made
// it (this page, the assistant, an MCP host). A note of the preview is shown
// with its kind, its message and the operation that wrote it.
//
// A refusal (HTTP 422) is shown in the same dialog: the reason, the message,
// the operation, and for `references_remain` the references that remain.
// A stale preview (HTTP 409 on Confirm) is shown with "Preview again".
//
// PROPS
//   preview            the hook's `currentPreview`
//   currentValidation  the session's validation, to mark the codes a batch adds
//   busy               disables the buttons while a request runs
//   onConfirm          apply the preview
//   onCancel           close the dialog; nothing is applied
//   onPreviewAgain     preview the same batch on the current draft
//   onEditArguments    optional: back to the form with the same arguments
//   onIssueConfirmToken optional: issue the UI confirmation of this preview
//                      for an MCP host (spec 101); resolves to the token
//   refusalActions     optional slot rendered under a refusal (the delete
//                      dialog offers rebind / remove dependents / cascade there)
//   companionOperations optional: the operation names a form can be opened for
//   onAddCompanion     optional: a refusal that names a companion operation
//                      (`refusal.details.companion`) offers "Add <companion>
//                      to this batch" for each name in `companionOperations`;
//                      called with that name
//   onAcceptFix        optional: add one entry of `companion_fixes[]` of the
//                      proposed preview (a fix or an optional change) to its
//                      batch and preview again; without it the entries are
//                      listed with no action

import { useState, type ReactNode } from "react";

import type { PreviewState } from "../hooks/useEditorSession";
import type {
  CompanionFix,
  CompanionOffer,
  CompanionRepair,
  DiffEntry,
  ExpandedOperation,
  GraphDiff,
  MoneyFact,
  OperationCall,
  PreviewBody,
  Refusal,
  RouteMismatch,
  RouteParty,
  WithheldFix,
} from "../lib/editorTypes";
import { formatBlock, formatValue, isStructured } from "../lib/editorFormat";
import type { Diagnostic, ValidationReport } from "../lib/types";
import { Modal } from "./Modal";
import "./previewDialog.css";

export interface PreviewDialogProps {
  preview: PreviewState;
  currentValidation?: ValidationReport | null;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
  onPreviewAgain: () => void;
  onEditArguments?: () => void;
  onIssueConfirmToken?: () => Promise<string | null>;
  refusalActions?: ReactNode;
  companionOperations?: ReadonlySet<string>;
  onAddCompanion?: (operation: string) => void;
  onAcceptFix?: (fix: CompanionFix) => void;
}

export function PreviewDialog(props: PreviewDialogProps) {
  const { preview, onCancel } = props;
  return (
    <Modal
      title={preview.kind === "refused" ? "Batch refused" : "Preview"}
      testId="preview-dialog"
      onDismiss={onCancel}
      wide
    >
      {preview.kind === "refused" ? (
        <RefusedView {...props} preview={preview} />
      ) : (
        <ProposedView {...props} preview={preview} />
      )}
    </Modal>
  );
}

// ------------------------------------------------------------------ refused

function RefusedView({
  preview,
  busy,
  onCancel,
  onEditArguments,
  refusalActions,
  companionOperations,
  onAddCompanion,
}: PreviewDialogProps & { preview: Extract<PreviewState, { kind: "refused" }> }) {
  const refusal = preview.refusal;
  return (
    <>
      <section
        className="wb-refusal"
        role="alert"
        data-testid="preview-refusal"
        data-reason={refusal?.reason ?? preview.reason ?? ""}
        data-status={preview.status}
      >
        <p className="wb-refusal-lead">
          The batch could not be applied. The draft is unchanged.
        </p>
        <dl className="wb-kv">
          <dt>reason</dt>
          <dd data-testid="refusal-reason">{refusal?.reason ?? preview.reason ?? "refused"}</dd>
          <dt>message</dt>
          <dd data-testid="refusal-message">{refusal?.message ?? preview.message}</dd>
          {refusal?.operation && (
            <>
              <dt>operation</dt>
              <dd data-testid="refusal-operation">
                {refusal.operation}
                {refusal.index !== null && refusal.index !== undefined && (
                  <span className="wb-muted"> (#{refusal.index + 1} of the batch)</span>
                )}
              </dd>
            </>
          )}
          {refusal?.from_kit && (
            <>
              <dt>from kit</dt>
              <dd>{refusal.from_kit}</dd>
            </>
          )}
        </dl>
        {refusal && (
          <RefusalDetails
            refusal={refusal}
            busy={busy}
            companionOperations={companionOperations}
            onAddCompanion={onAddCompanion}
          />
        )}
      </section>

      {refusalActions}

      <OperationsBlock operations={preview.operations} expanded={null} />

      <footer className="wb-modal-actions">
        {onEditArguments && (
          <button type="button" data-testid="preview-edit" onClick={onEditArguments} disabled={busy}>
            Edit arguments
          </button>
        )}
        <button type="button" data-testid="preview-cancel" onClick={onCancel}>
          Close
        </button>
      </footer>
    </>
  );
}

/** The operations a refusal names as its missing companion. The service
 *  gives one name, or alternatives separated by `|`; a name that is not an
 *  operation of the catalog (an argument, say) is not offered. */
export function companionOperationNames(
  companion: unknown,
  known: ReadonlySet<string> | undefined,
): string[] {
  if (!known) return [];
  const parts = Array.isArray(companion) ? companion : [companion];
  const names = parts
    .filter((part): part is string => typeof part === "string")
    .flatMap((part) => part.split("|"))
    .map((name) => name.trim());
  return [...new Set(names)].filter((name) => known.has(name));
}

/** Reference lists and named gaps of a refusal, without knowing every detail key. */
function RefusalDetails({
  refusal,
  busy,
  companionOperations,
  onAddCompanion,
}: {
  refusal: Refusal;
  busy?: boolean;
  companionOperations?: ReadonlySet<string>;
  onAddCompanion?: (operation: string) => void;
}) {
  const details = refusal.details ?? {};
  const references = Array.isArray(details.references) ? details.references : null;
  const codes = Array.isArray(details.codes) ? details.codes : null;
  const missing = Array.isArray(details.missing) ? details.missing : null;
  const companion = details.companion;
  const shown = new Set(["references", "codes", "missing", "companion"]);
  const rest = Object.entries(details).filter(([k]) => !shown.has(k));
  return (
    <>
      {references && (
        <div className="wb-refusal-block">
          <h4>Remaining references ({references.length})</h4>
          <ul className="wb-ref-list" data-testid="refusal-references">
            {references.map((ref, idx) => (
              <li key={idx} data-testid="refusal-reference">
                <ReferenceLine reference={ref} />
              </li>
            ))}
          </ul>
        </div>
      )}
      {missing && (
        <div className="wb-refusal-block" data-testid="refusal-missing">
          <h4>Missing</h4>
          <ul className="wb-ref-list">
            {missing.map((m, idx) => (
              <li key={idx}>{formatValue(m)}</li>
            ))}
          </ul>
        </div>
      )}
      {companion !== undefined && companion !== null && (
        <div className="wb-refusal-block" data-testid="refusal-companion">
          <h4>Missing companion</h4>
          <p>{formatValue(companion)}</p>
          {onAddCompanion &&
            companionOperationNames(companion, companionOperations).map((name) => (
              <button
                key={name}
                type="button"
                data-testid="refusal-add-companion"
                data-op={name}
                disabled={busy}
                title="Keep the refused operation in the batch tray and open the form of the companion, to preview both as one batch"
                onClick={() => onAddCompanion(name)}
              >
                Add {name} to this batch
              </button>
            ))}
        </div>
      )}
      {codes && codes.length > 0 && (
        <div className="wb-refusal-block" data-testid="refusal-codes">
          <h4>Validation codes this would raise</h4>
          <span className="wb-code-list">
            {codes.map((c, idx) => (
              <code key={idx} className="wb-code">
                {formatValue(c)}
              </code>
            ))}
          </span>
        </div>
      )}
      {rest.length > 0 && (
        <details className="wb-refusal-block" data-testid="refusal-details">
          <summary>Details</summary>
          <pre className="wb-block">{formatBlock(Object.fromEntries(rest))}</pre>
        </details>
      )}
    </>
  );
}

function ReferenceLine({ reference }: { reference: unknown }) {
  if (reference === null || typeof reference !== "object") {
    return <span>{formatValue(reference)}</span>;
  }
  const ref = reference as Record<string, unknown>;
  const path = typeof ref.path === "string" ? ref.path : null;
  const kind = typeof ref.kind === "string" ? ref.kind : null;
  const description = typeof ref.description === "string" ? ref.description : null;
  if (!path && !description) return <span>{formatValue(reference)}</span>;
  return (
    <>
      {kind && <span className="wb-kind-tag">{kind}</span>} {description}
      {path && (
        <div>
          <code className="wb-path">{path}</code>
        </div>
      )}
    </>
  );
}

// ----------------------------------------------------------------- proposed

function ProposedView({
  preview,
  currentValidation,
  busy,
  onConfirm,
  onCancel,
  onPreviewAgain,
  onEditArguments,
  onIssueConfirmToken,
  onAcceptFix,
}: PreviewDialogProps & { preview: Extract<PreviewState, { kind: "proposed" }> }) {
  const body: PreviewBody = preview.body;
  const validation = body.validation;
  const errors = validation?.errors ?? [];
  const warnings = validation?.warnings ?? [];
  const mismatches = body.route_mismatches;
  // One list, two kinds: an offer is an optional change, every other entry
  // repairs the code it names.
  const offers = body.companion_fixes.filter(isOffer);
  const fixes = body.companion_fixes.filter((entry): entry is CompanionRepair => !isOffer(entry));
  const withheld = body.withheld_fixes;
  const acceptedFixes = preview.acceptedFixes ?? [];
  const actionsDisabled = busy || Boolean(preview.stale);
  // The verdict on the proposed document is the service's, never computed here.
  const proposedValid = Boolean(validation?.valid);
  const currentCodes = new Set(
    [...(currentValidation?.errors ?? []), ...(currentValidation?.warnings ?? [])].map(diagKey),
  );
  const [token, setToken] = useState<string | null>(null);

  return (
    <>
      <div
        className="wb-preview-status"
        data-testid="preview-status"
        data-valid={proposedValid ? "true" : "false"}
        data-preview-id={body.preview_id}
      >
        {proposedValid ? (
          <span className="wb-badge wb-badge-ok wb-badge-inline">PROPOSED: VALID</span>
        ) : (
          <span className="wb-badge wb-badge-fail wb-badge-inline">PROPOSED: INVALID</span>
        )}
        <span className="wb-muted">
          {body.origin !== "ui" && <>proposed by {body.origin} · </>}
          on revision {body.base_revision} · {body.diff.length} field change
          {body.diff.length === 1 ? "" : "s"}
        </span>
      </div>

      {preview.stale && (
        <section className="wb-notice wb-notice-warn" role="alert" data-testid="preview-stale">
          <p>
            <strong>This preview is stale.</strong> {preview.stale}
          </p>
          <button type="button" data-testid="preview-again" onClick={onPreviewAgain} disabled={busy}>
            Preview again
          </button>
        </section>
      )}
      {preview.error && (
        <section className="wb-notice wb-notice-error" role="alert" data-testid="preview-error">
          {preview.error}
        </section>
      )}

      <AcceptedFixes fixes={acceptedFixes} />
      <RouteMismatches mismatches={mismatches} />
      <CompanionFixes fixes={fixes} disabled={actionsDisabled} onAccept={onAcceptFix} />
      <WithheldFixes withheld={withheld} />
      <OptionalChanges offers={offers} disabled={actionsDisabled} onAccept={onAcceptFix} />

      <OperationsBlock
        operations={body.operations}
        expanded={body.expanded_operations}
        fromFix={operationsFromFixes(body.operations, acceptedFixes)}
      />

      <section className="wb-preview-section">
        <h3>Changes ({body.diff.length})</h3>
        {body.diff.length === 0 ? (
          <p className="wb-empty" data-testid="diff-empty">
            The batch changes no field.
          </p>
        ) : (
          <table className="wb-table" data-testid="diff-table">
            <thead>
              <tr>
                <th>path</th>
                <th>change</th>
                <th>before</th>
                <th>after</th>
              </tr>
            </thead>
            <tbody>
              {body.diff.map((d, idx) => (
                <DiffRow key={`${idx}-${d.path}`} entry={d} />
              ))}
            </tbody>
          </table>
        )}
        <GraphDiffLine diff={body.graph_diff} />
      </section>

      <section className="wb-preview-section" data-testid="preview-validation">
        <h3>
          Validation of the proposed document: {errors.length} error
          {errors.length === 1 ? "" : "s"}, {warnings.length} warning
          {warnings.length === 1 ? "" : "s"}
        </h3>
        {errors.length === 0 && warnings.length === 0 && (
          <p className="wb-empty">No diagnostics.</p>
        )}
        {errors.length > 0 && (
          <ul className="wb-diag-codes" data-testid="preview-errors">
            {errors.map((d, idx) => (
              <DiagLine key={`e-${idx}`} diag={d} isNew={!currentCodes.has(diagKey(d))} />
            ))}
          </ul>
        )}
        {warnings.length > 0 && (
          <ul className="wb-diag-codes" data-testid="preview-warnings">
            {warnings.map((d, idx) => (
              <DiagLine key={`w-${idx}`} diag={d} isNew={!currentCodes.has(diagKey(d))} />
            ))}
          </ul>
        )}
      </section>

      {body.money_facts.length > 0 && (
        <section className="wb-preview-section">
          <h3>Money this batch writes ({body.money_facts.length})</h3>
          <table className="wb-table" data-testid="money-facts">
            <thead>
              <tr>
                <th>amount</th>
                <th>profile and field</th>
                <th>holder</th>
                <th>opening amount</th>
                <th>payment source</th>
                <th>runtime resolution</th>
              </tr>
            </thead>
            <tbody>
              {body.money_facts.map((fact, idx) => (
                <MoneyFactRow key={idx} fact={fact} />
              ))}
            </tbody>
          </table>
        </section>
      )}

      {body.removed.length > 0 && (
        <section className="wb-preview-section">
          <h3>Will be removed ({body.removed.length})</h3>
          <ul className="wb-ref-list" data-testid="preview-removed">
            {body.removed.map((r, idx) => (
              <li key={idx} data-testid="removed-row">
                <span className="wb-kind-tag">{r.kind}</span> <strong>{r.id}</strong>{" "}
                <code className="wb-path">{r.path}</code>
                {r.why && <span className="wb-muted"> — {r.why}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}

      {body.rebound.length > 0 && (
        <section className="wb-preview-section">
          <h3>Will be rebound ({body.rebound.length})</h3>
          <ul className="wb-ref-list" data-testid="preview-rebound">
            {body.rebound.map((r, idx) => (
              <li key={idx} data-testid="rebound-row">
                <code className="wb-path">{r.path}</code>: {formatValue(r.from)} →{" "}
                {formatValue(r.to)}
              </li>
            ))}
          </ul>
        </section>
      )}

      {body.notes.length > 0 && (
        <section className="wb-preview-section">
          <h3>Notes</h3>
          <ul className="wb-ref-list" data-testid="preview-notes">
            {body.notes.map((n, idx) => (
              <li
                key={idx}
                data-testid="preview-note"
                data-kind={n.kind}
                data-operation={n.operation}
                data-from-kit={n.from_kit ?? undefined}
              >
                <span className="wb-kind-tag" data-testid="preview-note-kind">
                  {n.kind}
                </span>{" "}
                <span data-testid="preview-note-message">{n.message}</span>{" "}
                <span className="wb-muted wb-note-operation">
                  written by{" "}
                  <code className="wb-code" data-testid="preview-note-operation">
                    {n.operation}
                  </code>
                  {n.from_kit && n.from_kit !== n.operation && <> of {n.from_kit}</>}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {!proposedValid && (
        <p className="wb-notice wb-notice-warn" data-testid="preview-invalid-note">
          The proposed document still has hard errors. You can confirm it: a draft may be
          invalid, and it can be edited, saved and visualized. It cannot be exported until
          the loader accepts it.
        </p>
      )}

      {token && (
        <p className="wb-notice" data-testid="confirm-token">
          Confirmation token for the MCP host: <code>{token}</code>
        </p>
      )}

      <footer className="wb-modal-actions">
        <button
          type="button"
          className="wb-btn-primary"
          data-testid="preview-confirm"
          onClick={onConfirm}
          disabled={actionsDisabled}
        >
          {proposedValid ? "Confirm" : "Confirm (draft stays invalid)"}
        </button>
        {onEditArguments && (
          <button type="button" data-testid="preview-edit" onClick={onEditArguments} disabled={busy}>
            Edit arguments
          </button>
        )}
        {onIssueConfirmToken && body.origin !== "ui" && (
          <button
            type="button"
            data-testid="preview-issue-token"
            disabled={busy || Boolean(preview.stale)}
            title="Issue this page's confirmation of the preview, for an MCP host to pass to apply_preview"
            onClick={() => {
              void onIssueConfirmToken().then((t) => setToken(t));
            }}
          >
            Issue confirmation token
          </button>
        )}
        <button type="button" data-testid="preview-cancel" onClick={onCancel}>
          Cancel
        </button>
      </footer>
    </>
  );
}

function diagKey(d: Diagnostic): string {
  return `${d.severity}|${d.code}|${d.path ?? ""}|${d.message}`;
}

function DiagLine({ diag, isNew }: { diag: Diagnostic; isNew: boolean }) {
  return (
    <li
      className={`wb-diag-line wb-diag-line-${diag.severity}`}
      data-testid="preview-diagnostic"
      data-code={diag.code}
      data-severity={diag.severity}
      data-new={isNew ? "true" : "false"}
    >
      <code className="wb-code">{diag.code}</code>
      {isNew && <span className="wb-tag-new">new</span>}
      <span>{diag.message}</span>
      {diag.path && <span className="wb-diag-path"> @ {diag.path}</span>}
    </li>
  );
}

const isOffer = (entry: CompanionFix): entry is CompanionOffer => entry.kind === "offer";

/** Which operations of a batch the author added from `companion_fixes[]`:
 *  the entries were appended in the order they were accepted, so they are the
 *  tail of the batch. Maps the index of each such operation to the entry it
 *  came from (a fix or an optional change). */
export function operationsFromFixes(
  operations: OperationCall[],
  accepted: CompanionFix[],
): Map<number, CompanionFix> {
  const marks = new Map<number, CompanionFix>();
  let end = operations.length;
  for (let i = accepted.length - 1; i >= 0; i -= 1) {
    const fix = accepted[i];
    const start = end - fix.operations.length;
    if (start < 0) break;
    for (let at = start; at < end; at += 1) marks.set(at, fix);
    end = start;
  }
  return marks;
}

/** One line per entry of `companion_fixes[]` the author added to this batch. */
function AcceptedFixes({ fixes }: { fixes: CompanionFix[] }) {
  if (fixes.length === 0) return null;
  return (
    <section className="wb-notice wb-fix-accepted" data-testid="companion-fixes-accepted">
      {fixes.map((fix, idx) =>
        isOffer(fix) ? (
          <p
            key={`${idx}-${fix.fix_id}`}
            data-testid="companion-offer-accepted"
            data-kind="offer"
            data-fix-id={fix.fix_id}
          >
            An optional change you chose is part of this batch now (
            {countOf(fix.operations.length, "operation")}:{" "}
            {fix.operations.map((call) => call.op).join(", ")}). Nothing is applied until you
            confirm.
          </p>
        ) : (
          <p
            key={`${idx}-${fix.fix_id}`}
            data-testid="companion-fix-accepted"
            data-kind="fix"
            data-fix-id={fix.fix_id}
            data-code={fix.code}
          >
            The fix for <code className="wb-code">{fix.code}</code> is part of this batch now (
            {countOf(fix.operations.length, "operation")}). Nothing is applied until you confirm.
          </p>
        ),
      )}
    </section>
  );
}

const countOf = (n: number, noun: string) => `${n} ${noun}${n === 1 ? "" : "s"}`;

function PartyCell({ party, testId }: { party: RouteParty | undefined; testId: string }) {
  return (
    <td data-testid={testId}>
      <strong>{party?.product_id ?? "?"}</strong>
      {party?.vendor_id && <div className="wb-muted">of {party.vendor_id}</div>}
    </td>
  );
}

function IdList({ ids }: { ids: string[] }) {
  return (
    <span className="wb-code-list">
      {ids.map((id) => (
        <code key={id} className="wb-mismatch-id">
          {id}
        </code>
      ))}
    </span>
  );
}

/** The consequence as a sentence of its own. The words are the service's. */
function sentence(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return trimmed;
  const capital = trimmed.charAt(0).toUpperCase() + trimmed.slice(1);
  return /[.!?]$/.test(capital) ? capital : `${capital}.`;
}

/**
 * The routes on which money would not move, as warnings. A mismatch is an
 * editor finding, not a diagnostic of the loader: nothing here speaks of the
 * validity of the document, and Confirm is not touched by it.
 */
function RouteMismatches({ mismatches }: { mismatches: RouteMismatch[] }) {
  if (mismatches.length === 0) return null;
  return (
    <section
      className="wb-notice wb-notice-warn wb-route-mismatches"
      aria-label="Route warnings"
      data-testid="preview-route-mismatches"
      data-count={mismatches.length}
    >
      <h3>
        <span className="wb-tag-warning">warning</span>
        {mismatches.length === 1
          ? "On 1 route the balance would not move"
          : `On ${mismatches.length} routes the balance would not move`}
      </h3>
      <p>
        A purchase or a refund reaches the instrument under an id its issuer profile does not
        post on. This is a finding of the editor, so the batch can be confirmed as it is.
        Whether the proposal is valid is the loader's answer: the status above and the
        Validation section below. To make the money move, give the route and the profile the
        same id.
      </p>
      <table className="wb-table">
        <thead>
          <tr>
            <th>channel</th>
            <th>instrument</th>
            <th>message</th>
            <th>arrives as</th>
            <th>the profile posts on</th>
            <th>consequence</th>
          </tr>
        </thead>
        <tbody>
          {mismatches.map((m, idx) => {
            const arriving = m.arriving_ids ?? [];
            const posted = m.posted_ids ?? [];
            return (
              <tr
                key={idx}
                data-testid="route-mismatch"
                data-message={m.message}
                data-direction={m.direction}
                title={m.text}
              >
                <PartyCell party={m.channel} testId="mismatch-channel" />
                <PartyCell party={m.instrument} testId="mismatch-instrument" />
                <td data-testid="mismatch-message">
                  {m.message}
                  {m.direction && <div className="wb-muted">{m.direction}</div>}
                </td>
                <td data-testid="mismatch-arriving">
                  <IdList ids={arriving} />
                </td>
                <td data-testid="mismatch-posted">
                  {posted.length > 0 ? (
                    <IdList ids={posted} />
                  ) : (
                    <span>no id{m.direction ? ` for a ${m.direction}` : ""}</span>
                  )}
                  <div className="wb-muted" data-testid="mismatch-profile">
                    profile {m.pipeline_profile_id}
                  </div>
                </td>
                <td className="wb-mismatch-consequence" data-testid="mismatch-consequence">
                  {sentence(m.consequence ?? "")}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

/** The operations an entry of `companion_fixes[]` would add, as a list. */
function EntryOperations({ operations, testId }: { operations: OperationCall[]; testId: string }) {
  return (
    <ol className="wb-op-list" data-testid={`${testId}-operations`}>
      {operations.map((op, idx) => (
        <li key={idx} data-testid={`${testId}-operation`} data-op={op.op}>
          <strong>{op.op}</strong> <code className="wb-args">{formatValue(op.args ?? {})}</code>
        </li>
      ))}
    </ol>
  );
}

/** The one action of an entry of `companion_fixes[]`, a fix or an optional
 *  change alike: preview the batch again with the entry's operations added. */
function AcceptAction({
  entry,
  testId,
  disabled,
  onAccept,
}: {
  entry: CompanionFix;
  testId: string;
  disabled: boolean;
  onAccept?: (fix: CompanionFix) => void;
}) {
  if (!onAccept) return null;
  const count = (entry.operations ?? []).length;
  return (
    <button
      type="button"
      data-testid={testId}
      disabled={disabled || count === 0}
      title="Preview this batch again with these operations added at its end. Nothing is applied until you confirm."
      onClick={() => onAccept(entry)}
    >
      Add {countOf(count, "operation")} to this batch and preview again
    </button>
  );
}

/**
 * The companion fixes the preview offers. A fix is never applied here: its
 * action hands it to `onAccept`, which previews the batch with the fix's
 * operations added. While that request runs, or once the preview is stale,
 * the action is disabled.
 */
function CompanionFixes({
  fixes,
  disabled,
  onAccept,
}: {
  fixes: CompanionRepair[];
  disabled: boolean;
  onAccept?: (fix: CompanionFix) => void;
}) {
  if (fixes.length === 0) return null;
  return (
    <section
      className="wb-preview-section wb-companion-fixes"
      data-testid="preview-companion-fixes"
      data-count={fixes.length}
    >
      <h3>Companion {fixes.length === 1 ? "fix" : "fixes"} ({fixes.length})</h3>
      <p className="wb-muted">
        Operations that repair an error this batch leaves. Nothing is added unless you choose
        it; adding a fix previews the whole batch again.
      </p>
      <ul className="wb-fix-list">
        {fixes.map((fix) => (
          <li
            key={fix.fix_id}
            className="wb-fix"
            data-testid="companion-fix"
            data-kind="fix"
            data-fix-id={fix.fix_id}
            data-code={fix.code}
          >
            <div className="wb-fix-head">
              <span className="wb-muted">repairs</span>{" "}
              <code className="wb-code" data-testid="companion-fix-code">
                {fix.code}
              </code>
            </div>
            <p data-testid="companion-fix-text">{fix.text}</p>
            <EntryOperations operations={fix.operations ?? []} testId="companion-fix" />
            <AcceptAction
              entry={fix}
              testId="companion-fix-accept"
              disabled={disabled}
              onAccept={onAccept}
            />
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * The fixes the preview does not offer (ADR-0012 decision 38): for each, the
 * code a fix would have repaired, that no fix is offered, and the service's
 * sentence that says for which contract sides and why. There is nothing to
 * accept, so the block has no action; the error, if the batch leaves it, is
 * in the Validation section like any other.
 */
function WithheldFixes({ withheld }: { withheld: WithheldFix[] }) {
  if (withheld.length === 0) return null;
  return (
    <section
      className="wb-preview-section wb-withheld-fixes"
      aria-label="Fixes that are not offered"
      data-testid="preview-withheld-fixes"
      data-count={withheld.length}
    >
      <h3>No fix is offered ({withheld.length})</h3>
      <p className="wb-muted">
        The editor has no operations to add here, and says why. Repair it with operations of
        your own, in this batch or a later one.
      </p>
      <ul className="wb-fix-list">
        {withheld.map((entry, idx) => (
          <li
            key={`${idx}-${entry.code}`}
            className="wb-fix wb-fix-withheld"
            data-testid="withheld-fix"
            data-code={entry.code}
            data-reason={entry.reason}
          >
            <div className="wb-fix-head">
              <span className="wb-muted">a fix would have repaired</span>{" "}
              <code className="wb-code" data-testid="withheld-fix-code">
                {entry.code}
              </code>
            </div>
            <p data-testid="withheld-fix-text">{entry.text}</p>
            <p className="wb-muted wb-withheld-reason">
              reason <code data-testid="withheld-fix-reason">{entry.reason}</code>
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * The optional changes the preview offers (ADR-0012 decision 34). Unlike a
 * fix, an optional change repairs nothing: the batch is as valid without it,
 * and leaving it out is a choice the author may well mean (a fee meant only
 * for unbanked loads stays as written). So the block says it is optional,
 * selects nothing, and leaves Confirm as it is. Its one action is the fix's:
 * preview the batch again with the operations added.
 */
function OptionalChanges({
  offers,
  disabled,
  onAccept,
}: {
  offers: CompanionOffer[];
  disabled: boolean;
  onAccept?: (fix: CompanionFix) => void;
}) {
  if (offers.length === 0) return null;
  return (
    <section
      className="wb-preview-section wb-companion-offers"
      aria-label="Optional changes"
      data-testid="preview-optional-changes"
      data-count={offers.length}
    >
      <h3>
        Optional {offers.length === 1 ? "change" : "changes"} ({offers.length})
      </h3>
      <p className="wb-muted" data-testid="optional-changes-lead">
        Not part of this batch, and not needed to confirm it: the batch is as valid without{" "}
        {offers.length === 1 ? "it" : "them"}. Nothing is added unless you choose it; what you
        leave out stays as it is written. Adding one previews the whole batch again.
      </p>
      <ul className="wb-fix-list">
        {offers.map((offer) => (
          <li
            key={offer.fix_id}
            className="wb-fix wb-fix-offer"
            data-testid="companion-offer"
            data-kind="offer"
            data-fix-id={offer.fix_id}
          >
            <div className="wb-fix-head">
              <span className="wb-tag-optional">optional</span>
            </div>
            <p data-testid="companion-offer-text">{offer.text}</p>
            <EntryOperations operations={offer.operations ?? []} testId="companion-offer" />
            <AcceptAction
              entry={offer}
              testId="companion-offer-accept"
              disabled={disabled}
              onAccept={onAccept}
            />
          </li>
        ))}
      </ul>
    </section>
  );
}

function OperationsBlock({
  operations,
  expanded,
  fromFix,
}: {
  operations: OperationCall[];
  expanded: ExpandedOperation[] | null;
  /** Index of an operation the author added from `companion_fixes[]` -> the
   *  entry it came from. */
  fromFix?: ReadonlyMap<number, CompanionFix>;
}) {
  // The expanded batch is worth its own list only when it differs: a kit.
  const showExpanded =
    expanded !== null &&
    (expanded.length !== operations.length || expanded.some((e) => e.from_kit));
  return (
    <section className="wb-preview-section">
      <h3>Operations ({operations.length})</h3>
      <ol className="wb-op-list" data-testid="preview-operations">
        {operations.map((op, idx) => {
          const from = fromFix?.get(idx);
          return (
            <li
              key={idx}
              data-testid="preview-operation"
              data-op={op.op}
              data-from-fix={from && !isOffer(from) ? from.code : undefined}
              data-from-offer={from && isOffer(from) ? from.fix_id : undefined}
            >
              <strong>{op.op}</strong>
              {from && (
                <span className="wb-muted">
                  {isOffer(from) ? " optional change you added" : ` companion fix for ${from.code}`}
                </span>
              )}{" "}
              <code className="wb-args">{formatValue(op.args ?? {})}</code>
            </li>
          );
        })}
      </ol>
      {expanded !== null && (
        <details open={showExpanded} data-testid="preview-expanded">
          <summary>Expanded batch ({expanded.length})</summary>
          <ol className="wb-op-list">
            {expanded.map((op, idx) => (
              <li key={idx} data-testid="expanded-operation" data-op={op.op}>
                <strong>{op.op}</strong>
                {op.from_kit && <span className="wb-muted"> from {op.from_kit}</span>}{" "}
                <code className="wb-args">{formatValue(op.args ?? {})}</code>
              </li>
            ))}
          </ol>
        </details>
      )}
    </section>
  );
}

function ValueCell({ value, testId }: { value: unknown; testId: string }) {
  if (isStructured(value)) {
    return (
      <td data-testid={testId}>
        <pre className="wb-block">{formatBlock(value)}</pre>
      </td>
    );
  }
  return <td data-testid={testId}>{formatValue(value)}</td>;
}

function DiffRow({ entry }: { entry: DiffEntry }) {
  return (
    <tr data-testid="diff-row" data-path={entry.path} data-change={entry.change}>
      <td>
        <code className="wb-path">{entry.path}</code>
      </td>
      <td className={`wb-change wb-change-${entry.change}`}>{entry.change}</td>
      <ValueCell value={entry.before} testId="diff-before" />
      <ValueCell value={entry.after} testId="diff-after" />
    </tr>
  );
}

const isNumber = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

/**
 * The opening amount of a money fact, in words. The service gives a number,
 * or an object: `{amount, currency}` with the bound the amount is held to
 * (`at_least`: what it must cover; `expected`: what the world requires it to
 * equal), or `{from, raised_by, to}` for an amount a kit raises. Any other
 * shape is shown as the JSON the service sent.
 */
export function formatOpeningAmount(value: unknown): string {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return formatValue(value);
  }
  const fact = value as Record<string, unknown>;
  const keys = Object.keys(fact);
  const only = (...allowed: string[]) => keys.every((k) => allowed.includes(k));
  if (
    isNumber(fact.amount) &&
    only("amount", "currency", "at_least", "expected") &&
    (fact.currency === undefined || fact.currency === null || typeof fact.currency === "string") &&
    (fact.at_least === undefined || isNumber(fact.at_least)) &&
    (fact.expected === undefined || isNumber(fact.expected))
  ) {
    const unit = fact.currency ? ` ${fact.currency}` : "";
    const bounds: string[] = [];
    if (isNumber(fact.at_least)) bounds.push(`at least ${fact.at_least}${unit}`);
    if (isNumber(fact.expected)) bounds.push(`expected ${fact.expected}${unit}`);
    return `${fact.amount}${unit}${bounds.length > 0 ? ` (${bounds.join(", ")})` : ""}`;
  }
  if (
    isNumber(fact.from) &&
    isNumber(fact.raised_by) &&
    isNumber(fact.to) &&
    only("from", "raised_by", "to")
  ) {
    return `${fact.from} raised by ${fact.raised_by} to ${fact.to}`;
  }
  return formatValue(value);
}

function MoneyFactRow({ fact }: { fact: MoneyFact }) {
  return (
    <tr data-testid="money-fact-row">
      <td>
        {fact.amount}
        {fact.from_kit && <div className="wb-muted">{fact.from_kit}</div>}
      </td>
      <td data-testid="money-fact-field">{fact.profile_and_field}</td>
      <td data-testid="money-fact-holder">{fact.holder}</td>
      <td data-testid="money-fact-opening">{formatOpeningAmount(fact.opening_amount)}</td>
      <td data-testid="money-fact-source">{fact.payment_source}</td>
      <td data-testid="money-fact-resolution">{fact.runtime_resolution}</td>
    </tr>
  );
}

function GraphDiffLine({ diff }: { diff: GraphDiff | undefined }) {
  if (!diff) return null;
  const parts: [string, string[]][] = [
    ["nodes added", diff.nodes_added ?? []],
    ["nodes removed", diff.nodes_removed ?? []],
    ["nodes changed", diff.nodes_changed ?? []],
    ["edges added", diff.edges_added ?? []],
    ["edges removed", diff.edges_removed ?? []],
  ];
  const any = parts.some(([, ids]) => ids.length > 0);
  return (
    <details className="wb-graph-diff" data-testid="graph-diff">
      <summary>
        Graph:{" "}
        {any
          ? parts
              .filter(([, ids]) => ids.length > 0)
              .map(([label, ids]) => `${ids.length} ${label}`)
              .join(", ")
          : "no change"}
      </summary>
      {parts
        .filter(([, ids]) => ids.length > 0)
        .map(([label, ids]) => (
          <div key={label} className="wb-graph-diff-part">
            <span className="wb-muted">{label}</span>
            <ul>
              {ids.map((id) => (
                <li key={id}>
                  <code>{id}</code>
                </li>
              ))}
            </ul>
          </div>
        ))}
    </details>
  );
}
