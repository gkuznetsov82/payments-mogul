// What the page holds between renders that is not a view: the viewer's last
// run, the operation form that is open, and the small rules about them.
// App.tsx owns the state; these are its shapes and the pure functions on them.

import type {
  CatalogEntry,
  OperationCall,
  PreviewBody,
  Refusal,
} from "../lib/editorTypes";
import type {
  AnalysisReport,
  Diagnostic,
  NormalizationReport,
  ValidationReport,
} from "../lib/types";

export type Mode = "validate" | "normalize" | "analyze" | null;

export interface RunState {
  validation: ValidationReport | null;
  normalization: NormalizationReport | null;
  analysis: AnalysisReport | null;
  mode: Mode;
  busy: boolean;
  serverError: string | null;
  /** The YAML text the reports are about: what the last run sent. */
  text: string | null;
}

export function emptyState(): RunState {
  return {
    validation: null,
    normalization: null,
    analysis: null,
    mode: null,
    busy: false,
    serverError: null,
    text: null,
  };
}

/** The template `New world` opens: the blank `v3_runtime` skeleton (spec 97 §Session API). */
export const BLANK_TEMPLATE = "blank_v3";

/** The operation form that is open: a catalog entry and the values it starts from. */
export interface FormState {
  entry: CatalogEntry;
  initialValues: Record<string, unknown>;
  /** Remounts the form when the same operation is opened again. */
  nonce: number;
  /** The refusal of the form's last preview, when the form takes it back on
   *  the arguments it names. */
  refusal: Refusal | null;
  /** The place in the batch tray the form was opened from: its result goes
   *  back there. Null for a form that is not a queued operation. */
  traySlot: number | null;
}

/** Where the open preview was asked from, when that decides where its form
 *  comes back: the kit form of the Kits view. */
export type PreviewOrigin = "kit" | null;

/** The reasons of a refused preview that ask the author for an argument of
 *  the same call: the form stays open on those fields, with the candidates
 *  the refusal lists (spec 97 §Editor UI). Every other refusal is shown by
 *  the preview dialog. */
const FORM_REFUSAL_REASONS = new Set(["missing_argument", "missing_money_fact"]);

/** Whether a refusal names arguments of the refused call. */
export function namesArguments(refusal: Refusal | null): refusal is Refusal {
  const details = refusal?.details;
  if (!details || typeof details !== "object") return false;
  return (
    (Array.isArray(details.missing) && details.missing.length > 0) ||
    (details.candidates !== null && typeof details.candidates === "object") ||
    (Array.isArray(details.fields) && details.fields.length > 0) ||
    typeof details.argument === "string"
  );
}

/** The operation of a refused batch whose form takes the refusal back: the
 *  refusal asks for an argument (a missing argument or money fact, with the
 *  candidates it lists) of the operation at `refusal.index`. Null when the
 *  refusal is the preview dialog's. */
export function refusedSlot(refusal: Refusal | null | undefined, operations: OperationCall[]): number | null {
  if (!refusal || !FORM_REFUSAL_REASONS.has(refusal.reason) || !namesArguments(refusal)) return null;
  const index =
    typeof refusal.index === "number" ? refusal.index : operations.length === 1 ? 0 : null;
  if (index === null || !Number.isInteger(index) || index < 0 || index >= operations.length) return null;
  return index;
}

/** A dirty session was about to be closed: what for, and what to do once it is. */
export interface DirtyPrompt {
  reason: string;
  next: (() => void | Promise<void>) | null;
}

/** The confirmed previews at the top of the draft's undo and redo stacks, as
 *  far as the page knows them, and the revision they are known for. */
export interface KnownHistory {
  sessionId: string;
  revision: number;
  undo: PreviewBody[];
  redo: PreviewBody[];
}

/** Every diagnostic of a world, as Checks lists them. */
export function collectDiagnostics(
  analysis: AnalysisReport | null,
  validation: ValidationReport | null,
  mergeValidation: boolean,
): Diagnostic[] {
  const out: Diagnostic[] = [];
  if (analysis) {
    out.push(...analysis.errors, ...analysis.warnings, ...analysis.unresolved_refs);
    if (mergeValidation && validation) {
      // A session carries both reports. Whatever the loader reported is listed,
      // also when the analysis did not repeat it.
      const seen = new Set(out.map(diagnosticKey));
      for (const d of [...validation.errors, ...validation.warnings]) {
        if (!seen.has(diagnosticKey(d))) out.push(d);
      }
    }
  } else if (validation) {
    out.push(...validation.errors, ...validation.warnings);
  }
  return out;
}

function diagnosticKey(d: Diagnostic): string {
  return `${d.severity}|${d.code}|${d.path ?? ""}|${d.message}`;
}

/** The verdict shown is the service's. With a session open it is the
 *  session's validation report and nothing else (spec 97 criterion 9). With
 *  none it is the verdict of the last run, and only while Draft still holds
 *  the text that run sent: an edited text has not been validated, so the
 *  badge is back to "no run" until it is. */
export function ValidBadge({
  sessionValidation,
  run,
  paneText,
}: {
  sessionValidation: ValidationReport | null;
  run: RunState;
  paneText: string;
}) {
  const ofRun = run.analysis ?? run.validation ?? run.normalization;
  const edited = !sessionValidation && ofRun !== null && run.text !== paneText;
  const v = sessionValidation ?? (edited ? null : ofRun);
  if (!v) {
    return (
      <span
        className="wb-badge wb-badge-muted"
        data-testid="valid-badge"
        data-valid="unknown"
        title={edited ? "The YAML text changed since the last run" : undefined}
      >
        no run
      </span>
    );
  }
  if (v.valid) {
    return (
      <span className="wb-badge wb-badge-ok" data-testid="valid-badge" data-valid="true">
        VALID
      </span>
    );
  }
  return (
    <span className="wb-badge wb-badge-fail" data-testid="valid-badge" data-valid="false">
      INVALID
    </span>
  );
}
