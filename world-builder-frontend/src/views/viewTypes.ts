// The six views of the page (chapter 104 §Views; ADR-0012 decision 39).
// One view is open at a time and uses the width under the chrome.

export type ViewName = "world" | "graph" | "kits" | "checks" | "assistant" | "draft";

export const VIEWS: { name: ViewName; label: string; holds: string }[] = [
  { name: "world", label: "World", holds: "Parties, config sections and the fields of the selection" },
  { name: "graph", label: "Graph", holds: "The topology graph or the pipeline graph" },
  { name: "kits", label: "Kits", holds: "The kit catalogue and the form of the chosen kit" },
  { name: "checks", label: "Checks", holds: "Every diagnostic of the draft" },
  { name: "assistant", label: "Assistant", holds: "The design assistant" },
  { name: "draft", label: "Draft", holds: "The draft YAML, validate, normalize and analyze" },
];

/** The view that opens with a draft, and the one the page returns to when
 *  the draft is closed. */
export const HOME_VIEW: ViewName = "world";

/** Below this width of the view, World and Kits stack (chapter 104). */
export const STACK_BELOW_PX = 1100;

export type ViewLayout = "side" | "stacked";
