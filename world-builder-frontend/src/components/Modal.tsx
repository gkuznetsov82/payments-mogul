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
// preview) or sit on top of one another. Only the one opened last holds the
// focus and takes the keys: Escape dismisses that one and no dialog under
// it. When it closes while the dialog it was opened over is still open, the
// focus goes back into that dialog, to the control that had it; when that
// dialog is gone too, to the control on the page that opened the first.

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
  /** The control on the page to give the focus back to. */
  opener: HTMLElement | null;
  /** The dialog this one was opened over, and what had the focus in it. */
  over: OpenDialog | null;
  overFocus: HTMLElement | null;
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
  const dismissRef = useRef(onDismiss);
  dismissRef.current = onDismiss;

  // Take the focus on opening, keep Tab inside, give the focus back on
  // closing. The keys are the top dialog's alone.
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    // Opened over another dialog (from inside it, or while it is open): that
    // dialog's opener is the control on the page to go back to once both are
    // gone.
    const over =
      (active ? openDialogs.find((open) => open.element.contains(active)) : undefined) ??
      openDialogs[openDialogs.length - 1] ??
      null;
    const entry: OpenDialog = {
      element: dialog,
      opener: over ? over.opener : active,
      over,
      overFocus: over && active && over.element.contains(active) ? active : null,
    };
    openDialogs.push(entry);
    if (!active || !dialog.contains(active)) dialog.focus({ preventScroll: true });

    const onKey = (e: KeyboardEvent) => {
      if (openDialogs[openDialogs.length - 1] !== entry) return;
      if (e.key === "Escape") {
        // One Escape closes one dialog. The listeners of the dialogs under
        // this one ran before it (they were added first) and left the key.
        dismissRef.current?.();
        return;
      }
      if (e.key !== "Tab" || e.altKey || e.ctrlKey || e.metaKey) return;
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
      if (!lost) return;
      if (entry.over && openDialogs.includes(entry.over)) {
        // The dialog under this one is still open: the focus stays in the
        // modal surface, on the control that had it there.
        const under = entry.over.element;
        const back =
          entry.overFocus && entry.overFocus.isConnected && under.contains(entry.overFocus)
            ? entry.overFocus
            : under;
        back.focus({ preventScroll: true });
      } else if (entry.opener && entry.opener.isConnected) {
        entry.opener.focus({ preventScroll: true });
      }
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
