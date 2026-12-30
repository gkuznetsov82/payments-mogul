// A modal surface for the editor dialogs (preview, operation form, drafts,
// unsaved changes). Escape and the backdrop call `onDismiss` when it is given.

import { useEffect, type ReactNode } from "react";

export interface ModalProps {
  title: string;
  /** `data-testid` of the dialog element. */
  testId: string;
  children: ReactNode;
  onDismiss?: () => void;
  /** Wider layout for the preview dialog. */
  wide?: boolean;
}

export function Modal({ title, testId, children, onDismiss, wide = false }: ModalProps) {
  useEffect(() => {
    if (!onDismiss) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onDismiss();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onDismiss]);

  return (
    <div
      className="wb-modal-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onDismiss?.();
      }}
    >
      <div
        className={`wb-modal${wide ? " wb-modal-wide" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        data-testid={testId}
      >
        <header className="wb-modal-head">
          <h2>{title}</h2>
          {onDismiss && (
            <button
              type="button"
              className="wb-modal-close"
              aria-label="Close dialog"
              onClick={onDismiss}
            >
              ×
            </button>
          )}
        </header>
        <div className="wb-modal-body">{children}</div>
      </div>
    </div>
  );
}
