// The view switcher (chapter 104 §Views): one tab per view, one open at a
// time. The tabs are a tab list for assistive technology; the open view is
// the tab panel (`view-<name>`), and only that one is in the document.

import type { KeyboardEvent } from "react";

import { VIEWS, type ViewName } from "./viewTypes";

export interface ViewTabsProps {
  open: ViewName;
  onOpen: (view: ViewName) => void;
  /** A count shown on a tab (the diagnostics on Checks), when there is one. */
  counts?: Partial<Record<ViewName, { count: number; tone?: "error" | "warning" | "plain"; title?: string }>>;
}

export function viewTabId(view: ViewName): string {
  return `wb-view-tab-${view}`;
}

export function viewPanelId(view: ViewName): string {
  return `wb-view-panel-${view}`;
}

export function ViewTabs({ open, onOpen, counts = {} }: ViewTabsProps) {
  // Left and Right move between the tabs, Home and End go to the ends, as
  // the tabs pattern asks; the tab that takes the focus opens.
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const index = VIEWS.findIndex((v) => v.name === open);
    let next = index;
    if (e.key === "ArrowRight") next = (index + 1) % VIEWS.length;
    else if (e.key === "ArrowLeft") next = (index - 1 + VIEWS.length) % VIEWS.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = VIEWS.length - 1;
    else return;
    e.preventDefault();
    const view = VIEWS[next].name;
    onOpen(view);
    document.getElementById(viewTabId(view))?.focus();
  };

  return (
    <div
      className="wb-view-tabs"
      role="tablist"
      aria-label="Views"
      data-testid="view-tabs"
      data-open={open}
      onKeyDown={onKeyDown}
    >
      {VIEWS.map((view) => {
        const selected = view.name === open;
        const badge = counts[view.name];
        return (
          <button
            key={view.name}
            type="button"
            role="tab"
            id={viewTabId(view.name)}
            aria-selected={selected}
            aria-controls={viewPanelId(view.name)}
            tabIndex={selected ? 0 : -1}
            className={`wb-view-tab${selected ? " wb-view-tab-open" : ""}`}
            data-testid={`view-tab-${view.name}`}
            title={view.holds}
            onClick={() => onOpen(view.name)}
          >
            {view.label}
            {badge && badge.count > 0 && (
              <span
                className={`wb-view-tab-count wb-view-tab-count-${badge.tone ?? "plain"}`}
                data-testid={`view-tab-count-${view.name}`}
                title={badge.title}
              >
                {badge.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
