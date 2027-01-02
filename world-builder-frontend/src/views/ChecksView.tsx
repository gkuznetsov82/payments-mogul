// Checks: every diagnostic of the world, with its code, its message and its
// location (chapter 104 §Checks; spec 97 §Editor UI).
//
// The list is the session's validation and analysis reports, so it is up to
// date after every confirm, undo and redo; a preview shows its own
// diagnostics in the preview dialog and leaves this list as the draft is.
// Open party opens what a diagnostic names in World, and in Edit the field
// when the location is known. Show on graph opens Graph on the target when
// the diagnostic has one; a diagnostic without one says so.

import { DiagnosticsList } from "../components/DiagnosticsList";
import type { Diagnostic } from "../lib/types";
import { viewPanelId, viewTabId } from "./ViewTabs";

export interface ChecksViewProps {
  /** True when a world is shown: a draft is open, or the viewer has a run. */
  hasWorld: boolean;
  diagnostics: Diagnostic[];
  focusedIndex: number | null;
  noTargetFallback: { code: string; reason: string } | null;
  onOpenParty: (diag: Diagnostic) => void;
  canOpenParty: (diag: Diagnostic) => boolean;
  onShowOnGraph: (diag: Diagnostic) => void;
}

export function ChecksView(props: ChecksViewProps) {
  const errors = props.diagnostics.filter((d) => d.severity === "error").length;
  const warnings = props.diagnostics.length - errors;
  return (
    <section
      role="tabpanel"
      id={viewPanelId("checks")}
      aria-labelledby={viewTabId("checks")}
      className="wb-view wb-view-checks"
      data-testid="view-checks"
    >
      <div className="wb-view-head">
        <h2>Checks</h2>
        <span
          className="wb-meta"
          data-testid="checks-summary"
          data-errors={errors}
          data-warnings={warnings}
        >
          {props.hasWorld
            ? `${props.diagnostics.length} diagnostic${props.diagnostics.length === 1 ? "" : "s"}: ${errors} error${
                errors === 1 ? "" : "s"
              }, ${warnings} warning${warnings === 1 ? "" : "s"}`
            : "No draft is open and nothing has been validated."}
        </span>
      </div>
      <DiagnosticsList
        diagnostics={props.diagnostics}
        focusedIndex={props.focusedIndex}
        noTargetFallback={props.noTargetFallback}
        onOpenParty={props.onOpenParty}
        canOpenParty={props.canOpenParty}
        onShowOnGraph={props.onShowOnGraph}
      />
    </section>
  );
}
