// The container of a pane whose fields a diagnostic may name (see
// lib/fieldFocus.ts). It publishes the focus as data attributes, and marks
// the element under it whose `data-path` names the field: the mark is
// `data-field-focused="true"`. The first time a selection finds its field it
// is scrolled into view and its first input gets the keyboard focus, which is
// how the diagnostic "opens" the form field. The pane may render late (it
// fetches its fields), so the scope watches its subtree until the field is
// there.

import { useEffect, useRef, type ReactNode } from "react";

import { markFocusedField, type FieldFocus } from "../lib/fieldFocus";

import "./fieldFocus.css";

export interface FieldFocusScopeProps {
  /** The field to open, or null. */
  focus: FieldFocus | null;
  className?: string;
  testId?: string;
  children: ReactNode;
}

const INPUTS = "input:not([disabled]), select:not([disabled]), textarea:not([disabled])";

export function FieldFocusScope({ focus, className, testId, children }: FieldFocusScopeProps) {
  const ref = useRef<HTMLElement>(null);
  /** The selection whose field has already been scrolled to and focused. */
  const openedRef = useRef<number | null>(null);

  useEffect(() => {
    const container = ref.current;
    if (!container) return;
    const apply = () => {
      const marked = markFocusedField(container, focus);
      if (!marked || !focus || openedRef.current === focus.nonce) return;
      openedRef.current = focus.nonce;
      if (typeof marked.scrollIntoView === "function") marked.scrollIntoView({ block: "nearest" });
      const input = marked.matches(INPUTS) ? marked : marked.querySelector<HTMLElement>(INPUTS);
      input?.focus({ preventScroll: true });
    };
    apply();
    if (!focus || typeof MutationObserver === "undefined") return;
    // Child changes only: the mark itself is an attribute and must not wake this.
    const observer = new MutationObserver(apply);
    observer.observe(container, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [focus]);

  return (
    <aside
      ref={ref}
      className={className}
      data-testid={testId}
      data-focus-node-id={focus?.nodeId ?? ""}
      data-focus-path={focus?.path ?? ""}
      data-focus-code={focus?.code ?? ""}
    >
      {children}
    </aside>
  );
}
