// Whether a view lays its two parts side by side or stacks them (chapter
// 104: World and Kits stack when the view is narrower than 1100 CSS pixels).
//
// The width that decides is the width of the view itself, measured where the
// view is laid out (a ResizeObserver on its root). The style sheet follows
// the `data-layout` attribute the view writes from this, so the rule is
// stated once. Where an element has no layout box (a test document), the
// width of the window stands in for it.

import { useCallback, useEffect, useRef, useState } from "react";

import { STACK_BELOW_PX, type ViewLayout } from "./viewTypes";

export function layoutForWidth(width: number): ViewLayout {
  return width < STACK_BELOW_PX ? "stacked" : "side";
}

function windowWidth(): number {
  return typeof window === "undefined" ? STACK_BELOW_PX : window.innerWidth;
}

/** The layout of a view, and the ref callback of its root element. */
export function useViewLayout(): { layout: ViewLayout; ref: (el: HTMLElement | null) => void } {
  const [layout, setLayout] = useState<ViewLayout>(() => layoutForWidth(windowWidth()));
  const observerRef = useRef<ResizeObserver | null>(null);
  const elementRef = useRef<HTMLElement | null>(null);

  const measure = useCallback(() => {
    const el = elementRef.current;
    const own = el ? el.getBoundingClientRect().width : 0;
    setLayout(layoutForWidth(own > 0 ? own : windowWidth()));
  }, []);

  const ref = useCallback(
    (el: HTMLElement | null) => {
      observerRef.current?.disconnect();
      observerRef.current = null;
      elementRef.current = el;
      if (!el) return;
      measure();
      if (typeof ResizeObserver === "undefined") return;
      const observer = new ResizeObserver((entries) => {
        const width = entries[entries.length - 1]?.contentRect?.width ?? 0;
        setLayout(layoutForWidth(width > 0 ? width : windowWidth()));
      });
      observer.observe(el);
      observerRef.current = observer;
    },
    [measure],
  );

  useEffect(() => {
    window.addEventListener("resize", measure);
    return () => {
      window.removeEventListener("resize", measure);
      observerRef.current?.disconnect();
    };
  }, [measure]);

  return { layout, ref };
}
