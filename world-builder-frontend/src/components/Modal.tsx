// A modal surface for the editor dialogs (preview, operation form, drafts,
// unsaved changes). Escape and the backdrop call `onDismiss` when it is given.
//
// Keyboard focus. The dialog says `aria-modal`, so it behaves as one:
//   - when it opens it takes the focus (the dialog element itself, unless
//     something inside it already has it), so the next Tab lands on its
//     first control and not on the page behind the backdrop;
//   - Tab and Shift+Tab stay inside it and wrap around at its ends;
//   - when it closes, the focus goes back to the control that opened it.
// Dialogs may follow one another (the operation form closes into the
// preview) or sit on top of one another: only the one opened last holds the
// focus, and a dialog opened from inside another returns the focus to the
// control that opened the first.

import { useEffect, useRef, type ReactNode } from "react";

export interface ModalProps {
  title: string;
  /** `data-testid` of the dialog element. */
  testId: string;
  children: ReactNode;
  onDismiss?: () => void;
  /** Wider layout for the preview dialog. */
  wide?: boolean;
  /** The content lays out its own scrolling region and a footer that stays
   *  in view under it (the operation form): the body of the dialog does not
   *  scroll and has no padding of its own. */
  fill?: boolean;
}

interface OpenDialog {
  element: HTMLElement;
  /** What had the focus when the dialog opened, to give it back. */
  opener: HTMLElement | null;
}

/** The dialogs that are open, the one opened last at the end. */
const openDialogs: OpenDialog[] = [];

const FOCUSABLE = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled]):not([type='hidden'])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "summary",
  "[tabindex]:not([tabindex='-1'])",
].join(", ");

/** The controls of a dialog the Tab key stops at, in document order. */
export function tabStops(dialog: HTMLElement): HTMLElement[] {
  return Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => {
    if (el.tabIndex < 0 || el.hidden) return false;
    // Inside a folded <details> only its own summary can be reached.
    for (let fold = el.parentElement?.closest("details"); fold; fold = fold.parentElement?.closest("details")) {
      if (fold.open) continue;
      const own = el.tagName === "SUMMARY" && el.parentElement === fold;
      if (!own) return false;
    }
    // A browser tells what is not rendered; a test DOM has no layout.
    const visible = (el as HTMLElement & { checkVisibility?: () => boolean }).checkVisibility;
    return typeof visible === "function" ? visible.call(el) : true;
  });
}

export function Modal({ title, testId, children, onDismiss, wide = false, fill = false }: ModalProps) {
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!onDismiss) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onDismiss();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onDismiss]);

  // Take the focus on opening, keep Tab inside, give the focus back on closing.
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    // Opened from inside another dialog: that dialog's opener is the control
    // on the page to go back to, since the dialog may be gone by then.
    const parent = active ? openDialogs.find((open) => open.element.contains(active)) : undefined;
    const entry: OpenDialog = { element: dialog, opener: parent ? parent.opener : active };
    openDialogs.push(entry);
    if (!active || !dialog.contains(active)) dialog.focus({ preventScroll: true });

    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Tab" || e.altKey || e.ctrlKey || e.metaKey) return;
      if (openDialogs[openDialogs.length - 1] !== entry) return;
      const stops = tabStops(dialog);
      const current = document.activeElement;
      if (stops.length === 0) {
        e.preventDefault();
        dialog.focus({ preventScroll: true });
        return;
      }
      const first = stops[0];
      const last = stops[stops.length - 1];
      const inside = current instanceof Node && dialog.contains(current) && current !== dialog;
      if (e.shiftKey) {
        if (!inside || current === first) {
          e.preventDefault();
          last.focus();
        }
      } else if (!inside || current === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);

    return () => {
      document.removeEventListener("keydown", onKey);
      const at = openDialogs.indexOf(entry);
      if (at >= 0) openDialogs.splice(at, 1);
      // The focus was in this dialog (it is nowhere now), not in a dialog
      // that opened meanwhile.
      const now = document.activeElement;
      const lost = !now || now === document.body || dialog.contains(now);
      if (lost && entry.opener && entry.opener.isConnected) entry.opener.focus({ preventScroll: true });
    };
  }, []);

  return (
    <div
      className="wb-modal-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onDismiss?.();
      }}
    >
      <div
        ref={dialogRef}
        className={`wb-modal${wide ? " wb-modal-wide" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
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
        <div className={`wb-modal-body${fill ? " wb-modal-body-fill" : ""}`}>{children}</div>
      </div>
    </div>
  );
}
