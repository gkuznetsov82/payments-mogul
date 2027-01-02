// What sits under the chrome on every view (chapter 104 §Chrome): the banner
// of a draft with hard errors, the proposals that wait for the author, and
// the result of the last save and the last export.

import type { ExportOutcome } from "../hooks/useEditorSession";
import type { SaveResult, SessionState } from "../lib/editorTypes";

export interface NoticesProps {
  session: SessionState | null;
  savedDraft: SaveResult | null;
  exportOutcome: ExportOutcome | null;
  onOpenPending: (previewId: string) => void;
  onDismissSaved: () => void;
  onDismissExport: () => void;
}

export function Notices({
  session,
  savedDraft,
  exportOutcome,
  onOpenPending,
  onDismissSaved,
  onDismissExport,
}: NoticesProps) {
  const hardErrorCount = session ? session.validation.errors.length : 0;
  // Proposals of the assistant or an MCP host that wait for the user.
  const waitingPreviews = (session?.pending_previews ?? []).filter(
    (p) => p.origin !== "ui" && p.base_revision === session?.revision,
  );
  return (
    <>
      {session && !session.validation.valid && (
        <div
          className="wb-notice wb-notice-warn wb-banner"
          role="status"
          data-testid="draft-banner"
          data-error-count={hardErrorCount}
        >
          <strong>Draft with hard errors</strong> ({hardErrorCount}). The world can be edited,
          saved and visualized. It cannot be exported until the loader accepts it.
          {!session.document.parses && (
            <>
              {" "}
              The draft text is not a YAML mapping, so no operation applies to it: close the
              draft, correct the text, and open it again.
            </>
          )}
        </div>
      )}

      {session && waitingPreviews.length > 0 && (
        <div className="wb-notice wb-banner" data-testid="pending-previews">
          Proposed batches waiting for you:
          {waitingPreviews.map((p) => (
            <button
              key={p.preview_id}
              type="button"
              data-testid="pending-preview"
              data-preview-id={p.preview_id}
              onClick={() => onOpenPending(p.preview_id)}
            >
              Review {p.operations.join(", ")} ({p.origin})
            </button>
          ))}
        </div>
      )}

      {savedDraft && (
        <div
          className="wb-notice wb-banner"
          role="status"
          data-testid="save-result"
          data-valid={savedDraft.valid ? "true" : "false"}
        >
          Saved draft <strong>{savedDraft.label}</strong> ({savedDraft.draft_id}) to{" "}
          <code>{savedDraft.path}</code>
          {!savedDraft.valid && (
            <>
              {" "}
              with its hard errors ({[...new Set(savedDraft.error_codes)].join(", ")}). A saved
              draft is not an export.
            </>
          )}{" "}
          <button type="button" className="wb-link-btn" onClick={onDismissSaved}>
            dismiss
          </button>
        </div>
      )}

      {exportOutcome && exportOutcome.ok && (
        <div className="wb-notice wb-banner" role="status" data-testid="export-result">
          Exported the normalized YAML ({exportOutcome.result.normalized_yaml.length} characters
          {exportOutcome.result.warnings.length > 0 &&
            `, ${exportOutcome.result.warnings.length} warning(s)`}
          ).{" "}
          <button type="button" className="wb-link-btn" onClick={onDismissExport}>
            dismiss
          </button>
        </div>
      )}
      {exportOutcome && !exportOutcome.ok && (
        <div
          className="wb-notice wb-notice-error wb-banner"
          role="alert"
          data-testid="export-refusal"
          data-reason={exportOutcome.reason ?? ""}
        >
          <strong>Export refused.</strong> {exportOutcome.message}
          {exportOutcome.errors.length > 0 && (
            <ul className="wb-diag-codes">
              {exportOutcome.errors.map((d, idx) => (
                <li key={idx} data-testid="export-error" data-code={d.code}>
                  <code className="wb-code">{d.code}</code> {d.message}
                  {d.path && <span className="wb-diag-path"> @ {d.path}</span>}
                </li>
              ))}
            </ul>
          )}
          <button type="button" className="wb-link-btn" onClick={onDismissExport}>
            dismiss
          </button>
        </div>
      )}
    </>
  );
}
