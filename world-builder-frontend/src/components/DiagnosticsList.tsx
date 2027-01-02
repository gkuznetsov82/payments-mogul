// The diagnostics list (chapter 104 §Checks; spec 74 §Visualization
// interaction minimums; spec 97 §Editor UI).
//
// One row per diagnostic: its code, its message and its location. A row
// offers two actions and the list decides neither: App.tsx does.
//   Open party     opens the party the diagnostic names in World (in Edit
//                  also the field, when the location is known). A diagnostic
//                  that names no party has a section to open instead; when it
//                  names neither, the action is shown disabled with the reason.
//   Show on graph  offered only when the diagnostic has a graph target; it
//                  opens Graph on that target. A row without one says
//                  "no graph target", as spec 74 requires.
//
// PROPS
//   diagnostics       the rows, in the order given
//   onOpenParty       (diag) => void
//   canOpenParty      (diag) => boolean; default: the diagnostic names a node
//   onShowOnGraph     (diag) => void
//   noTargetFallback  set by the parent when an action found nothing to open
//                     (the node a diagnostic names is not in the graph): the
//                     list says so above the rows
//   focusedIndex      the row last acted on; it is marked

import type { Diagnostic } from "../lib/types";

export interface DiagnosticsListProps {
  diagnostics: Diagnostic[];
  onOpenParty?: (diag: Diagnostic) => void;
  canOpenParty?: (diag: Diagnostic) => boolean;
  onShowOnGraph?: (diag: Diagnostic) => void;
  noTargetFallback?: { code: string; reason: string } | null;
  focusedIndex?: number | null;
}

/** Whether a diagnostic names something the graph draws. */
export function hasGraphTarget(diag: Diagnostic): boolean {
  return Boolean(diag.node_id) || Boolean(diag.edge_id);
}

export function DiagnosticsList({
  diagnostics,
  onOpenParty,
  canOpenParty,
  onShowOnGraph,
  noTargetFallback,
  focusedIndex,
}: DiagnosticsListProps) {
  if (diagnostics.length === 0) {
    return (
      <div className="wb-empty" data-testid="diagnostics-empty">
        No diagnostics.
      </div>
    );
  }

  return (
    <div className="wb-diag-list" role="list" data-testid="diagnostics-list">
      {noTargetFallback && (
        <div
          role="status"
          className="wb-diag-fallback"
          data-testid="diagnostic-no-target-fallback"
        >
          <strong>no graph target</strong>
          <div>
            {noTargetFallback.code}: {noTargetFallback.reason}
          </div>
        </div>
      )}
      {diagnostics.map((d, idx) => {
        const isFocused = focusedIndex === idx;
        const hasTarget = hasGraphTarget(d);
        const partyOpens = canOpenParty ? canOpenParty(d) : Boolean(d.node_id);
        return (
          <div
            key={`${idx}-${d.code}-${d.path ?? ""}`}
            role="listitem"
            data-testid="diagnostic-row"
            data-code={d.code}
            data-severity={d.severity}
            data-has-target={hasTarget ? "true" : "false"}
            data-focused={isFocused ? "true" : "false"}
            className={`wb-diag wb-diag-${d.severity}${isFocused ? " wb-diag-focused" : ""}`}
          >
            <span className="wb-diag-text">
              <span className="wb-diag-code" data-testid="diagnostic-code">
                {d.code}
              </span>
              <span className="wb-diag-msg" data-testid="diagnostic-message">
                {d.message}
              </span>
              {d.path && (
                <span className="wb-diag-path" data-testid="diagnostic-location">
                  @ {d.path}
                </span>
              )}
            </span>
            <span className="wb-diag-actions">
              {onOpenParty && (
                <button
                  type="button"
                  data-testid="open-party"
                  disabled={!partyOpens}
                  title={
                    partyOpens
                      ? "Open what this diagnostic names in World"
                      : "This diagnostic names no party and no config section"
                  }
                  onClick={() => onOpenParty(d)}
                >
                  Open party
                </button>
              )}
              {hasTarget && onShowOnGraph && (
                <button
                  type="button"
                  data-testid="show-on-graph"
                  title="Open Graph on the target of this diagnostic"
                  onClick={() => onShowOnGraph(d)}
                >
                  Show on graph
                </button>
              )}
              {onOpenParty && !partyOpens && (
                <span className="wb-diag-fallback-hint" data-testid="diagnostic-no-party">
                  names no party
                </span>
              )}
              {!hasTarget && (
                <span
                  className="wb-diag-fallback-hint"
                  data-testid="diagnostic-no-target"
                  title="The field this diagnostic names is not drawn on the graph"
                >
                  no graph target
                </span>
              )}
            </span>
          </div>
        );
      })}
    </div>
  );
}
