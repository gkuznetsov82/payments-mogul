// "Closing a dirty session asks to save, discard, or cancel" (spec 97
// §Document model, ADR-0012 decision 20). Cancel leaves the session open.
//
// PROPS
//   label      the draft's label, shown in the question
//   reason     what the user was about to do (for the text only)
//   busy       disables the buttons while the close runs
//   onChoose   "save" | "discard" | "cancel"

import type { DirtyChoice } from "../lib/editorTypes";
import { Modal } from "./Modal";

export interface DirtyDialogProps {
  label: string;
  reason?: string;
  busy?: boolean;
  onChoose: (choice: DirtyChoice) => void;
}

export function DirtyDialog({ label, reason, busy = false, onChoose }: DirtyDialogProps) {
  return (
    <Modal title="Unsaved changes" testId="dirty-dialog" onDismiss={() => onChoose("cancel")}>
      <p>
        The draft <strong>{label}</strong> has changes that are neither saved as a draft nor
        exported{reason ? `. ${reason}` : "."}
      </p>
      <p className="wb-muted">
        Save writes the draft, valid or not, to the local drafts directory. Discard drops the
        changes. Cancel keeps the draft open.
      </p>
      <footer className="wb-modal-actions">
        <button
          type="button"
          className="wb-btn-primary"
          data-testid="dirty-save"
          disabled={busy}
          onClick={() => onChoose("save")}
        >
          Save draft
        </button>
        <button
          type="button"
          className="wb-btn-danger"
          data-testid="dirty-discard"
          disabled={busy}
          onClick={() => onChoose("discard")}
        >
          Discard
        </button>
        <button type="button" data-testid="dirty-cancel" onClick={() => onChoose("cancel")}>
          Cancel
        </button>
      </footer>
    </Modal>
  );
}
