/* Graph, as the page wires it (chapter 104 §Graph; acceptance criteria 3
 * (the page's half), 5 and 6; spec 74 §Visualization interaction minimums).
 *
 * The canvas is another component's (components/GraphCanvas.tsx, with its
 * own tests). Here it is replaced by a stand-in that records what the page
 * gives it and what the page asks of it, so these tests hold the page's side
 * of the contract:
 *   - the canvas is mounted only while Graph is open, and is told which
 *     viewport to open on: the one the graph was left at, else none (its own
 *     opening camera) and the node whose neighborhood to show;
 *   - the page never asks for a fit on its own: Fit is the author's button;
 *   - Find a node, Show on graph and a jump to another graph ask the canvas
 *     to bring a node into view.
 * That the camera the canvas then sets leaves the labels readable is the
 * canvas's own test and the browser check.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import type { GraphCanvasProps, Viewport } from "../components/GraphCanvas";
import type { SessionState } from "../lib/editorTypes";
import type { AnalyzeNode, Diagnostic } from "../lib/types";
import {
  captured,
  fakeService,
  type Captured,
  type FakeServiceOptions,
} from "./editorHarness";
import {
  checkRow,
  menuControl,
  openView,
  openViewName,
  pasteYaml,
  selectParty,
  setMode,
} from "./viewHarness";

interface Mount {
  /** What the canvas was given when it mounted. */
  initialViewport: Viewport | null | undefined;
  openOnNodeId: string | null | undefined;
  nodeIds: string[];
  unmounted: boolean;
  /** The props of its latest render. */
  props: GraphCanvasProps;
}

const canvas = vi.hoisted(() => ({
  mounts: [] as unknown[],
  live: null as unknown,
  calls: [] as string[],
}));

vi.mock("../components/GraphCanvas", async () => {
  const React = await import("react");
  const GraphCanvas = React.forwardRef(function FakeCanvas(
    props: GraphCanvasProps,
    ref: React.ForwardedRef<unknown>,
  ) {
    const record = React.useRef<Mount | null>(null);
    if (!record.current) {
      record.current = {
        initialViewport: props.initialViewport,
        openOnNodeId: props.openOnNodeId,
        nodeIds: props.nodes.map((n) => n.id),
        unmounted: false,
        props,
      };
      canvas.mounts.push(record.current);
    }
    record.current.props = props;
    React.useImperativeHandle(ref, () => ({
      focusNode: (id: string | null) => canvas.calls.push(`focusNode:${id}`),
      revealAny: (ids: readonly string[]) => canvas.calls.push(`revealAny:${ids.join(",")}`),
      fitView: () => canvas.calls.push("fitView"),
      getViewport: () => ({ x: 0, y: 0, zoom: 1 }),
    }));
    React.useEffect(() => {
      const mine = record.current as Mount;
      canvas.live = mine;
      return () => {
        mine.unmounted = true;
        if (canvas.live === mine) canvas.live = null;
      };
    }, []);
    return React.createElement(
      "div",
      { "data-testid": "fake-canvas" },
      props.nodes.map((n) =>
        React.createElement("div", {
          key: n.id,
          className: "react-flow__node",
          "data-id": n.id,
          "data-focused": props.focusedNodeId === n.id ? "true" : "false",
          onClick: () => props.onSelectNode(n.id),
        }),
      ),
    );
  });
  return { GraphCanvas };
});

const mounts = () => canvas.mounts as Mount[];
const live = () => canvas.live as Mount | null;
const lastMount = () => mounts()[mounts().length - 1];
const focusCalls = () => canvas.calls.filter((c) => c.startsWith("focusNode:"));
const revealCalls = () => canvas.calls.filter((c) => c.startsWith("revealAny:"));
const fitCalls = () => canvas.calls.filter((c) => c === "fitView");

/** The author stops moving the viewport of the canvas that is mounted. */
function authorLeavesViewportAt(viewport: Viewport) {
  act(() => live()!.props.onViewportChange?.(viewport));
}

const ok = <T,>(body: T): Captured<T> => ({ status: 200, body });

const PRODUCT_NODE = "product:vendor_alpha/prod_prepaid_alpha";
const POP_NODE = "pop:pop_main";
const FIRST_VENDOR = "vendor:vendor_alpha";

const stage = (profile: string, name: string): AnalyzeNode => ({
  id: `pv:${profile}:intent:${name}`,
  kind: "pv_intent",
  label: name,
  attrs: {},
});

/** The valid world with two pipeline profiles of two stage nodes each. */
function worldWithTwoProfiles(diagnostics: Diagnostic[] = []): SessionState {
  const opened = captured.openValid().body;
  const profiles = ["profile_x", "profile_y"];
  return {
    ...opened,
    valid: diagnostics.length === 0,
    validation: { ...opened.validation, valid: diagnostics.length === 0, errors: diagnostics },
    analysis: {
      ...opened.analysis,
      pipeline_views: profiles.map((profile_id) => ({
        profile_id,
        label: profile_id,
        nodes: [stage(profile_id, "Spend"), stage(profile_id, "Return")],
        edges: [],
        summary: {},
      })),
      pipeline_aggregate: { nodes: [], edges: [], summary: {}, profiles },
    },
  };
}

/** The page attached to the draft the process has open. Every Confirm
 *  answers the next revision with one more vendor in the topology graph. */
async function attach(state: SessionState = worldWithTwoProfiles(), options: FakeServiceOptions = {}) {
  let current = state;
  const service = fakeService({
    ...options,
    current: state,
    extra: (call) => {
      const own = options.extra?.(call);
      if (own) return own;
      const path = call.path.split("?")[0];
      if (call.method === "POST" && /^\/session\/[^/]+\/apply$/.test(path)) {
        const graph = current.analysis.graph;
        const revision = current.revision + 1;
        current = {
          ...current,
          revision,
          dirty: true,
          undo_depth: current.undo_depth + 1,
          analysis: {
            ...current.analysis,
            graph: {
              ...graph,
              nodes: [
                ...graph.nodes,
                { id: `vendor:added_${revision}`, kind: "vendor", label: "added", attrs: {} },
              ],
            },
          },
        };
        return ok(current);
      }
      if (call.method === "GET" && /^\/session\/[^/]+$/.test(path)) return ok(current);
      if (call.method === "GET" && /^\/session\/[^/]+\/operations$/.test(path)) {
        return captured.catalog();
      }
      if (call.method === "POST" && /^\/session\/[^/]+\/preview$/.test(path)) {
        return captured.previewVendor();
      }
      if (call.method === "POST" && /^\/session\/[^/]+\/close$/.test(path)) {
        return ok({ ok: true, session_id: state.session_id, closed: true, saved: null });
      }
      if (call.method === "POST" && path === "/analyze") {
        // Every answer of the service is a report of its own.
        return ok(JSON.parse(JSON.stringify(state.analysis)));
      }
      return undefined;
    },
  });
  const user = userEvent.setup();
  render(<App />);
  await screen.findByTestId("session-status");
  await waitFor(() => expect(service.callsTo("GET", "/operations")).toHaveLength(1));
  return { service, user };
}

/** Preview an operation that needs no argument and confirm the preview. */
async function confirmABatch(user: ReturnType<typeof userEvent.setup>) {
  setMode("edit");
  openView("world");
  const filter = await screen.findByTestId("operations-filter");
  await user.clear(filter);
  await user.type(filter, "set_scenario");
  await user.click(
    screen.getAllByTestId("operation-item").find((b) => b.getAttribute("data-op") === "set_scenario")!,
  );
  await user.click(await screen.findByTestId("operation-form-submit"));
  await user.click(await screen.findByTestId("preview-confirm"));
  await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
}

beforeEach(() => {
  canvas.mounts.length = 0;
  canvas.calls.length = 0;
  canvas.live = null;
});

afterEach(() => {
  vi.restoreAllMocks();
});

// ===========================================================================
describe("criterion 3, the page's half: Graph opens on a camera of the canvas, never on a fit", () => {
  it("the canvas is mounted only while Graph is open", async () => {
    await attach();
    expect(mounts()).toHaveLength(0);
    openView("graph");
    expect(mounts()).toHaveLength(1);
    expect(live()).toBe(mounts()[0]);
    expect(mounts()[0].nodeIds).toEqual(
      captured.openValid().body.analysis.graph.nodes.map((n) => n.id),
    );
    for (const view of ["world", "kits", "checks", "assistant", "draft"] as const) {
      openView(view);
      expect(live()).toBeNull();
      expect(screen.queryByTestId("fake-canvas")).toBeNull();
    }
    expect(mounts()[0].unmounted).toBe(true);
  });

  it("the first opening gives the canvas no viewport and the first vendor to open on, and asks for no fit", async () => {
    await attach();
    openView("graph");
    const opened = mounts()[0];
    expect(opened.initialViewport).toBeNull();
    expect(opened.openOnNodeId).toBe(FIRST_VENDOR);
    expect(fitCalls()).toHaveLength(0);
    expect(focusCalls()).toHaveLength(0);
    // Graph fills the view: the canvas is its last part, under the toolbar
    // and the selection strip, and nothing of another view is beside it.
    const view = screen.getByTestId("view-graph");
    expect(Array.from(view.children).map((el) => el.getAttribute("data-testid"))).toEqual([
      "graph-toolbar",
      "selection-strip",
      "graph-pane",
    ]);
  });

  it("with a party selected the canvas opens on that party", async () => {
    await attach();
    selectParty(POP_NODE);
    openView("graph");
    expect(mounts()[0].openOnNodeId).toBe(POP_NODE);
    expect(mounts()[0].initialViewport).toBeNull();
    expect(mounts()[0].props.focusedNodeId).toBe(POP_NODE);
    expect(fitCalls()).toHaveLength(0);
  });

  it("Fit is the author's action: the button asks the canvas once, and nothing else does", async () => {
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-fit-view"));
    expect(fitCalls()).toHaveLength(1);
    // Switching the graph, leaving and coming back, a confirmed edit: no fit.
    await user.click(screen.getByTestId("btn-view-pipeline"));
    await user.click(screen.getByTestId("btn-view-topology"));
    openView("world");
    openView("graph");
    await confirmABatch(user);
    openView("graph");
    expect(fitCalls()).toHaveLength(1);
  });

  it("the viewport the author left the graph at is the one it opens on again", async () => {
    await attach();
    openView("graph");
    authorLeavesViewportAt({ x: -120, y: 40, zoom: 1.4 });
    openView("world");
    openView("graph");
    expect(mounts()).toHaveLength(2);
    expect(mounts()[1].initialViewport).toEqual({ x: -120, y: 40, zoom: 1.4 });
    // The selection made meanwhile does not move it: it is what the canvas opens on.
    selectParty(POP_NODE);
    openView("graph");
    expect(mounts()[2].initialViewport).toEqual({ x: -120, y: 40, zoom: 1.4 });
    expect(focusCalls()).toHaveLength(0);
  });

  it("each graph has a viewport of its own: Topology, Pipeline and each pipeline scope", async () => {
    const { user } = await attach();
    openView("graph");
    authorLeavesViewportAt({ x: 10, y: 20, zoom: 1 });

    // Pipeline is another graph: another canvas, with no viewport yet.
    await user.click(screen.getByTestId("btn-view-pipeline"));
    expect(mounts()).toHaveLength(2);
    expect(mounts()[0].unmounted).toBe(true);
    expect(mounts()[1].initialViewport).toBeNull();
    expect(mounts()[1].nodeIds).toEqual(["pv_super:profile_x", "pv_super:profile_y"]);
    authorLeavesViewportAt({ x: 300, y: 0, zoom: 0.8 });

    // So is the scope of one profile.
    await user.click(screen.getByTestId("pipeline-scope-profile_x"));
    expect(mounts()).toHaveLength(3);
    expect(mounts()[2].initialViewport).toBeNull();
    expect(mounts()[2].nodeIds).toEqual(["pv:profile_x:intent:Spend", "pv:profile_x:intent:Return"]);

    // Back: each opens where it was left.
    await user.click(screen.getByTestId("pipeline-scope-aggregate"));
    expect(lastMount().initialViewport).toEqual({ x: 300, y: 0, zoom: 0.8 });
    await user.click(screen.getByTestId("btn-view-topology"));
    expect(lastMount().initialViewport).toEqual({ x: 10, y: 20, zoom: 1 });
    expect(fitCalls()).toHaveLength(0);
  });

  it("a layout the author asks for opens the graph again: Auto layout, Reset manual layout, Spacing, Expand all, Collapse all", async () => {
    const { user } = await attach();
    openView("graph");
    const reopened = async (act_: () => Promise<void>) => {
      authorLeavesViewportAt({ x: 5, y: 5, zoom: 2 });
      const before = mounts().length;
      await act_();
      expect(mounts()).toHaveLength(before + 1);
      expect(mounts()[before - 1].unmounted).toBe(true);
      expect(lastMount().initialViewport).toBeNull();
    };
    await reopened(() => user.click(screen.getByTestId("btn-auto-layout")));
    await reopened(() => user.click(screen.getByTestId("btn-reset-layout")));
    await reopened(() => user.selectOptions(screen.getByTestId("spacing-select"), "spacious"));
    await user.click(screen.getByTestId("btn-view-pipeline"));
    await reopened(() => user.click(screen.getByTestId("btn-expand-all")));
    expect(lastMount().nodeIds).toHaveLength(4);
    await reopened(() => user.click(screen.getByTestId("btn-collapse-all")));
    expect(lastMount().nodeIds).toHaveLength(2);
    expect(fitCalls()).toHaveLength(0);
  });

  it("an edit of the draft keeps the canvas and its viewport; a node it adds outside the pane is brought into view", async () => {
    // jsdom measures nothing: the pane is given a frame, and the added node
    // a rectangle to the right of it.
    const rect = (x: number, y: number, width: number, height: number) =>
      ({ x, y, width, height, left: x, top: y, right: x + width, bottom: y + height, toJSON: () => ({}) }) as DOMRect;
    const where = { outside: true };
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this.getAttribute("data-testid") === "graph-pane") return rect(0, 0, 800, 600);
      if (this.classList.contains("react-flow__node")) {
        return where.outside && (this.getAttribute("data-id") ?? "").startsWith("vendor:added_")
          ? rect(900, 100, 220, 56)
          : rect(100, 100, 220, 56);
      }
      return rect(0, 0, 0, 0);
    });
    const { user } = await attach();
    setMode("edit");
    openView("graph");
    const opened = lastMount();
    /** An edit made from Graph: Delete of the selected Pop is previewed and
     *  confirmed (the fake answers every Confirm with one more vendor). */
    const editFromGraph = async () => {
      fireEvent.click(document.querySelector(`.react-flow__node[data-id="${POP_NODE}"]`)!);
      await user.click(
        within(screen.getByTestId("graph-selection-actions"))
          .getAllByTestId("graph-action")
          .find((b) => b.getAttribute("data-action") === "delete")!,
      );
      await user.click(await screen.findByTestId("preview-confirm"));
      await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    };
    await editFromGraph();
    await waitFor(() => expect(live()?.props.nodes.some((n) => n.id === "vendor:added_1")).toBe(true));
    // The same canvas: its viewport was not replaced.
    expect(live()).toBe(opened);
    await waitFor(() => expect(focusCalls()).toEqual(["focusNode:vendor:added_1"]));
    expect(fitCalls()).toHaveLength(0);

    // A node that is drawn inside the pane leaves the viewport alone.
    where.outside = false;
    await editFromGraph();
    await waitFor(() => expect(live()?.props.nodes.some((n) => n.id === "vendor:added_2")).toBe(true));
    await new Promise((done) => setTimeout(done, 300));
    expect(live()).toBe(opened);
    expect(focusCalls()).toEqual(["focusNode:vendor:added_1"]);
  });

  it("another draft, and another analysis of the viewer, open on no viewport", async () => {
    const { user } = await attach();
    openView("graph");
    authorLeavesViewportAt({ x: 77, y: 0, zoom: 1 });
    // The draft is closed; its text is analyzed by the viewer.
    await user.click(menuControl("btn-close-session"));
    await screen.findByTestId("session-none");
    openView("draft");
    await user.click(screen.getByTestId("btn-analyze"));
    await waitFor(() => expect(screen.getByTestId("draft-run-summary")).toBeInTheDocument());
    openView("graph");
    expect(lastMount().initialViewport).toBeNull();
    authorLeavesViewportAt({ x: 88, y: 0, zoom: 1 });
    // Every later analysis of the viewer is a new world too.
    openView("draft");
    await user.click(screen.getByTestId("btn-analyze"));
    await waitFor(() => expect(mounts().length).toBeGreaterThan(0));
    openView("world");
    openView("graph");
    expect(lastMount().initialViewport).toBeNull();
    // And so is a draft that is opened.
    authorLeavesViewportAt({ x: 99, y: 0, zoom: 1 });
    await user.click(menuControl("btn-new-world"));
    await screen.findByTestId("session-status");
    openView("graph");
    expect(lastMount().initialViewport).toBeNull();
    expect(fitCalls()).toHaveLength(0);
  });
});

// ===========================================================================
describe("criterion 5: Find a node moves the viewport to the match", () => {
  it("typing lists the matches and fades the other nodes; Enter goes to the first match and selects it", async () => {
    const { user } = await attach();
    openView("graph");
    expect(screen.queryByTestId("find-matches")).toBeNull();
    await user.type(screen.getByTestId("search-input"), "prepaid");
    const matches = within(screen.getByTestId("find-matches")).getAllByTestId("find-match");
    expect(matches.map((m) => m.getAttribute("data-node-id"))).toEqual([PRODUCT_NODE]);
    expect(matches[0]).toHaveTextContent("Alpha Prepaid Card");
    // Typing fades the other nodes and, once the text has settled, asks the
    // canvas to bring the match into view. It selects nothing.
    expect(live()!.props.fadedNodeIds.has(POP_NODE)).toBe(true);
    expect(live()!.props.fadedNodeIds.has(PRODUCT_NODE)).toBe(false);
    await waitFor(() => expect(revealCalls()).toEqual([`revealAny:${PRODUCT_NODE}`]));
    expect(focusCalls()).toHaveLength(0);
    expect(screen.queryByTestId("selection-id")).toBeNull();

    await user.keyboard("{Enter}");
    expect(focusCalls()).toEqual([`focusNode:${PRODUCT_NODE}`]);
    expect(screen.getByTestId("selection-id")).toHaveTextContent(PRODUCT_NODE);
    expect(live()!.props.focusedNodeId).toBe(PRODUCT_NODE);
    expect(fitCalls()).toHaveLength(0);
  });

  it("picking a match goes to that node, by id or by label", async () => {
    const { user } = await attach();
    openView("graph");
    // Part of an id: both vendors match.
    await user.type(screen.getByTestId("search-input"), "vendor:");
    const matches = screen.getAllByTestId("find-match");
    expect(matches.map((m) => m.getAttribute("data-node-id"))).toEqual([
      FIRST_VENDOR,
      "vendor:vendor_merchants_row",
    ]);
    await user.click(matches[1]);
    expect(focusCalls()).toEqual(["focusNode:vendor:vendor_merchants_row"]);
    expect(screen.getByTestId("selection-id")).toHaveTextContent("vendor:vendor_merchants_row");
    // The same match again is asked for again.
    await user.click(screen.getAllByTestId("find-match")[1]);
    expect(focusCalls()).toHaveLength(2);
  });

  it("no match says so, and Enter asks the canvas for nothing", async () => {
    const { user } = await attach();
    openView("graph");
    await user.type(screen.getByTestId("search-input"), "nothing-of-the-kind{Enter}");
    expect(screen.getByTestId("find-none")).toHaveTextContent("no node matches");
    expect(screen.getByTestId("find-matches")).toHaveAttribute("data-count", "0");
    expect(focusCalls()).toHaveLength(0);
  });

  it("Find looks in the graph that is shown", async () => {
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    await user.click(screen.getByTestId("pipeline-scope-profile_y"));
    await user.type(screen.getByTestId("search-input"), "Return{Enter}");
    expect(focusCalls()).toEqual(["focusNode:pv:profile_y:intent:Return"]);
  });

  it("typed text asks once it has settled, for the listed matches, and not for text that matches nothing", async () => {
    const { user } = await attach();
    openView("graph");
    await user.type(screen.getByTestId("search-input"), "vendor:");
    await waitFor(() =>
      expect(revealCalls()).toEqual([`revealAny:${FIRST_VENDOR},vendor:vendor_merchants_row`]),
    );
    await user.clear(screen.getByTestId("search-input"));
    await user.type(screen.getByTestId("search-input"), "nothing-of-the-kind");
    await new Promise((r) => setTimeout(r, 450));
    expect(revealCalls()).toHaveLength(1);
  });

  it("text found on return to Graph moves nothing until the author types again", async () => {
    const { user } = await attach();
    openView("graph");
    await user.type(screen.getByTestId("search-input"), "Pop");
    await waitFor(() => expect(revealCalls()).toHaveLength(1));
    openView("checks");
    openView("graph");
    await new Promise((r) => setTimeout(r, 450));
    expect(revealCalls()).toHaveLength(1);
  });

  it("the find text stays while the author looks at another view", async () => {
    const { user } = await attach();
    openView("graph");
    await user.type(screen.getByTestId("search-input"), "Pop");
    openView("checks");
    openView("graph");
    expect(screen.getByTestId("search-input")).toHaveValue("Pop");
    expect(lastMount().props.fadedNodeIds.has(FIRST_VENDOR)).toBe(true);
  });
});

// ===========================================================================
describe("criterion 6, the page's half: Show on graph opens Graph on the party", () => {
  it("from World: the graph opens on the selection, not on the viewport it was left at, and the canvas is asked to bring it into view", async () => {
    const { user } = await attach();
    openView("graph");
    authorLeavesViewportAt({ x: -900, y: -900, zoom: 0.3 });
    selectParty(PRODUCT_NODE);
    await user.click(screen.getByTestId("show-on-graph"));
    expect(openViewName()).toBe("graph");
    const shown = lastMount();
    expect(shown.initialViewport).toBeNull();
    expect(shown.openOnNodeId).toBe(PRODUCT_NODE);
    expect(shown.props.focusedNodeId).toBe(PRODUCT_NODE);
    expect(focusCalls()).toEqual([`focusNode:${PRODUCT_NODE}`]);
    expect(fitCalls()).toHaveLength(0);
    // The request is carried out once: leaving and coming back restores the
    // viewport and asks for nothing.
    authorLeavesViewportAt({ x: 1, y: 2, zoom: 1 });
    openView("kits");
    openView("graph");
    expect(lastMount().initialViewport).toEqual({ x: 1, y: 2, zoom: 1 });
    expect(focusCalls()).toHaveLength(1);
  });

  it("a party of the topology is shown there also when Graph was left on the Pipeline graph", async () => {
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    selectParty(POP_NODE);
    await user.click(screen.getByTestId("show-on-graph"));
    expect(screen.getByTestId("wb-app")).toHaveAttribute("data-view-mode", "topology");
    expect(lastMount().nodeIds).toContain(POP_NODE);
    expect(focusCalls()).toEqual([`focusNode:${POP_NODE}`]);
  });

  it("from Checks: a stage node is shown on the Pipeline graph with its profile expanded", async () => {
    const STAGE = "pv:profile_y:intent:Return";
    const { user } = await attach(
      worldWithTwoProfiles([
        {
          code: "E_FEE_TRIGGER_UNKNOWN",
          message: "a trigger no profile declares",
          path: "pipeline.pipeline_profiles[profile_y]",
          severity: "error",
          node_id: STAGE,
          graph_view: "pipeline",
          section: "pipeline",
        },
      ]),
    );
    await user.click(within(checkRow("E_FEE_TRIGGER_UNKNOWN")).getByTestId("show-on-graph"));
    expect(openViewName()).toBe("graph");
    expect(screen.getByTestId("wb-app")).toHaveAttribute("data-view-mode", "pipeline");
    expect(lastMount().nodeIds).toContain(STAGE);
    // The other profile stays collapsed.
    expect(lastMount().nodeIds).toContain("pv_super:profile_x");
    expect(screen.getByTestId("selection-id")).toHaveTextContent(STAGE);
    expect(focusCalls()).toEqual([`focusNode:${STAGE}`]);
    // Open fields shows that stage node in World.
    await user.click(screen.getByTestId("open-fields"));
    expect(openViewName()).toBe("world");
    expect(screen.getByTestId("entity-panel")).toHaveAttribute("data-node-id", STAGE);
  });

  it("a selection that is not on the shown graph is named, and Show it goes to its graph", async () => {
    const { user } = await attach();
    selectParty(POP_NODE);
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    // Switching the graph by hand clears the selection of the other graph.
    expect(screen.getByTestId("selection-strip")).toHaveAttribute("data-selected", "none");
    // A party chosen in World while the Pipeline graph is the shown one.
    selectParty(POP_NODE);
    openView("graph");
    expect(screen.getByTestId("selection-elsewhere")).toHaveTextContent("not on this graph");
    await user.click(screen.getByTestId("selection-reveal"));
    expect(screen.getByTestId("wb-app")).toHaveAttribute("data-view-mode", "topology");
    expect(screen.queryByTestId("selection-elsewhere")).toBeNull();
    expect(focusCalls()).toEqual([`focusNode:${POP_NODE}`]);
  });
});

// ===========================================================================
describe("the graph toolbar is on Graph", () => {
  it("Topology, Pipeline, Fit, the layout actions, spacing, the edge filters, focus and Find are there, and nowhere else", async () => {
    await attach();
    const TOOLBAR = [
      "btn-view-topology",
      "btn-view-pipeline",
      "btn-fit-view",
      "btn-auto-layout",
      "btn-reset-layout",
      "btn-toggle-lock",
      "spacing-select",
      "edge-filters",
      "toggle-neighborhood",
      "neighborhood-depth",
      "search-input",
    ];
    for (const view of ["world", "kits", "checks", "assistant", "draft"] as const) {
      openView(view);
      for (const id of TOOLBAR) expect(screen.queryByTestId(id)).toBeNull();
    }
    const toolbar = within(within(openView("graph")).getByTestId("graph-toolbar"));
    for (const id of TOOLBAR) expect(toolbar.getByTestId(id)).toBeInTheDocument();
    // Validate, Normalize and Analyze are not on it.
    for (const id of ["btn-validate", "btn-normalize", "btn-analyze"]) {
      expect(screen.queryByTestId(id)).toBeNull();
    }
  });

  it("what the toolbar was set to stays while the author looks at another view", async () => {
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    await user.click(screen.getByTestId("btn-expand-all"));
    await user.click(screen.getByTestId("edge-filter-input-trigger"));
    await user.click(screen.getByTestId("btn-toggle-lock"));
    await user.selectOptions(screen.getByTestId("spacing-select"), "roomy");
    openView("world");
    openView("graph");
    expect(screen.getByTestId("btn-view-pipeline")).toHaveAttribute("data-active", "true");
    expect(screen.getByTestId("expand-state")).toHaveTextContent("2/2");
    expect(screen.getByTestId("edge-filter-input-trigger")).toBeChecked();
    expect(screen.getByTestId("btn-toggle-lock")).toHaveAttribute("data-locked", "true");
    expect(screen.getByTestId("spacing-select")).toHaveValue("roomy");
    expect(lastMount().nodeIds).toHaveLength(4);
    expect(lastMount().props.dragLocked).toBe(true);
  });

  it("Highlight lights the nodes of one config section on the topology", async () => {
    const { user } = await attach();
    openView("graph");
    await user.selectOptions(screen.getByTestId("highlight-section-select"), "world");
    // The valid world has no pipeline profile, region or calendar node: all stay lit.
    expect(live()!.props.fadedNodeIds.size).toBe(0);
    await user.selectOptions(screen.getByTestId("highlight-section-select"), "regions");
    expect(live()!.props.fadedNodeIds.has(POP_NODE)).toBe(true);
    await user.selectOptions(screen.getByTestId("highlight-section-select"), "");
    expect(live()!.props.fadedNodeIds.size).toBe(0);
  });

  it("the graph actions of spec 97 are on Graph in Edit, beside the selection", async () => {
    await attach();
    openView("graph");
    expect(screen.queryByTestId("graph-actions")).toBeNull();
    setMode("edit");
    const actions = within(screen.getByTestId("graph-actions"))
      .getAllByTestId("graph-action")
      .map((b) => b.getAttribute("data-op"));
    expect(actions).toEqual([
      "create_vendor",
      "create_product",
      "create_pop",
      "create_product_link",
      "create_channel_link",
      "set_role_binding",
    ]);
    fireEvent.click(document.querySelector(`.react-flow__node[data-id="${POP_NODE}"]`)!);
    expect(screen.getByTestId("graph-selection-actions")).toHaveAttribute("data-node-id", POP_NODE);
    for (const view of ["world", "kits", "checks", "assistant", "draft"] as const) {
      openView(view);
      expect(screen.queryByTestId("graph-actions")).toBeNull();
    }
  });
});

// ===========================================================================
describe("the viewer's world on Graph", () => {
  it("Analyze with no session: Graph draws the world of the run, on no viewport", async () => {
    const valid = captured.openValid().body;
    fakeService({
      extra: (call) =>
        call.method === "POST" && call.path === "/analyze" ? ok(valid.analysis) : undefined,
    });
    const user = userEvent.setup();
    render(<App />);
    pasteYaml("config_version: v0\n");
    await user.click(screen.getByTestId("btn-analyze"));
    await user.click(await screen.findByTestId("draft-open-graph"));
    expect(openViewName()).toBe("graph");
    expect(lastMount().nodeIds).toEqual(valid.analysis.graph.nodes.map((n) => n.id));
    expect(lastMount().initialViewport).toBeNull();
    expect(lastMount().openOnNodeId).toBe(FIRST_VENDOR);
    expect(fitCalls()).toHaveLength(0);
  });
});
