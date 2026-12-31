// Reopen a saved draft (spec 97 §Session API: `GET /drafts` lists id, label,
// saved-at and the valid flag). A draft with hard errors is listed and can be
// reopened like any other; its codes are shown so the author knows what is open.
//
// PROPS
//   drafts     the listing, or null while it loads
//   directory  where the service keeps drafts (outside the repository)
//   busy       disables Open while a draft is opening
//   onOpen     (draftId) => void
//   onCancel   close the dialog

import type { DraftListing } from "../lib/editorTypes";
import { Modal } from "./Modal";

export interface DraftsDialogProps {
  drafts: DraftListing[] | null;
  directory?: string | null;
  busy?: boolean;
  onOpen: (draftId: string) => void;
  onCancel: () => void;
}

function savedAt(text: string): string {
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return text;
  return date.toISOString().replace("T", " ").replace(/\.\d+Z$/, "Z");
}

export function DraftsDialog({
  drafts,
  directory,
  busy = false,
  onOpen,
  onCancel,
}: DraftsDialogProps) {
  return (
    <Modal title="Reopen draft" testId="drafts-dialog" onDismiss={onCancel}>
      {drafts === null && <p className="wb-empty">Loading drafts…</p>}
      {drafts !== null && drafts.length === 0 && (
        <p className="wb-empty" data-testid="drafts-empty">
          No saved drafts.
        </p>
      )}
      {drafts !== null && drafts.length > 0 && (
        <table className="wb-table" data-testid="drafts-table">
          <thead>
            <tr>
              <th>label</th>
              <th>saved at</th>
              <th>validation</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {drafts.map((d) => (
              <tr
                key={d.draft_id}
                data-testid="draft-row"
                data-draft-id={d.draft_id}
                data-valid={d.valid ? "true" : "false"}
              >
                <td>
                  {d.label}
                  {d.autosave && <span className="wb-kind-tag"> autosave</span>}
                  <div className="wb-muted">{d.draft_id}</div>
                </td>
                <td>{savedAt(d.saved_at)}</td>
                <td data-testid="draft-valid">
                  {d.valid ? (
                    <span className="wb-badge wb-badge-ok wb-badge-inline">VALID</span>
                  ) : (
                    <>
                      <span className="wb-badge wb-badge-fail wb-badge-inline">INVALID</span>
                      {d.error_codes.length > 0 && (
                        <div className="wb-muted">{[...new Set(d.error_codes)].join(", ")}</div>
                      )}
                    </>
                  )}
                </td>
                <td>
                  <button
                    type="button"
                    data-testid="draft-open"
                    disabled={busy}
                    onClick={() => onOpen(d.draft_id)}
                  >
                    Open
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {directory && (
        <p className="wb-muted" data-testid="drafts-directory">
          Drafts directory: {directory}
        </p>
      )}
      <footer className="wb-modal-actions">
        <button type="button" data-testid="drafts-cancel" onClick={onCancel}>
          Cancel
        </button>
      </footer>
    </Modal>
  );
}
