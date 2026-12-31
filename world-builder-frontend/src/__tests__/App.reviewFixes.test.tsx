/* Review findings of the v0.5_editor delivery, on the page (handoff 98).
 * One describe per finding id. The service is the mocked `fetch` of
 * editorHarness; where a finding needs a session state the captured payloads
 * do not hold, the state is the captured one with its graph or its
 * diagnostics replaced.
 */

import { createEvent, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

import App, { nodeIdBeforeRename, renamedNodeId } from "../App";
import type { PreviewBody, RefusalBody, SessionState } from "../lib/editorTypes";
import { layoutGraph } from "../lib/layout";
import type { AnalyzeEdge, AnalyzeNode, Diagnostic, EdgeKind, NodeKind } from "../lib/types";
import {
  captured,
  fakeService,
  type Captured,
  type FakeServiceOptions,
  type RecordedCall,
} from "./editorHarness";
import { contract, popPayload } from "./fixtures/inspectContract";

type User = ReturnType<typeof userEvent.setup>;

// The fits the page asks the canvas for are counted: React Flow is the real
// one, and `fitView` of the object `useReactFlow` returns is wrapped in place.
const canvas = vi.hoisted(() => ({ fits: 0 }));
vi.mock("@xyflow/react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@xyflow/react")>();
  const wrapped = new WeakSet<object>();
  return {
    ...actual,
    useReactFlow: () => {
      const flow = actual.useReactFlow();
      if (!wrapped.has(flow)) {
        wrapped.add(flow);
        const fitView = flow.fitView;
        flow.fitView = (...args: Parameters<typeof fitView>) => {
          canvas.fits += 1;
          return fitView(...args);
        };
      }
      return flow;
    },
  };
});

// The asynchronous layout pass is counted, and capped: a page that asks for
// it in a loop is stopped by the cap, so such a test fails and does not hang.
// The pass itself is the real one (in jsdom it resolves at once with the
// synchronous layout). The page asks for it only where the test says the
// runtime is not a test runner (`liveLayoutPass`).
const layoutPass = vi.hoisted(() => ({ calls: 0, cap: 400 }));
vi.mock("../lib/layout", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/layout")>();
  return {
    ...actual,
    elkLayoutGraph: (...args: Parameters<typeof actual.elkLayoutGraph>) => {
      layoutPass.calls += 1;
      if (layoutPass.calls > layoutPass.cap) return new Promise<never>(() => {});
      return actual.elkLayoutGraph(...args);
    },
  };
});

const ok = <T,>(body: T): Captured<T> => ({ status: 200, body });

async function start(options: FakeServiceOptions = {}) {
  const service = fakeService(options);
  const user = userEvent.setup();
  render(<App />);
  await waitFor(() =>
    expect((screen.getByTestId("select-template") as HTMLSelectElement).options.length).toBe(
      captured.templates().body.templates.length + 1,
    ),
  );
  return { service, user };
}

/** Open the valid prototype_v0 world from pasted text. */
async function openValidWorld(options: FakeServiceOptions = {}) {
  const ctx = await start(options);
  fireEvent.change(screen.getByTestId("yaml-input"), {
    target: { value: "config_version: v0\n# the service is mocked\n" },
  });
  await ctx.user.click(screen.getByTestId("btn-open-text"));
  await screen.findByTestId("session-status");
  await waitFor(() => expect(ctx.service.callsTo("GET", "/operations")).toHaveLength(1));
  return ctx;
}

async function editMode(user: User) {
  if (screen.getByTestId("mode-edit").getAttribute("data-active") !== "true") {
    await user.click(screen.getByTestId("mode-edit"));
  }
}

/** In Edit mode, open the form of one operation through the operations menu. */
async function openOperationForm(user: User, op: string) {
  await editMode(user);
  const filter = await screen.findByTestId("operations-filter");
  await user.clear(filter);
  await user.type(filter, op);
  const item = screen
    .getAllByTestId("operation-item")
    .find((b) => b.getAttribute("data-op") === op)!;
  await user.click(item);
  return screen.findByTestId("operation-form");
}

/** Preview an operation that needs no argument and confirm the preview. */
async function confirmABatch(user: User) {
  await openOperationForm(user, "set_scenario");
  await user.click(screen.getByTestId("operation-form-submit"));
  await screen.findByTestId("preview-dialog");
  await user.click(screen.getByTestId("preview-confirm"));
  await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
}

function selectNode(nodeId: string) {
  const el = document.querySelector(`.react-flow__node[data-id="${nodeId}"]`);
  if (!el) throw new Error(`the graph has no node '${nodeId}'`);
  fireEvent.click(el);
}

function graphNodeIds(): string[] {
  return Array.from(document.querySelectorAll(".react-flow__node")).map(
    (n) => n.getAttribute("data-id") ?? "",
  );
}

/** Where React Flow draws each node. */
function nodePositions(): Record<string, { x: number; y: number }> {
  const out: Record<string, { x: number; y: number }> = {};
  for (const el of Array.from(document.querySelectorAll<HTMLElement>(".react-flow__node"))) {
    const m = /translate\((-?[\d.]+)px,\s*(-?[\d.]+)px\)/.exec(el.style.transform);
    if (!m) throw new Error(`node without a position: ${el.getAttribute("data-id")}`);
    out[el.getAttribute("data-id") ?? ""] = { x: Number(m[1]), y: Number(m[2]) };
  }
  return out;
}

function overlappingPairs(shown: Record<string, { x: number; y: number }>): string[][] {
  const ids = Object.keys(shown);
  const out: string[][] = [];
  for (let i = 0; i < ids.length; i++) {
    for (let j = i + 1; j < ids.length; j++) {
      const a = shown[ids[i]];
      const b = shown[ids[j]];
      if (Math.abs(a.x - b.x) < 220 && Math.abs(a.y - b.y) < 56) out.push([ids[i], ids[j]]);
    }
  }
  return out;
}

const inspectCalls = (calls: RecordedCall[]) =>
  calls
    .filter((c) => c.method === "GET" && c.path.includes("/inspect?"))
    .map((c) => new URLSearchParams(c.path.split("?")[1]).get("node_id"));

// --------------------------------------------------------------------------
describe("graph-nodes-stack-after-confirm", () => {
  const node = (id: string): AnalyzeNode => ({
    id,
    kind: id.slice(0, id.indexOf(":")) as NodeKind,
    label: id,
    attrs: {},
  });
  const edge = (source: string, target: string, kind: string): AnalyzeEdge => ({
    source,
    target,
    kind: kind as EdgeKind,
    attrs: {},
  });
  const party = (vendor: string, product: string, profile: string) => [
    edge(`vendor:${vendor}`, `product:${vendor}/${product}`, "owns"),
    edge(`product:${vendor}/${product}`, `pipeline_profile:${profile}`, "binds_profile"),
  ];
  const roles = (vendor: string, product: string) => [
    edge(`product:${vendor}/${product}`, `vendor:${vendor}`, "role_binding"),
    edge(`product:${vendor}/${product}`, `product:${vendor}/${product}`, "role_binding"),
  ];
  // The topology graphs the service answers after kit_custodian_bank,
  // kit_funding_rail and kit_prepaid_issuer on a new world.
  const GRAPHS: { nodes: AnalyzeNode[]; edges: AnalyzeEdge[] }[] = [
    {
      nodes: ["pipeline_profile:bank_profile", "vendor:bank_v", "product:bank_v/bank_p"].map(node),
      edges: [...party("bank_v", "bank_p", "bank_profile"), ...roles("bank_v", "bank_p")],
    },
    {
      nodes: [
        "pipeline_profile:bank_profile",
        "pipeline_profile:rail_profile",
        "vendor:bank_v",
        "product:bank_v/bank_p",
        "vendor:rail_v",
        "product:rail_v/rail_p",
      ].map(node),
      edges: [
        ...party("bank_v", "bank_p", "bank_profile"),
        ...party("rail_v", "rail_p", "rail_profile"),
        ...roles("bank_v", "bank_p"),
        ...roles("rail_v", "rail_p"),
      ],
    },
    {
      nodes: [
        "pipeline_profile:bank_profile",
        "pipeline_profile:rail_profile",
        "pipeline_profile:iss_profile",
        "vendor:bank_v",
        "product:bank_v/bank_p",
        "vendor:rail_v",
        "product:rail_v/rail_p",
        "vendor:iss_v",
        "product:iss_v/card_p",
      ].map(node),
      edges: [
        ...party("bank_v", "bank_p", "bank_profile"),
        ...party("rail_v", "rail_p", "rail_profile"),
        ...party("iss_v", "card_p", "iss_profile"),
        ...roles("bank_v", "bank_p"),
        ...roles("rail_v", "rail_p"),
        ...roles("iss_v", "card_p"),
        edge("product:iss_v/card_p", "product:rail_v/rail_p", "role_binding"),
        edge("product:iss_v/card_p", "product:bank_v/bank_p", "role_binding"),
        edge("product:iss_v/card_p", "product:bank_v/bank_p", "holds_claim_at"),
        edge("product:iss_v/card_p", "product:bank_v/bank_p", "holds_claim_at"),
      ],
    },
  ];

  /** A service whose every Confirm answers the next of the three graphs. */
  function kitsService() {
    let applied = 0;
    const blank = captured.openBlank().body;
    return fakeService({
      extra: (call) => {
        if (call.method !== "POST" || !/^\/session\/[^/]+\/apply$/.test(call.path)) return undefined;
        const graph = GRAPHS[Math.min(applied, GRAPHS.length - 1)];
        applied += 1;
        const state: SessionState = {
          ...blank,
          revision: applied,
          dirty: true,
          undo_depth: applied,
          analysis: { ...blank.analysis, graph },
        };
        return ok(state);
      },
    });
  }

  async function threeKits() {
    kitsService();
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByTestId("btn-new-world"));
    await screen.findByTestId("session-status");
    for (const graph of GRAPHS) {
      await confirmABatch(user);
      await waitFor(() => expect(graphNodeIds()).toHaveLength(graph.nodes.length));
    }
    return user;
  }

  it("after three confirmed kits no node is drawn on another, and the earlier nodes did not move", async () => {
    kitsService();
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByTestId("btn-new-world"));
    await screen.findByTestId("session-status");

    let before: Record<string, { x: number; y: number }> = {};
    for (const graph of GRAPHS) {
      await confirmABatch(user);
      await waitFor(() => expect(graphNodeIds()).toHaveLength(graph.nodes.length));
      const shown = nodePositions();
      expect(overlappingPairs(shown)).toEqual([]);
      for (const [id, position] of Object.entries(before)) expect(shown[id]).toEqual(position);
      before = shown;
    }
  });

  it("Auto layout lays every node out again: the layout of a newly opened document", async () => {
    const user = await threeKits();
    const kept = nodePositions();
    await user.click(screen.getByTestId("btn-auto-layout"));
    const last = GRAPHS[GRAPHS.length - 1];
    const opened = Object.fromEntries(
      layoutGraph(last.nodes, last.edges, { flavor: "topology" }).nodes.map((n) => [
        n.id,
        n.position,
      ]),
    );
    await waitFor(() => expect(nodePositions()).toEqual(opened));
    // The mental-map layout was another one, so the button did something.
    expect(kept).not.toEqual(opened);
    expect(overlappingPairs(nodePositions())).toEqual([]);
  });
});

// --------------------------------------------------------------------------
describe("graph nodes stack when an id comes back", () => {
  const node = (id: string): AnalyzeNode => ({
    id,
    kind: id.slice(0, id.indexOf(":")) as NodeKind,
    label: id,
    attrs: {},
  });
  const edge = (source: string, target: string, kind: string): AnalyzeEdge => ({
    source,
    target,
    kind: kind as EdgeKind,
    attrs: {},
  });
  const party = (vendor: string, product: string, profile: string) => ({
    nodes: [`pipeline_profile:${profile}`, `vendor:${vendor}`, `product:${vendor}/${product}`],
    edges: [
      edge(`vendor:${vendor}`, `product:${vendor}/${product}`, "owns"),
      edge(`product:${vendor}/${product}`, `pipeline_profile:${profile}`, "binds_profile"),
      edge(`product:${vendor}/${product}`, `vendor:${vendor}`, "role_binding"),
      edge(`product:${vendor}/${product}`, `product:${vendor}/${product}`, "role_binding"),
    ],
  });
  const BANK = party("bank_v", "bank_p", "bank_profile");
  const RAIL = party("rail_v", "rail_p", "rail_profile");
  const BLANK_GRAPH = { nodes: [] as AnalyzeNode[], edges: [] as AnalyzeEdge[] };
  const BANK_GRAPH = { nodes: BANK.nodes.map(node), edges: BANK.edges };
  const RAIL_GRAPH = { nodes: RAIL.nodes.map(node), edges: RAIL.edges };
  // Node order as the service answers it: the profiles, then the parties.
  const BOTH_GRAPH = {
    nodes: [
      BANK.nodes[0],
      RAIL.nodes[0],
      ...BANK.nodes.slice(1),
      ...RAIL.nodes.slice(1),
    ].map(node),
    edges: [...BANK.edges, ...RAIL.edges],
  };

  /** A service that answers the next graph of `applies` to every Confirm and
   *  the blank graph to every Undo. */
  function replayService(applies: { nodes: AnalyzeNode[]; edges: AnalyzeEdge[] }[]) {
    let applied = 0;
    let revision = 0;
    const blank = captured.openBlank().body;
    const state = (graph: { nodes: AnalyzeNode[]; edges: AnalyzeEdge[] }): SessionState => {
      revision += 1;
      return {
        ...blank,
        revision,
        dirty: true,
        undo_depth: graph.nodes.length > 0 ? 1 : 0,
        redo_depth: graph.nodes.length > 0 ? 0 : 1,
        analysis: { ...blank.analysis, graph },
      };
    };
    return fakeService({
      extra: (call) => {
        if (call.method !== "POST") return undefined;
        if (/^\/session\/[^/]+\/apply$/.test(call.path)) {
          const graph = applies[Math.min(applied, applies.length - 1)];
          applied += 1;
          return ok(state(graph));
        }
        if (/^\/session\/[^/]+\/undo$/.test(call.path)) return ok(state(BLANK_GRAPH));
        return undefined;
      },
    });
  }

  it("kit A, undo, kit B, kit A again with the same ids: no node is drawn on another", async () => {
    replayService([BANK_GRAPH, RAIL_GRAPH, BOTH_GRAPH]);
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByTestId("btn-new-world"));
    await screen.findByTestId("session-status");

    await confirmABatch(user); // the bank
    await waitFor(() => expect(graphNodeIds().sort()).toEqual([...BANK.nodes].sort()));
    const bankFirst = nodePositions();

    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() => expect(graphNodeIds()).toHaveLength(0));

    await confirmABatch(user); // the rail, on the empty graph
    await waitFor(() => expect(graphNodeIds().sort()).toEqual([...RAIL.nodes].sort()));
    const rail = nodePositions();
    // The rail is laid out as on a new document: on the spots the bank had.
    expect(Object.values(rail)).toEqual(Object.values(bankFirst));

    await confirmABatch(user); // the bank again, the same ids
    await waitFor(() => expect(graphNodeIds()).toHaveLength(6));
    const shown = nodePositions();
    expect(overlappingPairs(shown)).toEqual([]);
    // The nodes that were shown did not move; the bank came in beside them.
    for (const id of RAIL.nodes) expect(shown[id]).toEqual(rail[id]);
  });

  it("an undo and a redo of the last kit show its nodes where they were", async () => {
    // Confirm bank, confirm bank + rail, undo (the fake answers blank), then
    // the same two confirms again: every node is a new node each time.
    replayService([BANK_GRAPH, BOTH_GRAPH, BANK_GRAPH, BOTH_GRAPH]);
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByTestId("btn-new-world"));
    await screen.findByTestId("session-status");
    await confirmABatch(user);
    await waitFor(() => expect(graphNodeIds()).toHaveLength(3));
    await confirmABatch(user);
    await waitFor(() => expect(graphNodeIds()).toHaveLength(6));
    const before = nodePositions();
    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() => expect(graphNodeIds()).toHaveLength(0));
    await confirmABatch(user);
    await waitFor(() => expect(graphNodeIds()).toHaveLength(3));
    await confirmABatch(user);
    await waitFor(() => expect(graphNodeIds()).toHaveLength(6));
    expect(nodePositions()).toEqual(before);
    expect(overlappingPairs(nodePositions())).toEqual([]);
  });

  /** Drag a node of the canvas by `dx`, `dy` (the canvas is at zoom 1). */
  function dragNode(nodeId: string, dx: number, dy: number) {
    const el = document.querySelector(`.react-flow__node[data-id="${nodeId}"]`);
    if (!el) throw new Error(`the graph has no node '${nodeId}'`);
    // The canvas listens for the rest of a drag on the window the press names
    // (`event.view`), which jsdom does not let an event be made with.
    const mouse = (type: "mouseDown" | "mouseMove" | "mouseUp", target: Element | Window, x: number, y: number) => {
      const event = createEvent[type](target, { clientX: x, clientY: y, button: 0 });
      Object.defineProperty(event, "view", { value: window });
      fireEvent(target, event);
    };
    mouse("mouseDown", el, 10, 10);
    // The drag starts once the pointer has left the press, and the node then
    // follows the pointer from where it was at that moment.
    mouse("mouseMove", window, 14, 10);
    mouse("mouseMove", window, 14 + dx, 10 + dy);
    mouse("mouseUp", window, 14 + dx, 10 + dy);
  }

  it("the pin of a dragged node is released when the node leaves the document", async () => {
    replayService([BANK_GRAPH, BOTH_GRAPH]);
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByTestId("btn-new-world"));
    await screen.findByTestId("session-status");
    await confirmABatch(user);
    await waitFor(() => expect(graphNodeIds()).toHaveLength(3));

    // Where a newly opened document with both parties shows its nodes.
    const opened = Object.fromEntries(
      layoutGraph(BOTH_GRAPH.nodes, BOTH_GRAPH.edges, { flavor: "topology" }).nodes.map((n) => [
        n.id,
        n.position,
      ]),
    );
    // The author drags the bank's vendor to the spot the rail's vendor has there.
    const from = nodePositions()["vendor:bank_v"];
    const spot = opened["vendor:rail_v"];
    dragNode("vendor:bank_v", spot.x - from.x, spot.y - from.y);
    await waitFor(() => expect(nodePositions()["vendor:bank_v"]).toEqual(spot));

    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() => expect(graphNodeIds()).toHaveLength(0));
    await confirmABatch(user);
    await waitFor(() => expect(graphNodeIds()).toHaveLength(6));
    // Nothing of the earlier graph is left: the layout of a new document.
    expect(nodePositions()).toEqual(opened);
  });

  it("a node dropped on another stays where it was dropped, and the node it covers does not move", async () => {
    replayService([BANK_GRAPH]);
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByTestId("btn-new-world"));
    await screen.findByTestId("session-status");
    await confirmABatch(user);
    await waitFor(() => expect(graphNodeIds()).toHaveLength(3));

    const before = nodePositions();
    const from = before["vendor:bank_v"];
    const onto = before["product:bank_v/bank_p"];
    const dropped = { x: onto.x + 30, y: onto.y - 20 };
    dragNode("vendor:bank_v", dropped.x - from.x, dropped.y - from.y);
    await waitFor(() => expect(nodePositions()["vendor:bank_v"]).toEqual(dropped));
    // The overlap is the author's own: no other node moved for it.
    expect(nodePositions()).toEqual({ ...before, "vendor:bank_v": dropped });
    const covering = overlappingPairs(nodePositions());
    expect(covering).toHaveLength(1);
    expect([...covering[0]].sort()).toEqual(["product:bank_v/bank_p", "vendor:bank_v"]);

    // The dragged node is taken away again: nothing else moved meanwhile.
    dragNode("vendor:bank_v", 0, -400);
    const away = { x: dropped.x, y: dropped.y - 400 };
    await waitFor(() => expect(nodePositions()["vendor:bank_v"]).toEqual(away));
    expect(nodePositions()).toEqual({ ...before, "vendor:bank_v": away });
    expect(overlappingPairs(nodePositions())).toEqual([]);
  });
});

// --------------------------------------------------------------------------
describe("a view the author switches to shows its nodes", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  const rect = (x: number, y: number, width: number, height: number): DOMRect =>
    ({
      x,
      y,
      width,
      height,
      left: x,
      top: y,
      right: x + width,
      bottom: y + height,
      toJSON: () => ({}),
    }) as DOMRect;

  /** jsdom measures nothing. The graph pane is given a frame, and every node
   *  one rectangle: inside the frame, or to the right of it while
   *  `where.outside` is set. */
  function measuredPane() {
    const where = { outside: false };
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (
      this: Element,
    ) {
      if (this.getAttribute("data-testid") === "graph-pane") return rect(0, 0, 800, 600);
      if (this.classList.contains("react-flow__node")) {
        return where.outside ? rect(900, 100, 220, 56) : rect(100, 100, 220, 56);
      }
      return rect(0, 0, 0, 0);
    });
    return where;
  }

  const POP_DIAGNOSTIC: Diagnostic = {
    code: "E_POP_COUNT_INVALID",
    message: "pop_count must be > 0",
    path: "world.pops[pop_main].pop_count",
    severity: "error",
    node_id: "pop:pop_main",
    section: "world",
  };

  /** The valid world with one pipeline profile, so both views can be opened.
   *  Every Confirm answers the next revision with one more vendor in the
   *  topology graph, as a kit does; the pipeline view stays as it is. */
  async function openTwoViews(diagnostics: Diagnostic[] = []) {
    const opened = captured.openValid().body;
    let state: SessionState = {
      ...opened,
      valid: diagnostics.length === 0,
      validation: {
        ...opened.validation,
        valid: diagnostics.length === 0,
        errors: diagnostics,
      },
      analysis: {
        ...opened.analysis,
        pipeline_views: [
          {
            profile_id: "profile_x",
            label: "profile_x",
            nodes: [{ id: "pv:profile_x:intent:Spend", kind: "pv_intent", label: "Spend", attrs: {} }],
            edges: [],
            summary: {},
          },
        ],
        // The aggregate scope shows the profile as one supernode.
        pipeline_aggregate: opened.analysis.pipeline_aggregate
          ? { ...opened.analysis.pipeline_aggregate, profiles: ["profile_x"] }
          : null,
      },
    };
    const ctx = await start({
      current: state,
      extra: (call) => {
        const path = call.path.split("?")[0];
        if (call.method === "POST" && /^\/session\/[^/]+\/apply$/.test(path)) {
          const graph = state.analysis.graph;
          state = {
            ...state,
            revision: state.revision + 1,
            dirty: true,
            undo_depth: state.undo_depth + 1,
            analysis: {
              ...state.analysis,
              graph: {
                ...graph,
                nodes: [
                  ...graph.nodes,
                  { id: `vendor:added_${state.revision + 1}`, kind: "vendor", label: "added", attrs: {} },
                ],
              },
            },
          };
          return ok(state);
        }
        if (call.method === "GET" && /^\/session\/[^/]+$/.test(path)) return ok(state);
        if (call.method === "GET" && /^\/session\/[^/]+\/operations$/.test(path)) {
          return captured.catalog();
        }
        if (call.method === "POST" && /^\/session\/[^/]+\/preview$/.test(path)) {
          return captured.previewVendor();
        }
        return undefined;
      },
    });
    await screen.findByTestId("session-status");
    await waitFor(() => expect(graphNodeIds()).toContain("pop:pop_main"));
    await waitFor(() => expect(ctx.service.callsTo("GET", "/operations")).toHaveLength(1));
    // The fits of opening a draft (80 ms and 600 ms after its layout) are over.
    await settle();
    return ctx;
  }

  /** Longer than the later of the two timers a fit waits for. */
  const settle = () => new Promise((done) => setTimeout(done, 800));

  async function toView(user: User, view: "topology" | "pipeline") {
    await user.click(screen.getByTestId(`btn-view-${view}`));
    expect(screen.getByTestId("wb-app")).toHaveAttribute("data-view-mode", view);
  }

  const turnWheel = () => {
    const flow = screen.getByTestId("graph-pane").querySelector(".react-flow__pane");
    if (!flow) throw new Error("the graph pane has no canvas");
    fireEvent.wheel(flow, { deltaY: -120 });
  };

  it("a kit confirmed in the Pipeline view: Topology is fitted when a node of it is outside the pane", async () => {
    const where = measuredPane();
    const { user } = await openTwoViews();
    await toView(user, "pipeline");
    await confirmABatch(user);
    await settle();
    // The topology view has a node the pane does not show.
    where.outside = true;
    const before = canvas.fits;
    await toView(user, "topology");
    await waitFor(() => expect(graphNodeIds()).toContain("vendor:added_1"));
    await waitFor(() => expect(canvas.fits).toBeGreaterThan(before), { timeout: 2000 });
  });

  it("a switch of pipeline scope fits the scope when a node of it is outside the pane", async () => {
    const where = measuredPane();
    const { user } = await openTwoViews();
    await toView(user, "pipeline");
    await settle();
    where.outside = true;
    const before = canvas.fits;
    await user.click(screen.getByTestId("pipeline-scope-profile_x"));
    await waitFor(() => expect(canvas.fits).toBeGreaterThan(before), { timeout: 2000 });
  });

  it("a view whose nodes are all in the pane is left as it is", async () => {
    measuredPane();
    const { user } = await openTwoViews();
    await toView(user, "pipeline");
    await confirmABatch(user);
    await settle();
    const before = canvas.fits;
    await toView(user, "topology");
    await settle();
    expect(canvas.fits).toBe(before);
  });

  it("a viewport the author set by hand in that view is not fitted, until the document changes", async () => {
    const where = measuredPane();
    const { user } = await openTwoViews();
    // The author zooms in Topology, looks at Pipeline, and comes back.
    turnWheel();
    await toView(user, "pipeline");
    await settle();
    where.outside = true;
    const before = canvas.fits;
    await toView(user, "topology");
    await settle();
    expect(canvas.fits).toBe(before);

    // A confirmed batch in the Pipeline view is a new document: the viewport
    // set before it was set for another graph.
    where.outside = false;
    await toView(user, "pipeline");
    await confirmABatch(user);
    await settle();
    where.outside = true;
    const afterConfirm = canvas.fits;
    await toView(user, "topology");
    await waitFor(() => expect(canvas.fits).toBeGreaterThan(afterConfirm), { timeout: 2000 });
  });

  it("a viewport set by hand in the other view does not stop the fit of this one", async () => {
    const where = measuredPane();
    const { user } = await openTwoViews();
    await toView(user, "pipeline");
    turnWheel();
    await settle();
    where.outside = true;
    const before = canvas.fits;
    await toView(user, "topology");
    await waitFor(() => expect(canvas.fits).toBeGreaterThan(before), { timeout: 2000 });
  });

  it("the author moves the viewport right after the switch: the fit that was waiting does not happen", async () => {
    const where = measuredPane();
    const { user } = await openTwoViews();
    await toView(user, "pipeline");
    await settle();
    where.outside = true;
    const before = canvas.fits;
    await toView(user, "topology");
    turnWheel();
    await settle();
    expect(canvas.fits).toBe(before);
  });

  it("a switch that comes with a node to show centres on that node and does not fit", async () => {
    const where = measuredPane();
    const { user } = await openTwoViews([POP_DIAGNOSTIC]);
    await toView(user, "pipeline");
    await settle();
    where.outside = true;
    const before = canvas.fits;
    const row = screen
      .getAllByTestId("diagnostic-row")
      .find((r) => r.getAttribute("data-code") === POP_DIAGNOSTIC.code)!;
    await user.click(row);
    expect(screen.getByTestId("wb-app")).toHaveAttribute("data-view-mode", "topology");
    await settle();
    expect(canvas.fits).toBe(before);
  });
});

// --------------------------------------------------------------------------
describe("stale-selection-after-delete-or-rename", () => {
  const OLD = "product:vendor_alpha/prod_prepaid_alpha";
  const NEW = "product:vendor_alpha/prod_alpha_renamed";

  /** The valid world at the next revision, with its graph changed. */
  function nextState(change: (graph: SessionState["analysis"]["graph"]) => void): SessionState {
    const state = captured.openValid().body;
    change(state.analysis.graph);
    return {
      ...state,
      revision: state.revision + 1,
      dirty: true,
      undo_depth: 1,
      applied_preview_id: PREVIEW_ID,
    };
  }
  const PREVIEW_ID = "prev_review_fix";

  function previewBody(extra: Partial<PreviewBody>): PreviewBody {
    return { ...captured.previewVendor().body, preview_id: PREVIEW_ID, ...extra };
  }

  function service(preview: PreviewBody, after: SessionState) {
    return openValidWorld({
      preview: () => ok(preview),
      extra: (call) => {
        if (call.method === "POST" && /^\/session\/[^/]+\/apply$/.test(call.path)) return ok(after);
        return undefined;
      },
    });
  }

  it("a confirmed rename of the selected node moves the selection to its new id", async () => {
    const after = nextState((graph) => {
      for (const n of graph.nodes) if (n.id === OLD) n.id = NEW;
      for (const e of graph.edges) {
        if (e.source === OLD) e.source = NEW;
        if (e.target === OLD) e.target = NEW;
      }
    });
    const preview = previewBody({
      graph_diff: {
        nodes_added: [NEW],
        nodes_removed: [OLD],
        nodes_changed: [],
        edges_added: [],
        edges_removed: [],
      },
      removed: [],
      rebound: [
        {
          path: "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]",
          from: "vendor_alpha/prod_prepaid_alpha",
          to: "vendor_alpha/prod_alpha_renamed",
          operation: "rename_product",
        },
      ],
    });
    const { service: svc, user } = await service(preview, after);
    await editMode(user);
    selectNode(OLD);
    await waitFor(() =>
      expect(screen.getByTestId("graph-selection-actions")).toHaveAttribute("data-node-id", OLD),
    );
    await waitFor(() => expect(inspectCalls(svc.calls)).toContain(OLD));
    const asked = svc.calls.length;

    await confirmABatch(user);
    await waitFor(() => expect(graphNodeIds()).toContain(NEW));
    expect(graphNodeIds()).not.toContain(OLD);
    // The renamed node is the selection: the graph actions and the details
    // pane are about it, and the node that is gone is never asked for.
    await waitFor(() =>
      expect(screen.getByTestId("graph-selection-actions")).toHaveAttribute("data-node-id", NEW),
    );
    const later = inspectCalls(svc.calls.slice(asked));
    expect(later).toContain(NEW);
    expect(later).not.toContain(OLD);
    expect(document.querySelector(`.react-flow__node[data-id="${NEW}"]`)).toHaveClass(
      "wb-node-focused",
    );
  });

  it("a confirmed delete of the selected node clears the selection", async () => {
    const after = nextState((graph) => {
      graph.nodes = graph.nodes.filter((n) => n.id !== OLD);
      graph.edges = graph.edges.filter((e) => e.source !== OLD && e.target !== OLD);
    });
    const preview = previewBody({
      graph_diff: {
        nodes_added: [],
        nodes_removed: [OLD],
        nodes_changed: [],
        edges_added: [],
        edges_removed: [],
      },
      removed: [{ kind: "product", id: "prod_prepaid_alpha", path: "world", why: "deleted" }],
      rebound: [],
    });
    const { service: svc, user } = await service(preview, after);
    await editMode(user);
    selectNode(OLD);
    await waitFor(() => expect(inspectCalls(svc.calls)).toContain(OLD));
    await user.click(screen.getByTestId("toggle-neighborhood"));
    expect(screen.getByTestId("focus-active-pill")).toHaveTextContent(OLD);
    const asked = svc.calls.length;

    await confirmABatch(user);
    await waitFor(() => expect(graphNodeIds()).not.toContain(OLD));
    // Nothing is selected: no pane, no focus pill and no request names the node.
    expect(screen.queryByTestId("focus-active-pill")).toBeNull();
    expect(screen.queryByTestId("graph-selection-actions")).toBeNull();
    expect(screen.queryByTestId("entity-fallback")).toBeNull();
    expect(inspectCalls(svc.calls.slice(asked))).toEqual([]);
  });

  it("an undo that removes the selected node clears the selection too", async () => {
    const { service: svc, user } = await openValidWorld({
      extra: (call) => {
        if (call.method === "POST" && /^\/session\/[^/]+\/undo$/.test(call.path)) {
          const state = captured.openValid().body;
          state.analysis.graph.nodes = state.analysis.graph.nodes.filter((n) => n.id !== OLD);
          state.analysis.graph.edges = state.analysis.graph.edges.filter(
            (e) => e.source !== OLD && e.target !== OLD,
          );
          return ok({ ...state, revision: 2, redo_depth: 1 });
        }
        if (call.method === "POST" && /^\/session\/[^/]+\/apply$/.test(call.path)) {
          return ok({ ...captured.openValid().body, revision: 1, dirty: true, undo_depth: 1 });
        }
        return undefined;
      },
    });
    await confirmABatch(user);
    selectNode(OLD);
    await waitFor(() => expect(inspectCalls(svc.calls)).toContain(OLD));
    const asked = svc.calls.length;
    await user.click(screen.getByTestId("btn-undo"));
    await waitFor(() => expect(graphNodeIds()).not.toContain(OLD));
    expect(inspectCalls(svc.calls.slice(asked))).toEqual([]);
  });

  describe("an undo or a redo of a rename", () => {
    const renameGraph = (state: SessionState): SessionState => {
      const graph = state.analysis.graph;
      for (const n of graph.nodes) if (n.id === OLD) n.id = NEW;
      for (const e of graph.edges) {
        if (e.source === OLD) e.source = NEW;
        if (e.target === OLD) e.target = NEW;
      }
      return state;
    };
    const RENAME = previewBody({
      graph_diff: {
        nodes_added: [NEW],
        nodes_removed: [OLD],
        nodes_changed: [],
        edges_added: [],
        edges_removed: [],
      },
      removed: [],
      rebound: [
        {
          path: "world.pops[pop_main].product_links[vendor_alpha/prod_prepaid_alpha]",
          from: "vendor_alpha/prod_prepaid_alpha",
          to: "vendor_alpha/prod_alpha_renamed",
          operation: "rename_product",
        },
      ],
    });

    /** The rename is confirmed at revision 1. An undo answers the next
     *  revision with the old id again, a redo the next with the new one, as
     *  the service counts them. `elsewhere.state`, once set, is what a refresh
     *  answers: the draft as another party left it. */
    function renameService(elsewhere: { state: SessionState | null } = { state: null }) {
      let revision = 0;
      const next = (renamed: boolean, extra: Partial<SessionState>) => {
        const state = captured.openValid().body;
        revision = (elsewhere.state?.revision ?? revision) + 1;
        return { ...(renamed ? renameGraph(state) : state), revision, dirty: true, ...extra };
      };
      return openValidWorld({
        preview: () => ok(RENAME),
        extra: (call) => {
          const path = call.path.split("?")[0];
          const to = (end: string) => call.method === "POST" && path.endsWith(end);
          if (to("/apply")) {
            return ok(next(true, { undo_depth: 1, applied_preview_id: PREVIEW_ID }));
          }
          if (to("/undo")) return ok(next(false, { undo_depth: 0, redo_depth: 1 }));
          if (to("/redo")) return ok(next(true, { undo_depth: 1, redo_depth: 0 }));
          if (elsewhere.state && call.method === "GET" && /^\/session\/[^/]+$/.test(path)) {
            return ok(elsewhere.state);
          }
          return undefined;
        },
      });
    }

    const selected = () => screen.getByTestId("graph-selection-actions").getAttribute("data-node-id");

    async function confirmTheRename(user: User, calls: RecordedCall[]) {
      await editMode(user);
      selectNode(OLD);
      await waitFor(() => expect(inspectCalls(calls)).toContain(OLD));
      await confirmABatch(user);
      await waitFor(() => expect(selected()).toBe(NEW));
    }

    it("the selection follows the node back to its old id, and forward again", async () => {
      const { service: svc, user } = await renameService();
      await confirmTheRename(user, svc.calls);

      let asked = svc.calls.length;
      await user.click(screen.getByTestId("btn-undo"));
      await waitFor(() => expect(graphNodeIds()).toContain(OLD));
      expect(graphNodeIds()).not.toContain(NEW);
      await waitFor(() => expect(selected()).toBe(OLD));
      expect(document.querySelector(`.react-flow__node[data-id="${OLD}"]`)).toHaveClass(
        "wb-node-focused",
      );
      // The pane is about the node under its old id; the id that is gone is
      // not asked for.
      await waitFor(() => expect(inspectCalls(svc.calls.slice(asked))).toContain(OLD));
      expect(inspectCalls(svc.calls.slice(asked))).not.toContain(NEW);

      asked = svc.calls.length;
      await user.click(screen.getByTestId("btn-redo"));
      await waitFor(() => expect(graphNodeIds()).toContain(NEW));
      await waitFor(() => expect(selected()).toBe(NEW));
      await waitFor(() => expect(inspectCalls(svc.calls.slice(asked))).toContain(NEW));
      expect(inspectCalls(svc.calls.slice(asked))).not.toContain(OLD);

      // And back once more: the page still knows what the undo takes back.
      await user.click(screen.getByTestId("btn-undo"));
      await waitFor(() => expect(selected()).toBe(OLD));
    });

    it("a selection of another node is left alone", async () => {
      const { service: svc, user } = await renameService();
      await confirmTheRename(user, svc.calls);
      selectNode("vendor:vendor_alpha");
      await waitFor(() => expect(selected()).toBe("vendor:vendor_alpha"));
      await user.click(screen.getByTestId("btn-undo"));
      await waitFor(() => expect(graphNodeIds()).toContain(OLD));
      await waitFor(() => expect(screen.getByTestId("session-revision")).toHaveTextContent("rev 2"));
      await waitFor(() => expect(screen.getByTestId("btn-redo")).toBeEnabled());
      expect(selected()).toBe("vendor:vendor_alpha");
    });

    it("an undo of a batch the page does not know is not guessed at: the selection is cleared", async () => {
      // Another party changed the draft after the rename: the page reads
      // revision 7, and the undo that follows takes back a batch the page
      // never saw (here it happens to bring the old id back).
      const elsewhere: { state: SessionState | null } = { state: null };
      const { service: svc, user } = await renameService(elsewhere);
      await confirmTheRename(user, svc.calls);
      elsewhere.state = {
        ...renameGraph(captured.openValid().body),
        revision: 7,
        dirty: true,
        undo_depth: 2,
      };
      await user.click(screen.getByTestId("btn-refresh-session"));
      await waitFor(() => expect(screen.getByTestId("session-revision")).toHaveTextContent("rev 7"));
      expect(selected()).toBe(NEW);

      const asked = svc.calls.length;
      await user.click(screen.getByTestId("btn-undo"));
      await waitFor(() => expect(graphNodeIds()).toContain(OLD));
      await waitFor(() => expect(screen.queryByTestId("graph-selection-actions")).toBeNull());
      expect(inspectCalls(svc.calls.slice(asked))).toEqual([]);
    });
  });

  describe("renamedNodeId", () => {
    const diff = (removed: string[], added: string[]) => ({
      nodes_added: added,
      nodes_removed: removed,
      nodes_changed: [],
      edges_added: [],
      edges_removed: [],
    });
    const rebound = (from: string, to: string) => ({ path: "p", from, to });

    it("follows a renamed product by the rebound list", () => {
      const applied = {
        graph_diff: diff([OLD], [NEW]),
        removed: [],
        rebound: [rebound("vendor_alpha/prod_prepaid_alpha", "vendor_alpha/prod_alpha_renamed")],
      };
      expect(renamedNodeId(OLD, applied, new Set([NEW]))).toBe(NEW);
    });

    it("follows a product of a renamed vendor among several added products", () => {
      const applied = {
        graph_diff: diff(
          ["vendor:v_old", "product:v_old/p1", "product:v_old/p2"],
          ["vendor:v_new", "product:v_new/p1", "product:v_new/p2"],
        ),
        removed: [],
        rebound: [rebound("v_old", "v_new")],
      };
      const present = new Set(applied.graph_diff.nodes_added);
      expect(renamedNodeId("product:v_old/p2", applied, present)).toBe("product:v_new/p2");
      expect(renamedNodeId("vendor:v_old", applied, present)).toBe("vendor:v_new");
    });

    it("follows an unreferenced rename: one node of the kind replaced by one, nothing removed", () => {
      const applied = { graph_diff: diff(["pop:a"], ["pop:b"]), removed: [], rebound: [] };
      expect(renamedNodeId("pop:a", applied, new Set(["pop:b"]))).toBe("pop:b");
    });

    it("does not follow a delete, nor a node the batch did not remove", () => {
      const deleted = {
        graph_diff: diff(["pop:a"], ["pop:b"]),
        removed: [{ kind: "pop", id: "a", path: "world.pops[a]", why: "deleted" }],
        rebound: [],
      };
      expect(renamedNodeId("pop:a", deleted, new Set(["pop:b"]))).toBeNull();
      const other = { graph_diff: diff(["pop:x"], ["pop:y"]), removed: [], rebound: [] };
      expect(renamedNodeId("pop:a", other, new Set(["pop:y"]))).toBeNull();
    });

    describe("nodeIdBeforeRename: the same batch, taken back", () => {
      it("is the inverse of renamedNodeId for every node a rename moved", () => {
        const applied = {
          graph_diff: diff(
            ["vendor:v_old", "product:v_old/p1", "product:v_old/p2"],
            ["vendor:v_new", "product:v_new/p1", "product:v_new/p2"],
          ),
          removed: [],
          rebound: [rebound("v_old", "v_new")],
        };
        const after = new Set(applied.graph_diff.nodes_added);
        const before = new Set(applied.graph_diff.nodes_removed);
        for (const old of before) {
          const renamed = renamedNodeId(old, applied, after)!;
          expect(nodeIdBeforeRename(renamed, applied, before)).toBe(old);
        }
        const unreferenced = { graph_diff: diff(["pop:a"], ["pop:b"]), removed: [], rebound: [] };
        expect(nodeIdBeforeRename("pop:b", unreferenced, new Set(["pop:a"]))).toBe("pop:a");
      });

      it("does not follow a node the batch did not add, a delete, or an old id that is not back", () => {
        const applied = {
          graph_diff: diff([OLD], [NEW]),
          removed: [],
          rebound: [rebound("vendor_alpha/prod_prepaid_alpha", "vendor_alpha/prod_alpha_renamed")],
        };
        expect(nodeIdBeforeRename("pop:pop_main", applied, new Set([OLD]))).toBeNull();
        expect(nodeIdBeforeRename(NEW, applied, new Set(["pop:pop_main"]))).toBeNull();
        const replaced = {
          graph_diff: diff(["pop:a"], ["pop:b"]),
          removed: [{ kind: "pop", id: "a", path: "world.pops[a]", why: "deleted" }],
          rebound: [],
        };
        expect(nodeIdBeforeRename("pop:b", replaced, new Set(["pop:a"]))).toBeNull();
        // Two nodes of the kind added and nothing rebound: which one is not said.
        const two = { graph_diff: diff(["pop:a"], ["pop:b", "pop:c"]), removed: [], rebound: [] };
        expect(nodeIdBeforeRename("pop:b", two, new Set(["pop:a"]))).toBeNull();
      });
    });
  });
});

// --------------------------------------------------------------------------
describe("viewer-badge-stale-after-text-edit", () => {
  const VALID_TEXT = "config_version: v0\n# a text the service calls valid\n";

  function viewerService() {
    const valid = captured.openValid().body;
    return start({
      extra: (call) => {
        if (call.method !== "POST") return undefined;
        if (call.path === "/analyze") return ok(valid.analysis);
        if (call.path === "/validate") return ok(valid.validation);
        return undefined;
      },
    });
  }

  it("with no session, editing the YAML text returns the badge to 'no run'", async () => {
    const { user } = await viewerService();
    const pane = screen.getByTestId("yaml-input");
    const badge = () => screen.getByTestId("valid-badge");
    expect(badge()).toHaveAttribute("data-valid", "unknown");

    fireEvent.change(pane, { target: { value: VALID_TEXT } });
    await user.click(screen.getByTestId("btn-validate"));
    await waitFor(() => expect(badge()).toHaveAttribute("data-valid", "true"));
    expect(badge()).toHaveTextContent("VALID");

    // POST /validate has not seen this text.
    fireEvent.change(pane, { target: { value: VALID_TEXT.replace("v0", "v9") } });
    expect(badge()).toHaveAttribute("data-valid", "unknown");
    expect(badge()).toHaveTextContent("no run");
    // The graph of the last run is still there to look at.
    expect(graphNodeIds().length).toBeGreaterThan(0);

    // The validated text again: the verdict is about this text.
    fireEvent.change(pane, { target: { value: VALID_TEXT } });
    expect(badge()).toHaveAttribute("data-valid", "true");

    // And a run on the edited text gives it a verdict of its own.
    fireEvent.change(pane, { target: { value: VALID_TEXT.replace("v0", "v9") } });
    await user.click(screen.getByTestId("btn-validate"));
    await waitFor(() => expect(badge()).toHaveAttribute("data-valid", "true"));
  });
});

// --------------------------------------------------------------------------
describe("diagnostic-field-not-opened-for-schema-errors (UI side)", () => {
  const FIELD = "world.pops[pop_main].pop_count";
  const LOADER_PATH = "world.pops.0.pop_count";

  /** The loader's index-path error as the session state carries it once the
   *  service resolves the index: the node, the view and the field path. */
  function stateWith(diag: Diagnostic & { field_path?: string | null }): SessionState {
    const state = captured.openValid().body;
    return {
      ...state,
      valid: false,
      validation: { ...state.validation, valid: false, errors: [diag] },
      // One pipeline profile, so the Pipeline view can be opened.
      analysis: {
        ...state.analysis,
        pipeline_views: [
          {
            profile_id: "profile_x",
            label: "profile_x",
            nodes: [{ id: "pv:profile_x:intent:Spend", kind: "pv_intent", label: "Spend", attrs: {} }],
            edges: [],
            summary: {},
          },
        ],
      },
    };
  }

  /** The Pop's labeled fields, each with its document path, as the service
   *  writes them (`world.pops[<pop_id>].<key>`). */
  function popWithPaths() {
    const payload = contract(popPayload);
    for (const f of payload.sections[0].fields) f.path = `world.pops[pop_main].${f.key}`;
    return payload;
  }

  async function openWith(diag: Diagnostic & { field_path?: string | null }) {
    const state = stateWith(diag);
    const ctx = await start({
      current: state,
      extra: (call) => {
        const [path, query = ""] = call.path.split("?");
        if (call.method === "GET" && /^\/session\/[^/]+\/inspect$/.test(path)) {
          const nodeId = new URLSearchParams(query).get("node_id");
          if (nodeId === "pop:pop_main") return ok(popWithPaths());
          return { status: 404, body: { ok: false, reason: "node_not_found", message: "no node" } };
        }
        if (call.method === "GET" && /^\/session\/[^/]+$/.test(path)) return ok(state);
        return undefined;
      },
    });
    await screen.findByTestId("session-status");
    await waitFor(() => expect(graphNodeIds()).toContain("pop:pop_main"));
    return ctx;
  }

  const row = () =>
    screen.getAllByTestId("diagnostic-row").find((r) => r.getAttribute("data-code") === "E_POP_COUNT_INVALID")!;

  it("in Edit a click selects the diagnostic's node and opens the field its field_path names", async () => {
    const { user } = await openWith({
      code: "E_POP_COUNT_INVALID",
      message: "pop_count must be > 0",
      path: LOADER_PATH,
      severity: "error",
      node_id: "pop:pop_main",
      graph_view: "topology",
      section: "world",
      field_path: FIELD,
    });
    await editMode(user);
    expect(row()).toHaveAttribute("data-has-target", "true");
    await user.click(row());

    const slot = screen.getByTestId("slot-entity");
    expect(slot).toHaveAttribute("data-focus-node-id", "pop:pop_main");
    // The field path, not the loader's index path, is the field to open.
    expect(slot).toHaveAttribute("data-focus-path", FIELD);
    expect(slot).toHaveAttribute("data-focus-code", "E_POP_COUNT_INVALID");
    expect(screen.queryByTestId("diagnostic-no-target-fallback")).toBeNull();
    expect(document.querySelector('.react-flow__node[data-id="pop:pop_main"]')).toHaveClass(
      "wb-node-focused",
    );
    // The pane's field with that data-path is the one marked.
    await waitFor(() => {
      const marked = slot.querySelectorAll('[data-field-focused="true"]');
      expect(marked).toHaveLength(1);
      expect(marked[0]).toHaveAttribute("data-path", FIELD);
    });
  });

  it("from the Pipeline view the click shows the topology node it names", async () => {
    const { user } = await openWith({
      code: "E_POP_COUNT_INVALID",
      message: "pop_count must be > 0",
      path: LOADER_PATH,
      severity: "error",
      node_id: "pop:pop_main",
      section: "world",
      field_path: FIELD,
    });
    await editMode(user);
    // No graph_view on the diagnostic, and the page is not in topology.
    await user.click(screen.getByTestId("btn-view-pipeline"));
    expect(screen.getByTestId("wb-app")).toHaveAttribute("data-view-mode", "pipeline");
    await user.click(row());
    expect(screen.getByTestId("wb-app")).toHaveAttribute("data-view-mode", "topology");
    expect(screen.getByTestId("slot-entity")).toHaveAttribute("data-focus-path", FIELD);
  });

  it("a diagnostic without a field_path names its field by path", async () => {
    const { user } = await openWith({
      code: "E_POP_COUNT_INVALID",
      message: "pop_count must be > 0",
      path: FIELD,
      severity: "error",
      node_id: "pop:pop_main",
      graph_view: "topology",
      section: "world",
    });
    await editMode(user);
    await user.click(row());
    expect(screen.getByTestId("slot-entity")).toHaveAttribute("data-focus-path", FIELD);
  });
});

// --------------------------------------------------------------------------
describe("pipeline-scope-strip-overflows-1280", () => {
  it("the scope strip wraps and may shrink, so no scope button is pushed out of the window", () => {
    const css = readFileSync(resolve(__dirname, "..", "styles.css"), "utf8");
    const rule = /\.wb-scope-control\s*\{([^}]*)\}/.exec(css);
    expect(rule).not.toBeNull();
    const body = rule![1];
    expect(body).toMatch(/flex-wrap:\s*wrap/);
    expect(body).toMatch(/max-width:\s*100%/);
    expect(body).toMatch(/min-width:\s*0/);
  });
});

// --------------------------------------------------------------------------
describe("batch tray", () => {
  /** `delete_product` of a vendor's last product, as the service refuses it. */
  const REFUSAL: RefusalBody = {
    ok: false,
    reason: "operation_refused",
    message: "delete_product: the last product of the vendor",
    refusal: {
      reason: "would_leave_vendor_without_product",
      message: "delete_product: the last product of the vendor",
      operation: "delete_product",
      index: 0,
      from_kit: null,
      details: {
        vendor_id: "vendor_alpha",
        product_id: "prod_prepaid_alpha",
        companion: "create_product | delete_vendor",
        expected: { vendor_id: "vendor_alpha", not_an_argument: 1 },
        codes: ["E_WORLD_MISSING_VENDOR"],
      },
    },
  };

  /** Confirm answers the next revision of the same session. */
  function sameSessionApply(): FakeServiceOptions["extra"] {
    let revision = 0;
    return (call) => {
      if (call.method !== "POST" || !/^\/session\/[^/]+\/apply$/.test(call.path)) return undefined;
      revision += 1;
      return ok({ ...captured.openValid().body, revision, dirty: true, undo_depth: revision });
    };
  }

  function trayService() {
    return openValidWorld({
      preview: (operations) =>
        operations.length === 1 && operations[0].op === "delete_product"
          ? { status: 422, body: REFUSAL }
          : ok({ ...captured.previewVendor().body, operations }),
      extra: sameSessionApply(),
    });
  }

  const trayOps = () =>
    screen.queryAllByTestId("batch-item").map((item) => item.getAttribute("data-op"));

  async function queue(user: User, op: string, fill: () => Promise<void>) {
    await openOperationForm(user, op);
    await fill();
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    await waitFor(() => expect(screen.queryByTestId("operation-form-dialog")).toBeNull());
  }

  it("Add to batch queues operations; Preview batch previews them as one batch, in order", async () => {
    const { service, user } = await trayService();
    await editMode(user);
    expect(screen.queryByTestId("batch-tray")).toBeNull();

    await queue(user, "set_scenario", async () => {
      await user.type(screen.getByTestId("arg-market_id"), "market_a");
    });
    await queue(user, "create_profile", async () => {
      await user.type(screen.getByTestId("arg-pipeline_profile_id"), "profile_x");
    });
    // Nothing was previewed or applied by queueing.
    expect(service.callsTo("POST", "/preview")).toHaveLength(0);
    expect(trayOps()).toEqual(["set_scenario", "create_profile"]);
    expect(screen.getByTestId("batch-preview")).toHaveTextContent("Preview batch (2)");

    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("preview-dialog");
    const sent = service.callsTo("POST", "/preview");
    expect(sent).toHaveLength(1);
    expect(sent[0].body.operations).toEqual([
      { op: "set_scenario", args: { market_id: "market_a" } },
      { op: "create_profile", args: { pipeline_profile_id: "profile_x" } },
    ]);

    // Cancel keeps the tray.
    await user.click(screen.getByTestId("preview-cancel"));
    expect(trayOps()).toEqual(["set_scenario", "create_profile"]);

    // Confirm empties it.
    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("preview-dialog");
    await user.click(screen.getByTestId("preview-confirm"));
    await waitFor(() => expect(screen.queryByTestId("preview-dialog")).toBeNull());
    expect(service.callsTo("POST", "/apply")).toHaveLength(1);
    expect(screen.queryByTestId("batch-tray")).toBeNull();
  });

  it("an operation can be removed, and Clear empties the tray", async () => {
    const { user } = await trayService();
    await queue(user, "set_scenario", async () => {});
    await queue(user, "set_money", async () => {});
    await queue(user, "set_control_defaults", async () => {});
    const items = screen.getAllByTestId("batch-item");
    await user.click(within(items[1]).getByTestId("batch-item-remove"));
    expect(trayOps()).toEqual(["set_scenario", "set_control_defaults"]);
    expect(screen.getByTestId("batch-preview")).toHaveTextContent("Preview batch (2)");
    await user.click(screen.getByTestId("batch-clear"));
    expect(screen.queryByTestId("batch-tray")).toBeNull();
  });

  it("a single previewed operation is confirmed without touching a queued batch", async () => {
    const { user } = await trayService();
    await queue(user, "set_money", async () => {});
    await confirmABatch(user);
    expect(trayOps()).toEqual(["set_money"]);
  });

  it("a refusal that names a companion offers it: the refused operation is queued and the companion's form opens", async () => {
    const { service, user } = await trayService();
    await openOperationForm(user, "delete_product");
    await user.type(screen.getByTestId("arg-product_id"), "prod_prepaid_alpha");
    await user.click(screen.getByTestId("operation-form-submit"));
    await screen.findByTestId("preview-refusal");
    expect(screen.getByTestId("refusal-companion")).toHaveTextContent("create_product | delete_vendor");

    const offers = screen.getAllByTestId("refusal-add-companion");
    expect(offers.map((b) => b.getAttribute("data-op"))).toEqual(["create_product", "delete_vendor"]);
    expect(offers[0]).toHaveTextContent("Add create_product to this batch");
    await user.click(offers[0]);

    // The refusal is closed, the refused operation waits in the tray, and
    // the companion's form is open on what the refusal said it must write.
    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    expect(trayOps()).toEqual(["delete_product"]);
    const form = await screen.findByTestId("operation-form");
    expect(form).toHaveAttribute("data-op", "create_product");
    expect(screen.getByTestId("arg-vendor_id")).toHaveValue("vendor_alpha");

    await user.type(screen.getByTestId("arg-product_id"), "prod_next");
    await user.type(screen.getByTestId("arg-product_label"), "Next");
    await user.selectOptions(
      screen.getByTestId("arg-product_class"),
      within(screen.getByTestId("arg-product_class")).getByText("GenericProduct"),
    );
    await user.click(screen.getByTestId("operation-form-add-to-batch"));
    expect(trayOps()).toEqual(["delete_product", "create_product"]);

    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("preview-status");
    const sent = service.callsTo("POST", "/preview");
    expect(sent[sent.length - 1].body.operations.map((o: { op: string }) => o.op)).toEqual([
      "delete_product",
      "create_product",
    ]);
  });

  it("a refused batch of the tray keeps the tray, and its companion is added without queueing the batch twice", async () => {
    const { user } = await openValidWorld({
      preview: () => ({ status: 422, body: REFUSAL }),
    });
    await queue(user, "delete_product", async () => {
      await user.type(screen.getByTestId("arg-product_id"), "prod_prepaid_alpha");
    });
    await user.click(screen.getByTestId("batch-preview"));
    await screen.findByTestId("preview-refusal");
    await user.click(screen.getAllByTestId("refusal-add-companion")[0]);
    expect(trayOps()).toEqual(["delete_product"]);
    expect(await screen.findByTestId("operation-form")).toHaveAttribute("data-op", "create_product");
  });

  it("the tray is shown in Edit only, and a closed draft takes its batch with it", async () => {
    const { user } = await trayService();
    await queue(user, "set_money", async () => {});
    await user.click(screen.getByTestId("mode-inspect"));
    expect(screen.queryByTestId("batch-tray")).toBeNull();
    await user.click(screen.getByTestId("mode-edit"));
    expect(trayOps()).toEqual(["set_money"]);

    await user.click(screen.getByTestId("btn-close-session"));
    await screen.findByTestId("session-none");
    fireEvent.change(screen.getByTestId("yaml-input"), { target: { value: "config_version: v0\n" } });
    await user.click(screen.getByTestId("btn-open-text"));
    await screen.findByTestId("session-status");
    await editMode(user);
    expect(screen.queryByTestId("batch-tray")).toBeNull();
  });
});

// --------------------------------------------------------------------------
describe("page-hangs-after-a-closed-session (layout loop with no document)", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  /** As in a browser: the page runs the asynchronous layout pass. */
  function liveLayoutPass() {
    vi.stubEnv("VITEST", "");
    vi.stubEnv("NODE_ENV", "development");
    layoutPass.calls = 0;
  }

  const pause = (ms: number) => new Promise((done) => setTimeout(done, ms));

  /** The layout passes the page asks for while nothing happens for `ms`. A
   *  loop that ran into the cap in the meantime is a failure of its own. */
  async function passesWhileIdle(ms = 150) {
    await pause(ms);
    const before = layoutPass.calls;
    await pause(ms);
    expect(layoutPass.calls).toBeLessThan(layoutPass.cap);
    return layoutPass.calls - before;
  }

  /** The valid world with one pipeline profile, open as the session. */
  function worldWithAPipeline(): SessionState {
    const opened = captured.openValid().body;
    return {
      ...opened,
      analysis: {
        ...opened.analysis,
        pipeline_views: [
          {
            profile_id: "profile_x",
            label: "profile_x",
            nodes: [{ id: "pv:profile_x:intent:Spend", kind: "pv_intent", label: "Spend", attrs: {} }],
            edges: [],
            summary: {},
          },
        ],
        pipeline_aggregate: opened.analysis.pipeline_aggregate
          ? { ...opened.analysis.pipeline_aggregate, profiles: ["profile_x"] }
          : null,
      },
    };
  }

  it("with no document the page lays nothing out again while it is idle", async () => {
    liveLayoutPass();
    await start();
    expect(await passesWhileIdle()).toBe(0);
    expect(layoutPass.calls).toBeLessThan(layoutPass.cap);
  });

  it("Pipeline view, close the session, type in the YAML pane: no layout loop", async () => {
    liveLayoutPass();
    const state = worldWithAPipeline();
    const { user } = await start({
      current: state,
      extra: (call) => {
        const path = call.path.split("?")[0];
        if (call.method === "GET" && /^\/session\/[^/]+$/.test(path)) return ok(state);
        if (call.method === "GET" && /^\/session\/[^/]+\/operations$/.test(path)) {
          return captured.catalog();
        }
        if (call.method === "POST" && /^\/session\/[^/]+\/close$/.test(path)) {
          return ok({ ok: true, session_id: state.session_id, closed: true, saved: null });
        }
        return undefined;
      },
    });
    await screen.findByTestId("session-status");
    await waitFor(() => expect(graphNodeIds()).toContain("pop:pop_main"));
    await user.click(screen.getByTestId("btn-view-pipeline"));
    await waitFor(() => expect(graphNodeIds()).toEqual(["pv_super:profile_x"]));
    // An open document is laid out once per change, not in a loop.
    expect(await passesWhileIdle()).toBe(0);

    await user.click(screen.getByTestId("btn-close-session"));
    await screen.findByTestId("session-none");
    // The closed session left the Pipeline view open on no document.
    expect(screen.getByTestId("wb-app")).toHaveAttribute("data-view-mode", "pipeline");
    expect(graphNodeIds()).toEqual([]);
    expect(await passesWhileIdle()).toBe(0);

    // One character in the YAML pane changes no graph: nothing is laid out.
    const before = layoutPass.calls;
    await user.type(screen.getByTestId("yaml-input"), "x");
    await pause(150);
    expect(layoutPass.calls - before).toBe(0);
    expect(layoutPass.calls).toBeLessThan(layoutPass.cap);
    expect((screen.getByTestId("yaml-input") as HTMLTextAreaElement).value).toMatch(/x$/);
  });

  it("the viewer path: Analyze, Pipeline view, then an edit of the text lays nothing out", async () => {
    liveLayoutPass();
    const state = worldWithAPipeline();
    const { user } = await start({
      extra: (call) =>
        call.method === "POST" && call.path === "/analyze" ? ok(state.analysis) : undefined,
    });
    fireEvent.change(screen.getByTestId("yaml-input"), {
      target: { value: "config_version: v0\n" },
    });
    await user.click(screen.getByTestId("btn-analyze"));
    await waitFor(() => expect(graphNodeIds()).toContain("pop:pop_main"));
    await user.click(screen.getByTestId("btn-view-pipeline"));
    await waitFor(() => expect(graphNodeIds()).toEqual(["pv_super:profile_x"]));
    expect(await passesWhileIdle()).toBe(0);

    const before = layoutPass.calls;
    await user.type(screen.getByTestId("yaml-input"), "x");
    await pause(150);
    expect(layoutPass.calls - before).toBe(0);
    expect(graphNodeIds()).toEqual(["pv_super:profile_x"]);
  });
});

// --------------------------------------------------------------------------
describe("the view is fitted when the whole graph is replaced", () => {
  /** Longer than the later of the two timers a fit waits for. */
  const settle = () => new Promise((done) => setTimeout(done, 800));

  const stage = (profile: string, name: string): AnalyzeNode => ({
    id: `pv:${profile}:intent:${name}`,
    kind: "pv_intent",
    label: name,
    attrs: {},
  });

  /** The valid world with two pipeline profiles of two stage nodes each. */
  function worldWithTwoProfiles(): SessionState {
    const opened = captured.openValid().body;
    const profiles = ["profile_x", "profile_y"];
    return {
      ...opened,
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

  function sessionService(state: SessionState) {
    return start({
      current: state,
      extra: (call) => {
        const path = call.path.split("?")[0];
        if (call.method === "GET" && /^\/session\/[^/]+$/.test(path)) return ok(state);
        if (call.method === "GET" && /^\/session\/[^/]+\/operations$/.test(path)) {
          return captured.catalog();
        }
        if (call.method === "POST" && /^\/session\/[^/]+\/close$/.test(path)) {
          return ok({ ok: true, session_id: state.session_id, closed: true, saved: null });
        }
        // Every answer of the service is a report of its own.
        if (call.method === "POST" && path === "/analyze") {
          return ok(JSON.parse(JSON.stringify(state.analysis)));
        }
        return undefined;
      },
    });
  }

  it("Analyze with no session open fits the view, also right after a session was closed", async () => {
    const state = worldWithTwoProfiles();
    const { user } = await sessionService(state);
    await screen.findByTestId("session-status");
    await waitFor(() => expect(graphNodeIds()).toContain("pop:pop_main"));
    await settle();

    await user.click(screen.getByTestId("btn-close-session"));
    await screen.findByTestId("session-none");
    await waitFor(() => expect(graphNodeIds()).toEqual([]));
    await settle();
    const closed = canvas.fits;

    // The closed draft's text is still in the pane: the viewer analyzes it.
    await user.click(screen.getByTestId("btn-analyze"));
    await waitFor(() => expect(graphNodeIds()).toContain("pop:pop_main"));
    await settle();
    // Once the nodes are drawn, and once more after it.
    expect(canvas.fits - closed).toBe(2);

    // Every later analysis of the viewer is a new graph too.
    const first = canvas.fits;
    await user.click(screen.getByTestId("btn-analyze"));
    await settle();
    expect(canvas.fits - first).toBe(2);
  });

  it("Analyze while a session is open changes nothing of the session's view", async () => {
    const state = worldWithTwoProfiles();
    const { service, user } = await sessionService(state);
    await screen.findByTestId("session-status");
    await waitFor(() => expect(graphNodeIds()).toContain("pop:pop_main"));
    await settle();
    const before = canvas.fits;
    await user.click(screen.getByTestId("btn-analyze"));
    await waitFor(() => expect(service.callsTo("POST", "/analyze")).toHaveLength(1));
    await settle();
    expect(canvas.fits).toBe(before);
  });

  it("Expand all and Collapse all fit the aggregate Pipeline view", async () => {
    const state = worldWithTwoProfiles();
    const { user } = await sessionService(state);
    await screen.findByTestId("session-status");
    await waitFor(() => expect(graphNodeIds()).toContain("pop:pop_main"));
    await user.click(screen.getByTestId("btn-view-pipeline"));
    await waitFor(() =>
      expect(graphNodeIds()).toEqual(["pv_super:profile_x", "pv_super:profile_y"]),
    );
    await settle();

    const collapsed = canvas.fits;
    await user.click(screen.getByTestId("btn-expand-all"));
    await waitFor(() => expect(graphNodeIds()).toHaveLength(4));
    await settle();
    expect(canvas.fits - collapsed).toBe(2);

    const expanded = canvas.fits;
    await user.click(screen.getByTestId("btn-collapse-all"));
    await waitFor(() => expect(graphNodeIds()).toHaveLength(2));
    await settle();
    expect(canvas.fits - expanded).toBe(2);
  });
});
