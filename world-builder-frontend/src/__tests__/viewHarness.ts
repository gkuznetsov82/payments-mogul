/* Helpers for tests that drive the page through its views (chapter 104).
 *
 * The page is the chrome and six views, one open at a time and the only one
 * in the document. A test that reads something of a view opens that view
 * first, the way the author does: by its tab. The controls the chrome keeps
 * in its menu (New world, Open a template, Open YAML, Reopen draft, Close,
 * Redo, Inspect / Edit) are in the document only while the menu is open.
 */

import { act, fireEvent, screen, within } from "@testing-library/react";

export type ViewName = "world" | "graph" | "kits" | "checks" | "assistant" | "draft";

export const VIEW_NAMES: ViewName[] = ["world", "graph", "kits", "checks", "assistant", "draft"];

/** The view that is open, by the tab that is selected. */
export function openViewName(): ViewName {
  const selected = within(screen.getByTestId("view-tabs"))
    .getAllByRole("tab")
    .find((tab) => tab.getAttribute("aria-selected") === "true");
  if (!selected) throw new Error("no view is open");
  return (selected.getAttribute("data-testid") ?? "").replace("view-tab-", "") as ViewName;
}

/** Open a view through its tab and return its root. */
export function openView(view: ViewName): HTMLElement {
  const tab = screen.getByTestId(`view-tab-${view}`);
  if (tab.getAttribute("aria-selected") !== "true") fireEvent.click(tab);
  return screen.getByTestId(`view-${view}`);
}

/** Open the menu of the chrome (when it is closed) and return its items. */
export function openMenu(): HTMLElement {
  if (!screen.queryByTestId("chrome-menu-items")) {
    fireEvent.click(screen.getByTestId("chrome-menu-button"));
  }
  return screen.getByTestId("chrome-menu-items");
}

export function closeMenu(): void {
  if (screen.queryByTestId("chrome-menu-items")) {
    fireEvent.click(screen.getByTestId("chrome-menu-button"));
  }
}

/** A control of the chrome's menu, with the menu opened for it. */
export function menuControl(testId: string): HTMLElement {
  return within(openMenu()).getByTestId(testId);
}

/** The mode the page is in, as the chrome shows it. */
export function pageMode(): "inspect" | "edit" {
  return screen.getByTestId("mode-indicator").getAttribute("data-mode") as "inspect" | "edit";
}

/** Switch Inspect / Edit through the menu. */
export function setMode(mode: "inspect" | "edit"): void {
  if (pageMode() === mode) return;
  fireEvent.click(menuControl(`mode-${mode}`));
}

/** The entry of a party (or of a section's entity) in the list of World. */
export function worldItem(nodeId: string): HTMLElement {
  openView("world");
  const item = screen
    .getAllByTestId("world-item")
    .find((el) => el.getAttribute("data-node-id") === nodeId);
  if (!item) throw new Error(`World lists no party ${nodeId}`);
  return item;
}

/** Choose a party in the list of World: its fields open beside the list. */
export function selectParty(nodeId: string): void {
  fireEvent.click(worldItem(nodeId));
}

/** A node drawn on the canvas of Graph (Graph is opened for it). */
export function graphNode(nodeId: string): HTMLElement {
  openView("graph");
  const node = Array.from(document.querySelectorAll<HTMLElement>(".react-flow__node")).find(
    (el) => el.getAttribute("data-id") === nodeId,
  );
  if (!node) throw new Error(`Graph draws no node ${nodeId}`);
  return node;
}

/** The ids of the nodes Graph draws (Graph is opened for it). */
export function graphNodeIds(): string[] {
  openView("graph");
  return Array.from(document.querySelectorAll(".react-flow__node")).map(
    (n) => n.getAttribute("data-id") ?? "",
  );
}

/** Press a node on Graph, as the author does. `fireEvent.click` and not the
 *  full pointer chain of userEvent, which trips the drag handler of the
 *  canvas in jsdom; a click still reaches its node handler. */
export function pressGraphNode(nodeId: string): void {
  fireEvent.click(graphNode(nodeId));
}

/** Select a node on Graph and open its fields in World (Open fields). */
export function openFieldsFromGraph(nodeId: string): void {
  pressGraphNode(nodeId);
  fireEvent.click(screen.getByTestId("open-fields"));
}

/** The rows of Checks (Checks is opened for it). */
export function checkRows(): HTMLElement[] {
  openView("checks");
  return screen.queryAllByTestId("diagnostic-row");
}

export function checkRow(code: string): HTMLElement {
  const row = checkRows().find((r) => r.getAttribute("data-code") === code);
  if (!row) throw new Error(`Checks lists no ${code}`);
  return row;
}

/** The codes Checks lists, in order. */
export function diagnosticCodes(): string[] {
  return checkRows().map((r) => r.getAttribute("data-code") ?? "");
}

/** The YAML text Draft shows (Draft is opened for it). */
export function draftYaml(): string {
  openView("draft");
  return (screen.getByTestId("yaml-input") as HTMLTextAreaElement).value;
}

/** Type YAML into Draft, as a paste does. */
export function pasteYaml(text: string): void {
  openView("draft");
  fireEvent.change(screen.getByTestId("yaml-input"), { target: { value: text } });
}

/**
 * Give the test document a width. jsdom lays nothing out, so an element has
 * no width of its own; the views then read the width of the window
 * (views/useViewLayout.ts). This sets that width and tells the page.
 */
export function setPageWidth(px: number): void {
  act(() => {
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: px });
    window.dispatchEvent(new Event("resize"));
  });
}
