/* Graph: what is selected, and where the viewport goes when the layout under
 * it changes (chapter 104 §Graph: "Selecting a node or an edge shows its id,
 * kind, and label on Graph. Open fields opens that selection in World."; the
 * canvas contract of spec 74: focus neighborhood mode, expand on demand,
 * clickable cross-pipeline edges, drag).
 *
 * The canvas is replaced by a stand-in, as in App.views.graph.test.tsx: it
 * records what the page gives it (the drawn nodes and edges, the highlight,
 * the faded nodes) and what the page asks of it (focusNode). The layout is
 * the real one, so the edges carry the ids the canvas would know them by.
 *
 *   - an edge is selected as the edge that was pressed, whatever part of the
 *     graph the canvas drew and whatever the draft or the edge filters did
 *     since;
 *   - Focus mode has a layout of its own: the viewport goes to the focus
 *     node when it starts and to the selection when it ends, and a node
 *     dragged in one layout is not moved in the other;
 *   - a pressed supernode stays the selection while its stage nodes are
 *     drawn, and those are brought into view;
 *   - the find text does not fade what the author asked to see.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import type { GraphCanvasProps, Viewport } from "../components/GraphCanvas";
import type { SessionState } from "../lib/editorTypes";
import type { AnalyzeEdge, AnalyzeNode } from "../lib/types";
import { captured, fakeService, type Captured } from "./editorHarness";
import { openView, openViewName, selectParty, setMode } from "./viewHarness";

interface Mount {
  initialViewport: Viewport | null | undefined;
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
      record.current = { initialViewport: props.initialViewport, unmounted: false, props };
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
          onClick: () => props.onSelectNode(n.id),
        }),
      ),
    );
  });
  return { GraphCanvas };
});

const mounts = () => canvas.mounts as Mount[];
const live = () => canvas.live as Mount;
const lastMount = () => mounts()[mounts().length - 1];
const focusCalls = () => canvas.calls.filter((c) => c.startsWith("focusNode:"));

const ok = <T,>(body: T): Captured<T> => ({ status: 200, body });

/** `source->target:kind`, as the selection strip names an edge. */
const named = (e: { source: string; target: string; kind: string }) =>
  `${e.source}->${e.target}:${e.kind}`;

/** The edges the canvas draws, by the name of the edge each stands for. */
function drawnEdges(): { id: string; name: string }[] {
  return live().props.edges.map((e) => ({
    id: e.id,
    name: named((e.data as { original: AnalyzeEdge }).original),
  }));
}

/** Press a drawn edge, as a click on the canvas does. */
function pressEdge(name: string) {
  const drawn = drawnEdges().find((e) => e.name === name);
  if (!drawn) throw new Error(`the canvas draws no edge ${name}; it draws ${drawnEdges().map((e) => e.name).join(", ")}`);
  act(() => live().props.onSelectEdge(drawn.id));
}

/** Press a drawn node. */
function pressNode(id: string) {
  const node = document.querySelector(`.react-flow__node[data-id="${id}"]`);
  if (!node) throw new Error(`the canvas draws no node ${id}`);
  fireEvent.click(node);
}

/** Press the empty canvas: the canvas clears both selections. */
function pressPane() {
  act(() => {
    live().props.onSelectNode(null);
    live().props.onSelectEdge(null);
  });
}

/** The name of the edge the canvas is told to highlight, or null. */
function highlightedEdge(): string | null {
  const id = live().props.focusedEdgeId;
  if (!id) return null;
  return drawnEdges().find((e) => e.id === id)?.name ?? `not drawn: ${id}`;
}

const strip = () => screen.getByTestId("selection-strip");
const stripId = () => screen.getByTestId("selection-id").textContent;

function focusMode(on: boolean, depth?: number) {
  if (depth !== undefined) {
    fireEvent.change(screen.getByTestId("neighborhood-depth"), { target: { value: String(depth) } });
  }
  const box = screen.getByTestId("toggle-neighborhood") as HTMLInputElement;
  if (box.checked !== on) fireEvent.click(box);
}

// ---------------------------------------------------------------------------
// The world of these tests: the valid world of the captured payloads (two
// vendors with a product each, one Pop; four edges) and two pipeline profiles.
// ---------------------------------------------------------------------------
const ALPHA = "vendor:vendor_alpha";
const ALPHA_CARD = "product:vendor_alpha/prod_prepaid_alpha";
const MERCHANTS = "vendor:vendor_merchants_row";
const ACCEPTANCE = "product:vendor_merchants_row/prod_card_acceptance";
const POP = "pop:pop_main";

const ALPHA_OWNS = `${ALPHA}->${ALPHA_CARD}:owns`;
const MERCHANTS_OWNS = `${MERCHANTS}->${ACCEPTANCE}:owns`;
const POP_SPENDS = `${POP}->${ACCEPTANCE}:spends_at`;

const pv = (profile: string, rest: string) => `pv:${profile}:${rest}`;
const X = {
  intent: pv("profile_x", "intent:Spend"),
  destination: pv("profile_x", "destination:Spend:next"),
  outgoing: pv("profile_x", "outgoing:Forward"),
  posting: pv("profile_x", "posting:0"),
  ledger: pv("profile_x", "ledger:funds"),
  demand: pv("profile_x", "demand:sd_a"),
};
const Y = {
  intent: pv("profile_y", "intent:Forward"),
  demand: pv("profile_y", "demand:sd_b"),
};

const stageNode = (id: string, kind: string, attrs: Record<string, unknown> = {}): AnalyzeNode =>
  ({ id, kind, label: id.split(":").slice(2).join(":"), attrs }) as AnalyzeNode;
const edge = (
  source: string,
  target: string,
  kind: string,
  attrs: Record<string, unknown> = {},
): AnalyzeEdge => ({ source, target, kind, attrs }) as AnalyzeEdge;

const X_ROUTES = named({ source: X.intent, target: X.destination, kind: "pv_routes_to" });
const X_POSTS = named({ source: X.posting, target: X.ledger, kind: "pv_posts_to" });
const X_EMITS = named({ source: X.destination, target: X.outgoing, kind: "pv_emits" });
const X_CROSS = named({ source: X.demand, target: Y.demand, kind: "pv_cross_pipeline" });

/** profile_x: a route, a posting rule and a demand whose payment triggers a
 *  demand of profile_y. The edges are in the order the service answers them:
 *  a structural edge, a posting edge, a structural edge, the cross edge. */
function pipelineWorld(): SessionState {
  const opened = captured.openValid().body;
  const cross = edge(X.demand, Y.demand, "pv_cross_pipeline", {
    target_node_id: Y.demand,
    target_profile_id: "profile_y",
  });
  return {
    ...opened,
    analysis: {
      ...opened.analysis,
      pipeline_views: [
        {
          profile_id: "profile_x",
          label: "profile_x",
          nodes: [
            stageNode(X.intent, "pv_intent"),
            stageNode(X.destination, "pv_destination"),
            stageNode(X.outgoing, "pv_outgoing_intent"),
            stageNode(X.posting, "pv_posting"),
            stageNode(X.ledger, "pv_ledger"),
            stageNode(X.demand, "pv_settlement_demand"),
            // The stand-in of the other profile's node in this scope.
            stageNode(Y.demand, "pv_outgoing_intent", { stub_for_profile_id: "profile_y" }),
          ],
          edges: [
            edge(X.intent, X.destination, "pv_routes_to"),
            edge(X.posting, X.ledger, "pv_posts_to"),
            edge(X.destination, X.outgoing, "pv_emits"),
            cross,
          ],
          summary: {},
        },
        {
          profile_id: "profile_y",
          label: "profile_y",
          nodes: [stageNode(Y.intent, "pv_intent"), stageNode(Y.demand, "pv_settlement_demand")],
          edges: [],
          summary: {},
        },
      ],
      pipeline_aggregate: {
        nodes: [],
        edges: [cross],
        summary: { cross_pipeline_edge_count: 1 },
        profiles: ["profile_x", "profile_y"],
      },
    } as SessionState["analysis"],
  };
}

/** The page attached to the draft the process has open. Every Confirm
 *  answers the next revision, with the graph `onApply` makes of the last. */
async function attach(
  state: SessionState = pipelineWorld(),
  onApply: (graph: SessionState["analysis"]["graph"], revision: number) => SessionState["analysis"]["graph"] = (
    g,
  ) => g,
) {
  let current = state;
  const service = fakeService({
    current: state,
    extra: (call) => {
      const path = call.path.split("?")[0];
      if (call.method === "POST" && /^\/session\/[^/]+\/apply$/.test(path)) {
        const revision = current.revision + 1;
        current = {
          ...current,
          revision,
          dirty: true,
          undo_depth: current.undo_depth + 1,
          analysis: { ...current.analysis, graph: onApply(current.analysis.graph, revision) },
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
describe("a selected edge is the edge that was pressed", () => {
  it("in Focus mode, where the canvas draws a part of the graph: the strip names that edge and Open fields opens it", async () => {
    const { user } = await attach();
    openView("graph");
    pressNode(MERCHANTS);
    focusMode(true, 1);
    // The neighborhood: the vendor and its product, and the one edge between
    // them. It is not the first edge of the topology graph.
    expect(live().props.nodes.map((n) => n.id).sort()).toEqual([ACCEPTANCE, MERCHANTS].sort());
    expect(drawnEdges().map((e) => e.name)).toEqual([MERCHANTS_OWNS]);

    pressEdge(MERCHANTS_OWNS);
    expect(strip()).toHaveAttribute("data-selected", "edge");
    expect(stripId()).toBe(MERCHANTS_OWNS);
    expect(screen.getByTestId("selection-kind")).toHaveTextContent("owns");
    // The whole graph is drawn again, and the edge that is highlighted is
    // the one that was pressed.
    expect(drawnEdges().map((e) => e.name)).toContain(ALPHA_OWNS);
    expect(highlightedEdge()).toBe(MERCHANTS_OWNS);
    expect(screen.queryByTestId("selection-elsewhere")).toBeNull();

    await user.click(screen.getByTestId("open-fields"));
    expect(openViewName()).toBe("world");
    const fields = screen.getByTestId("world-fields");
    expect(fields).toHaveTextContent("vendor_merchants_row");
    expect(fields).not.toHaveTextContent("vendor_alpha");
  });

  it("a cross-pipeline edge pressed in Focus mode jumps to its target", async () => {
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    await user.click(screen.getByTestId("pipeline-scope-profile_x"));
    pressNode(X.demand);
    focusMode(true, 1);
    expect(drawnEdges().map((e) => e.name)).toEqual([X_CROSS]);
    canvas.calls.length = 0;

    pressEdge(X_CROSS);
    // The jump: the target is selected and the canvas is asked to show it.
    expect(strip()).toHaveAttribute("data-selected", "node");
    expect(stripId()).toBe(Y.demand);
    expect(focusCalls()).toContain(`focusNode:${Y.demand}`);
  });

  it("stays that edge when an edge filter changes what is drawn, and says so when the filter hides it", async () => {
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    await user.click(screen.getByTestId("pipeline-scope-profile_x"));
    // Structural and cross-pipeline edges are drawn.
    expect(drawnEdges().map((e) => e.name)).toEqual([X_ROUTES, X_EMITS, X_CROSS]);
    pressEdge(X_EMITS);
    expect(stripId()).toBe(X_EMITS);

    // Postings on: a posting edge is drawn between the two structural ones.
    await user.click(screen.getByTestId("edge-filter-input-posting"));
    expect(drawnEdges().map((e) => e.name)).toEqual([X_ROUTES, X_POSTS, X_EMITS, X_CROSS]);
    expect(stripId()).toBe(X_EMITS);
    expect(highlightedEdge()).toBe(X_EMITS);

    // Structural off: the selected edge is not drawn. It is still the
    // selection, and the strip says it is not on the graph.
    await user.click(screen.getByTestId("edge-filter-input-structural"));
    expect(drawnEdges().map((e) => e.name)).toEqual([X_POSTS, X_CROSS]);
    expect(stripId()).toBe(X_EMITS);
    expect(highlightedEdge()).toBeNull();
    expect(screen.getByTestId("selection-elsewhere")).toHaveTextContent("not drawn on this graph");

    // Structural on again: it is highlighted again.
    await user.click(screen.getByTestId("edge-filter-input-structural"));
    expect(highlightedEdge()).toBe(X_EMITS);
    expect(screen.queryByTestId("selection-elsewhere")).toBeNull();
  });

  it("stays that edge through a confirmed edit that moves it in the analysis, and is cleared by an edit that removes it", async () => {
    const { user } = await attach(pipelineWorld(), (graph, revision) =>
      revision === 1
        ? {
            // One more vendor, and its edge ahead of every other edge.
            ...graph,
            nodes: [...graph.nodes, { id: "vendor:added", kind: "vendor", label: "added", attrs: {} }],
            edges: [
              { source: "vendor:added", target: ALPHA_CARD, kind: "role_binding", attrs: {} },
              ...graph.edges.map((e) => ({ ...e })),
            ],
          }
        : { ...graph, edges: graph.edges.filter((e) => named(e) !== POP_SPENDS) },
    );
    openView("graph");
    pressEdge(POP_SPENDS);
    expect(stripId()).toBe(POP_SPENDS);

    await confirmABatch(user);
    openView("graph");
    await waitFor(() => expect(live().props.nodes.some((n) => n.id === "vendor:added")).toBe(true));
    expect(stripId()).toBe(POP_SPENDS);
    expect(highlightedEdge()).toBe(POP_SPENDS);

    await confirmABatch(user);
    openView("graph");
    await waitFor(() => expect(drawnEdges().map((e) => e.name)).not.toContain(POP_SPENDS));
    expect(strip()).toHaveAttribute("data-selected", "none");
    expect(live().props.focusedEdgeId).toBeNull();
  });

  it("an edge chosen in World for a party of the other graph is named on Graph as not drawn there", async () => {
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    selectParty(POP);
    // A connection row of the Pop's fields.
    const row = within(screen.getByTestId("world-fields"))
      .getAllByRole("button")
      .find((b) => /spends_at/.test(b.textContent ?? ""));
    expect(row).toBeDefined();
    await user.click(row!);
    openView("graph");
    expect(strip()).toHaveAttribute("data-selected", "edge");
    expect(stripId()).toBe(POP_SPENDS);
    expect(screen.getByTestId("selection-elsewhere")).toBeInTheDocument();
    expect(live().props.focusedEdgeId).toBeNull();
  });
});

// ===========================================================================
describe("Focus mode has a layout of its own", () => {
  it("the viewport goes to the focus node when it starts, and to the selection when it ends", async () => {
    await attach();
    openView("graph");
    pressNode(MERCHANTS);
    expect(focusCalls()).toHaveLength(0);

    focusMode(true, 1);
    expect(screen.getByTestId("graph-pane")).toHaveAttribute("data-flavor", "focus");
    // The radial layout puts the focus node at its origin.
    expect(live().props.nodes.find((n) => n.id === MERCHANTS)!.position).toEqual({ x: 0, y: 0 });
    expect(focusCalls()).toEqual([`focusNode:${MERCHANTS}`]);

    focusMode(false);
    expect(screen.getByTestId("graph-pane")).toHaveAttribute("data-flavor", "topology");
    expect(focusCalls()).toEqual([`focusNode:${MERCHANTS}`, `focusNode:${MERCHANTS}`]);

    // Ended by a press on an edge: an end of that edge.
    focusMode(true);
    pressEdge(MERCHANTS_OWNS);
    expect(screen.getByTestId("graph-pane")).toHaveAttribute("data-flavor", "topology");
    expect(focusCalls().slice(3)).toEqual([`focusNode:${MERCHANTS}`]);

    // Ended by a press on the empty canvas: the node the focus was on.
    pressNode(ACCEPTANCE);
    expect(screen.getByTestId("graph-pane")).toHaveAttribute("data-flavor", "focus");
    canvas.calls.length = 0;
    pressPane();
    expect(screen.getByTestId("graph-pane")).toHaveAttribute("data-flavor", "topology");
    expect(strip()).toHaveAttribute("data-selected", "none");
    expect(focusCalls()).toEqual([`focusNode:${ACCEPTANCE}`]);
  });

  it("a node dragged in one layout keeps that place there, and is not moved in the other", async () => {
    await attach();
    openView("graph");
    const placeOf = (id: string) => live().props.nodes.find((n) => n.id === id)!.position;
    const laidOutAt = { ...placeOf(ACCEPTANCE) };

    // Dragged in the graph's own layout.
    act(() => live().props.onNodeMoved?.(ACCEPTANCE, { x: 1900, y: -110 }));
    expect(placeOf(ACCEPTANCE)).toEqual({ x: 1900, y: -110 });

    // The neighborhood layout places it on its ring, near the focus node.
    pressNode(MERCHANTS);
    focusMode(true, 1);
    const onRing = { ...placeOf(ACCEPTANCE) };
    expect(onRing).not.toEqual({ x: 1900, y: -110 });
    expect(Math.hypot(onRing.x, onRing.y)).toBeLessThan(600);

    // Dragged in the neighborhood layout: it stays there while that is shown.
    act(() => live().props.onNodeMoved?.(ACCEPTANCE, { x: 130, y: -140 }));
    expect(placeOf(ACCEPTANCE)).toEqual({ x: 130, y: -140 });

    // The graph's own layout still has the place it was dragged to there.
    focusMode(false);
    expect(placeOf(ACCEPTANCE)).toEqual({ x: 1900, y: -110 });
    // And the neighborhood of the same node still has its own.
    focusMode(true);
    expect(placeOf(ACCEPTANCE)).toEqual({ x: 130, y: -140 });

    // Reset manual layout releases the pins of the layout that is shown.
    fireEvent.click(screen.getByTestId("btn-reset-layout"));
    expect(placeOf(ACCEPTANCE)).toEqual(onRing);
    focusMode(false);
    expect(placeOf(ACCEPTANCE)).toEqual({ x: 1900, y: -110 });
    fireEvent.click(screen.getByTestId("btn-reset-layout"));
    expect(placeOf(ACCEPTANCE)).toEqual(laidOutAt);
  });

  it("each layout has the viewport it was left at", async () => {
    const { user } = await attach();
    openView("graph");
    act(() => live().props.onViewportChange?.({ x: -300, y: -200, zoom: 1 }));
    pressNode(MERCHANTS);
    focusMode(true, 1);
    act(() => live().props.onViewportChange?.({ x: 530, y: 280, zoom: 1 }));

    // Back with Focus mode still on: the viewport of the neighborhood.
    openView("checks");
    openView("graph");
    expect(lastMount().initialViewport).toEqual({ x: 530, y: 280, zoom: 1 });

    // Back with nothing selected: the graph's own layout, on its viewport.
    openView("world");
    await user.click(screen.getByTestId("section-simulation"));
    openView("graph");
    expect(screen.getByTestId("graph-pane")).toHaveAttribute("data-flavor", "topology");
    expect(lastMount().initialViewport).toEqual({ x: -300, y: -200, zoom: 1 });
  });

  it("needs a selected node the shown graph has: a party of the other graph leaves the graph whole", async () => {
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    focusMode(true, 1);
    const whole = live().props.nodes.map((n) => n.id);
    expect(whole.length).toBeGreaterThan(0);
    selectParty(POP);
    openView("graph");
    expect(screen.getByTestId("selection-elsewhere")).toBeInTheDocument();
    expect(lastMount().props.nodes.map((n) => n.id)).toEqual(whole);
    expect(lastMount().props.fadedNodeIds.size).toBe(0);
    expect(screen.getByTestId("graph-pane")).toHaveAttribute("data-focus-active", "false");
  });
});

// ===========================================================================
describe("a pressed supernode", () => {
  const SUPER_X = "pv_super:profile_x";

  /** jsdom measures nothing: the pane is given a frame, and the stage nodes
   *  of profile_x a rectangle below it, or inside it. */
  function measure(where: { stagesInside: boolean }) {
    const rect = (x: number, y: number, width: number, height: number) =>
      ({ x, y, width, height, left: x, top: y, right: x + width, bottom: y + height, toJSON: () => ({}) }) as DOMRect;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this.getAttribute("data-testid") === "graph-pane") return rect(0, 0, 800, 600);
      if (this.classList.contains("react-flow__node")) {
        const id = this.getAttribute("data-id") ?? "";
        if (id.startsWith("pv:profile_x:")) {
          // One of them in sight, or all of them below the pane.
          return where.stagesInside && id === X.ledger ? rect(100, 300, 220, 56) : rect(100, 1500, 220, 56);
        }
        return rect(100, 100, 220, 56);
      }
      return rect(0, 0, 0, 0);
    });
  }

  it("stays the selection while its stage nodes are drawn: the strip names the profile and Open fields opens it", async () => {
    measure({ stagesInside: false });
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    expect(live().props.nodes.map((n) => n.id)).toEqual([SUPER_X, "pv_super:profile_y"]);

    pressNode(SUPER_X);
    expect(live().props.nodes.map((n) => n.id)).toContain(X.intent);
    expect(live().props.nodes.map((n) => n.id)).not.toContain(SUPER_X);
    expect(screen.getByTestId("expand-state")).toHaveTextContent("1/2 expanded");
    expect(strip()).toHaveAttribute("data-selected", "node");
    expect(stripId()).toBe(SUPER_X);
    expect(screen.getByTestId("selection-kind")).toHaveTextContent("pv_super");
    expect(screen.getByTestId("selection-label")).toHaveTextContent("profile_x");
    expect(screen.getByTestId("selection-expanded")).toBeInTheDocument();
    // It is drawn, as its stage nodes: nothing to go and look for.
    expect(screen.queryByTestId("selection-elsewhere")).toBeNull();
    expect(screen.queryByTestId("selection-reveal")).toBeNull();

    // None of the stage nodes is inside the pane: the viewport goes to the first.
    await waitFor(() => expect(focusCalls()).toEqual([`focusNode:${X.intent}`]));

    await user.click(screen.getByTestId("open-fields"));
    expect(openViewName()).toBe("world");
    expect(screen.queryByTestId("world-nothing-selected")).toBeNull();
    expect(screen.getByTestId("show-on-graph")).toBeInTheDocument();

    // Show on graph from there: the viewport goes to the first stage node,
    // which is what the canvas draws for the profile.
    canvas.calls.length = 0;
    await user.click(screen.getByTestId("show-on-graph"));
    expect(openViewName()).toBe("graph");
    expect(stripId()).toBe(SUPER_X);
    expect(focusCalls()[0]).toBe(`focusNode:${X.intent}`);
  });

  it("leaves the viewport alone when one of its stage nodes is in sight", async () => {
    measure({ stagesInside: true });
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    pressNode(SUPER_X);
    expect(live().props.nodes.map((n) => n.id)).toContain(X.intent);
    await new Promise((done) => setTimeout(done, 300));
    expect(focusCalls()).toHaveLength(0);
  });
});

// ===========================================================================
describe("the find text does not fade what the author asked to see", () => {
  it("Show on graph drops the find text: the party and its neighborhood are drawn lit", async () => {
    const { user } = await attach();
    openView("graph");
    await user.type(screen.getByTestId("search-input"), "Alpha Prepaid{Enter}");
    expect(live().props.fadedNodeIds.has(MERCHANTS)).toBe(true);

    selectParty(MERCHANTS);
    await user.click(screen.getByTestId("show-on-graph"));
    expect(openViewName()).toBe("graph");
    expect(stripId()).toBe(MERCHANTS);
    expect(screen.getByTestId("search-input")).toHaveValue("");
    expect(lastMount().props.fadedNodeIds.size).toBe(0);
  });

  it("a find text typed in a pipeline scope does not fade the topology a party is shown on", async () => {
    const { user } = await attach();
    openView("graph");
    await user.click(screen.getByTestId("btn-view-pipeline"));
    await user.click(screen.getByTestId("pipeline-scope-profile_x"));
    await user.type(screen.getByTestId("search-input"), "funds");
    selectParty(POP);
    await user.click(screen.getByTestId("show-on-graph"));
    expect(screen.getByTestId("wb-app")).toHaveAttribute("data-view-mode", "topology");
    expect(screen.queryByTestId("find-none")).toBeNull();
    expect(lastMount().props.fadedNodeIds.size).toBe(0);
  });

  it("the selected node is not faded by a find text it does not match", async () => {
    const { user } = await attach();
    openView("graph");
    await user.type(screen.getByTestId("search-input"), "Alpha Prepaid");
    // A party chosen in World; Graph is opened by its tab, the find text stays.
    selectParty(MERCHANTS);
    openView("graph");
    expect(screen.getByTestId("search-input")).toHaveValue("Alpha Prepaid");
    const faded = lastMount().props.fadedNodeIds;
    expect(faded.has(MERCHANTS)).toBe(false);
    expect(faded.has(ALPHA_CARD)).toBe(false);
    expect(faded.has(POP)).toBe(true);
  });
});

// ===========================================================================
describe("a draft with no party yet", () => {
  it("Graph says the draft has nothing to draw, not that no draft is open", async () => {
    await attach(captured.openBlank().body);
    openView("graph");
    expect(strip()).toHaveAttribute("data-selected", "none");
    const inspect = screen.getByTestId("selection-none").textContent ?? "";
    expect(inspect).toMatch(/This draft has no party yet/);
    expect(inspect).toMatch(/Switch to Edit/);
    expect(inspect).not.toMatch(/open a draft|analyze YAML/i);

    setMode("edit");
    openView("graph");
    const edit = screen.getByTestId("selection-none").textContent ?? "";
    expect(edit).toMatch(/This draft has no party yet/);
    expect(edit).toMatch(/Add a vendor or a Pop with the actions above/);
    expect(edit).not.toMatch(/open a draft|analyze YAML/i);
    // The actions it points at are there.
    expect(screen.getByTestId("slot-graph-actions")).toBeInTheDocument();
  });
});
