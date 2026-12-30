/* Review finding graph-nodes-stack-after-confirm (spec 97 criterion 5; spec 74
 * §Visualization, §Mental-map continuity).
 *
 * After a confirmed batch the page lays the new graph out again and hands the
 * layout the positions it already shows (`hintPositions`). The nodes the batch
 * added are not among them. They used to take the positions of a fresh layout
 * as they stood, although the cached nodes sit where an EARLIER layout put
 * them: a new node landed exactly on a cached one. Here the page's sequence is
 * replayed at the layout level: lay out, cache, lay out the next revision.
 *
 * The three graphs are the topology graphs the service answers after
 * kit_custodian_bank, kit_funding_rail and kit_prepaid_issuer on a new world
 * (the reviewer's reproduction).
 */

import { describe, expect, it } from "vitest";

import { layoutGraph, placeAmongAnchored, prunePositions, type Flavor } from "../lib/layout";
import type { AnalyzeEdge, AnalyzeNode, EdgeKind, NodeKind } from "../lib/types";

const NODE_WIDTH = 220;
const NODE_HEIGHT = 56;

type Position = { x: number; y: number };
type Cache = Record<string, Position>;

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

// The graphs as the service answers them, node and edge order included (the
// order decides where a layout puts a rank's nodes).
const BANK_PROFILE = "pipeline_profile:bank_profile";
const RAIL_PROFILE = "pipeline_profile:rail_profile";
const ISS_PROFILE = "pipeline_profile:iss_profile";
const BANK_V = "vendor:bank_v";
const BANK_P = "product:bank_v/bank_p";
const RAIL_V = "vendor:rail_v";
const RAIL_P = "product:rail_v/rail_p";
const ISS_V = "vendor:iss_v";
const CARD = "product:iss_v/card_p";

const owns = (vendor: string, product: string, profile: string) => [
  edge(vendor, product, "owns"),
  edge(product, profile, "binds_profile"),
];
const ownRoles = (vendor: string, product: string) => [
  edge(product, vendor, "role_binding"),
  edge(product, product, "role_binding"),
];

const BANK_NODES = [BANK_PROFILE, BANK_V, BANK_P];
const RAIL_NODES = [RAIL_PROFILE, RAIL_V, RAIL_P];
const ISSUER_NODES = [ISS_PROFILE, ISS_V, CARD];

const REVISIONS: { nodes: AnalyzeNode[]; edges: AnalyzeEdge[] }[] = [
  {
    // after kit_custodian_bank
    nodes: [BANK_PROFILE, BANK_V, BANK_P].map(node),
    edges: [...owns(BANK_V, BANK_P, BANK_PROFILE), ...ownRoles(BANK_V, BANK_P)],
  },
  {
    // after kit_funding_rail
    nodes: [BANK_PROFILE, RAIL_PROFILE, BANK_V, BANK_P, RAIL_V, RAIL_P].map(node),
    edges: [
      ...owns(BANK_V, BANK_P, BANK_PROFILE),
      ...owns(RAIL_V, RAIL_P, RAIL_PROFILE),
      ...ownRoles(BANK_V, BANK_P),
      ...ownRoles(RAIL_V, RAIL_P),
    ],
  },
  {
    // after kit_prepaid_issuer
    nodes: [
      BANK_PROFILE,
      RAIL_PROFILE,
      ISS_PROFILE,
      BANK_V,
      BANK_P,
      RAIL_V,
      RAIL_P,
      ISS_V,
      CARD,
    ].map(node),
    edges: [
      ...owns(BANK_V, BANK_P, BANK_PROFILE),
      ...owns(RAIL_V, RAIL_P, RAIL_PROFILE),
      ...owns(ISS_V, CARD, ISS_PROFILE),
      ...ownRoles(BANK_V, BANK_P),
      ...ownRoles(RAIL_V, RAIL_P),
      ...ownRoles(ISS_V, CARD),
      edge(CARD, RAIL_P, "role_binding"),
      edge(CARD, BANK_P, "role_binding"),
      edge(CARD, BANK_P, "holds_claim_at"),
      edge(CARD, BANK_P, "holds_claim_at"),
    ],
  },
];

/** What App.tsx does on every revision: lay out with the cache as hints, then
 *  cache where every node is shown. A node the author dragged is shown at its
 *  pin and keeps what the cache held for it. (App.tsx also drops the cached
 *  positions of the nodes that left the document first: `prune` below.) */
function layOutAndCache(
  revision: { nodes: AnalyzeNode[]; edges: AnalyzeEdge[] },
  cache: Cache,
  flavor: Flavor = "topology",
  overrides: Cache = {},
): Cache {
  const laid = layoutGraph(revision.nodes, revision.edges, {
    flavor,
    hintPositions: cache,
    overrides,
  });
  const shown: Cache = {};
  for (const n of laid.nodes) {
    shown[n.id] = n.position;
    if (!cache[n.id] || !overrides[n.id]) cache[n.id] = n.position;
  }
  return shown;
}

/** Pairs of nodes whose boxes cover each other. */
function overlaps(shown: Cache): [string, string][] {
  const ids = Object.keys(shown);
  const out: [string, string][] = [];
  for (let i = 0; i < ids.length; i++) {
    for (let j = i + 1; j < ids.length; j++) {
      const a = shown[ids[i]];
      const b = shown[ids[j]];
      if (Math.abs(a.x - b.x) < NODE_WIDTH && Math.abs(a.y - b.y) < NODE_HEIGHT) {
        out.push([ids[i], ids[j]]);
      }
    }
  }
  return out;
}

describe("graph-nodes-stack-after-confirm: layout of a revision that adds nodes", () => {
  it("three confirmed kits on a new world: no node is drawn on another", () => {
    const cache: Cache = {};
    for (const revision of REVISIONS) {
      const shown = layOutAndCache(revision, cache);
      expect(Object.keys(shown)).toHaveLength(revision.nodes.length);
      expect(overlaps(shown)).toEqual([]);
    }
  });

  it("the nodes that were already shown stay where they are", () => {
    const cache: Cache = {};
    const first = layOutAndCache(REVISIONS[0], cache);
    const second = layOutAndCache(REVISIONS[1], cache);
    const third = layOutAndCache(REVISIONS[2], cache);
    for (const n of REVISIONS[0].nodes) {
      expect(second[n.id]).toEqual(first[n.id]);
      expect(third[n.id]).toEqual(first[n.id]);
    }
    for (const id of RAIL_NODES) expect(third[id]).toEqual(second[id]);
    expect(BANK_NODES.every((id) => id in first)).toBe(true);
  });

  it("the nodes of one batch keep the arrangement the layout computed for them", () => {
    const cache: Cache = {};
    layOutAndCache(REVISIONS[0], cache);
    layOutAndCache(REVISIONS[1], cache);
    const shown = layOutAndCache(REVISIONS[2], cache);
    const fresh = layOutAndCache(REVISIONS[2], {});
    const [profile, vendor, product] = ISSUER_NODES;
    const delta = (a: Cache, from: string, to: string) => ({
      x: a[to].x - a[from].x,
      y: a[to].y - a[from].y,
    });
    expect(delta(shown, vendor, product)).toEqual(delta(fresh, vendor, product));
    expect(delta(shown, product, profile)).toEqual(delta(fresh, product, profile));
  });

  it("Auto layout: with the cache dropped the result is the layout of a newly opened document", () => {
    const cache: Cache = {};
    for (const revision of REVISIONS) layOutAndCache(revision, cache);
    // App.tsx drops the cached positions of the view's nodes, then lays out.
    for (const n of REVISIONS[2].nodes) delete cache[n.id];
    const again = layOutAndCache(REVISIONS[2], cache);
    const opened = layoutGraph(REVISIONS[2].nodes, REVISIONS[2].edges, { flavor: "topology" });
    expect(again).toEqual(Object.fromEntries(opened.nodes.map((n) => [n.id, n.position])));
    expect(overlaps(again)).toEqual([]);
  });

  it("undo then redo of the last kit shows its nodes where they were", () => {
    const cache: Cache = {};
    for (const revision of REVISIONS) layOutAndCache(revision, cache);
    const before = layOutAndCache(REVISIONS[2], cache);
    layOutAndCache(REVISIONS[1], cache); // undo
    expect(layOutAndCache(REVISIONS[2], cache)).toEqual(before); // redo
  });

  it("a node the author pinned is not covered by a fresh layout", () => {
    const fresh = layOutAndCache(REVISIONS[2], {});
    // The bank product is dragged exactly onto the spot of the issuer's card.
    const pinned = { [BANK_P]: fresh[CARD] };
    const shown = layOutAndCache(REVISIONS[2], {}, "topology", pinned);
    expect(shown[BANK_P]).toEqual(fresh[CARD]);
    expect(overlaps(shown)).toEqual([]);
  });

  it("aggregate pipeline view: a profile expanded after another is not drawn on it", () => {
    const stage = (profile: string, n: number): AnalyzeNode => ({
      id: `pv:${profile}:intent:${n}`,
      kind: "pv_intent",
      label: `${profile} ${n}`,
      attrs: {},
    });
    const superNode = (profile: string): AnalyzeNode => ({
      id: `pv_super:${profile}`,
      kind: "pv_super",
      label: profile,
      attrs: {},
    });
    const band = (profile: string) => {
      const nodes = [0, 1, 2].map((n) => stage(profile, n));
      return {
        nodes,
        edges: [
          edge(nodes[0].id, nodes[1].id, "pv_routes_to"),
          edge(nodes[0].id, nodes[2].id, "pv_routes_to"),
        ],
      };
    };
    const a = band("profile_a");
    const b = band("profile_b");
    const bands = ["profile_a", "profile_b"];
    const lay = (nodes: AnalyzeNode[], edges: AnalyzeEdge[], cache: Cache) => {
      const laid = layoutGraph(nodes, edges, {
        flavor: "pipeline_aggregate",
        profileBands: bands,
        hintPositions: cache,
      });
      const shown: Cache = {};
      for (const n of laid.nodes) {
        shown[n.id] = n.position;
        cache[n.id] = n.position;
      }
      return shown;
    };
    const cache: Cache = {};
    lay([superNode("profile_a"), superNode("profile_b")], [], cache);
    // The second profile of the band order is expanded first: it takes the
    // first band. Then the first profile is expanded: the same band.
    lay([superNode("profile_a"), ...b.nodes], b.edges, cache);
    const shown = lay([...a.nodes, ...b.nodes], [...a.edges, ...b.edges], cache);
    expect(overlaps(shown)).toEqual([]);
  });
});

describe("placeAmongAnchored", () => {
  const computed: Cache = {
    a: { x: 0, y: 0 },
    b: { x: 276, y: 0 },
    c: { x: 0, y: 166 },
    d: { x: 276, y: 166 },
  };
  const nodes = ["a", "b", "c", "d"].map((id) => ({ id }));

  it("with no cached node the positions are the computed ones", () => {
    expect(placeAmongAnchored(nodes, [], computed)).toEqual(computed);
  });

  it("with every node cached the positions are the cached ones", () => {
    const hints: Cache = Object.fromEntries(
      Object.entries(computed).map(([id, p]) => [id, { x: p.x + 1000, y: p.y - 40 }]),
    );
    expect(placeAmongAnchored(nodes, [], computed, { hintPositions: hints })).toEqual(hints);
  });

  it("a new node moves with the cached node it is linked to", () => {
    // `a` was shown 500 to the right of where this layout computes it.
    const hints: Cache = { a: { x: 500, y: 0 }, b: { x: 776, y: 0 } };
    const placed = placeAmongAnchored(nodes, [{ source: "a", target: "c" }], computed, {
      hintPositions: hints,
    });
    expect(placed.c).toEqual({ x: 500, y: 166 });
  });

  it("a new node whose place is taken steps sideways along its rank", () => {
    // The cached node sits exactly where the new node `c` is computed.
    const hints: Cache = { a: { x: 0, y: 166 } };
    const placed = placeAmongAnchored(
      [{ id: "a" }, { id: "c" }],
      [],
      { a: { x: 0, y: 166 }, c: { x: 0, y: 166 } },
      { hintPositions: hints },
    );
    expect(placed.a).toEqual({ x: 0, y: 166 });
    expect(placed.c.y).toBe(166);
    expect(Math.abs(placed.c.x - placed.a.x)).toBeGreaterThanOrEqual(NODE_WIDTH);
  });

  it("a user override wins over the cache and over the computed position", () => {
    const placed = placeAmongAnchored(nodes, [], computed, {
      hintPositions: { a: { x: 10, y: 10 } },
      overrides: { a: { x: -900, y: -900 } },
    });
    expect(placed.a).toEqual({ x: -900, y: -900 });
  });
});

/* Re-check finding: graph nodes stack when an id comes back.
 *
 * kit_custodian_bank is confirmed and undone, kit_funding_rail is confirmed,
 * then kit_custodian_bank is confirmed again with the same ids. The bank's
 * nodes left the graph and came back; meanwhile the rail's nodes were laid out
 * on the spots the bank's nodes had. A position kept for a node that left is
 * no longer that node's place.
 */
describe("graph nodes stack when an id comes back", () => {
  const RAIL_ONLY = {
    nodes: [RAIL_PROFILE, RAIL_V, RAIL_P].map(node),
    edges: [...owns(RAIL_V, RAIL_P, RAIL_PROFILE), ...ownRoles(RAIL_V, RAIL_P)],
  };
  const BLANK = { nodes: [] as AnalyzeNode[], edges: [] as AnalyzeEdge[] };

  /** What App.tsx does before a layout: a node that is no longer in the
   *  document loses its kept position. */
  const prune = (cache: Cache, revision: { nodes: AnalyzeNode[] }) => {
    const kept = prunePositions(cache, new Set(revision.nodes.map((n) => n.id)));
    for (const id of Object.keys(cache)) if (!(id in kept)) delete cache[id];
  };

  it("a kept position that another node has taken is not used: no node is drawn on another", () => {
    // The layout alone, with the stale positions still handed to it.
    const cache: Cache = {};
    layOutAndCache(REVISIONS[0], cache); // bank
    layOutAndCache(BLANK, cache); // undo
    const rail = layOutAndCache(RAIL_ONLY, cache); // rail, on a graph with no kept node
    expect(Object.keys(rail)).toHaveLength(3);
    const shown = layOutAndCache(REVISIONS[1], cache); // bank again, the same ids
    expect(Object.keys(shown)).toHaveLength(6);
    expect(overlaps(shown)).toEqual([]);
  });

  it("with the positions of the nodes that left dropped, the nodes that stayed do not move", () => {
    const cache: Cache = {};
    for (const revision of [REVISIONS[0], BLANK, RAIL_ONLY]) {
      prune(cache, revision);
      layOutAndCache(revision, cache);
    }
    const rail = { ...cache };
    expect(Object.keys(rail).sort()).toEqual([...RAIL_NODES].sort());
    prune(cache, REVISIONS[1]);
    const shown = layOutAndCache(REVISIONS[1], cache);
    for (const id of RAIL_NODES) expect(shown[id]).toEqual(rail[id]);
    expect(overlaps(shown)).toEqual([]);
  });

  it("undo then redo of the last kit still shows its nodes where they were", () => {
    const cache: Cache = {};
    for (const revision of REVISIONS) {
      prune(cache, revision);
      layOutAndCache(revision, cache);
    }
    const before = { ...cache };
    prune(cache, REVISIONS[1]); // undo
    layOutAndCache(REVISIONS[1], cache);
    expect(Object.keys(cache).sort()).toEqual(REVISIONS[1].nodes.map((n) => n.id).sort());
    prune(cache, REVISIONS[2]); // redo
    expect(layOutAndCache(REVISIONS[2], cache)).toEqual(before);
  });
});

describe("a node moved off a kept position stays where it was put", () => {
  it("the next layout shows it on the same spot, and the cache holds that spot", () => {
    const cache: Cache = {};
    layOutAndCache(REVISIONS[0], cache);
    // The bank's vendor is kept on the spot of the bank's product.
    cache[BANK_V] = { ...cache[BANK_P] };
    const first = layOutAndCache(REVISIONS[0], cache);
    expect(overlaps(first)).toEqual([]);
    expect(cache).toEqual(first);
    expect(layOutAndCache(REVISIONS[0], cache)).toEqual(first);
  });
});

describe("prunePositions", () => {
  const positions: Cache = { a: { x: 0, y: 0 }, b: { x: 300, y: 0 } };

  it("keeps the positions of the ids that are present and drops the rest", () => {
    expect(prunePositions(positions, new Set(["b", "c"]))).toEqual({ b: { x: 300, y: 0 } });
  });

  it("returns the same object when nothing left, so a state holding it does not change", () => {
    expect(prunePositions(positions, new Set(["a", "b", "c"]))).toBe(positions);
  });
});

describe("placeAmongAnchored: kept positions that collide", () => {
  const computed: Cache = {
    a: { x: 0, y: 0 },
    b: { x: 276, y: 0 },
    c: { x: 552, y: 0 },
  };
  const nodes = ["a", "b", "c"].map((id) => ({ id }));

  it("two kept positions on one spot: the first keeps it, the other is placed as a new node", () => {
    const spot = { x: 40, y: 40 };
    const placed = placeAmongAnchored(nodes, [], computed, {
      hintPositions: { a: spot, b: spot },
    });
    expect(placed.a).toEqual(spot);
    expect(placed.b).not.toEqual(spot);
    expect(overlaps(placed)).toEqual([]);
  });

  it("kept positions that cover each other in part are a collision too", () => {
    const placed = placeAmongAnchored(nodes, [], computed, {
      hintPositions: {
        a: { x: 0, y: 0 },
        b: { x: NODE_WIDTH - 1, y: NODE_HEIGHT - 1 },
        c: { x: 100, y: -(NODE_HEIGHT - 1) },
      },
    });
    expect(placed.a).toEqual({ x: 0, y: 0 });
    expect(overlaps(placed)).toEqual([]);
  });

  it("kept positions that only touch stay where they are", () => {
    const hints: Cache = {
      a: { x: 0, y: 0 },
      b: { x: NODE_WIDTH, y: 0 },
      c: { x: 0, y: NODE_HEIGHT },
    };
    expect(placeAmongAnchored(nodes, [], computed, { hintPositions: hints })).toEqual(hints);
  });

  it("a node the author dragged keeps its place; the kept position it covers is given up", () => {
    const pin = { x: 10, y: 10 };
    const placed = placeAmongAnchored(nodes, [], computed, {
      // `a` is first in node order, and still gives way to the pinned `c`.
      hintPositions: { a: { x: 0, y: 0 }, b: { x: 400, y: 0 }, c: { x: 800, y: 0 } },
      overrides: { c: pin },
    });
    expect(placed.c).toEqual(pin);
    expect(placed.b).toEqual({ x: 400, y: 0 });
    expect(placed.a).not.toEqual({ x: 0, y: 0 });
    expect(overlaps(placed)).toEqual([]);
  });

  it("a node placed anew for a collision moves with the kept node it is linked to", () => {
    // `a` and `b` are kept 1000 to the right of where this layout computes
    // them; `c` was kept on the spot of `a`.
    const placed = placeAmongAnchored(nodes, [{ source: "b", target: "c" }], computed, {
      hintPositions: { a: { x: 1000, y: 0 }, b: { x: 1276, y: 0 }, c: { x: 1000, y: 0 } },
    });
    expect(placed.c).toEqual({ x: 1552, y: 0 });
  });

  it("no layout of colliding kept positions draws a node on another", () => {
    // Every node of the third revision kept on one of two spots.
    const ids = REVISIONS[2].nodes.map((n) => n.id);
    const hints: Cache = Object.fromEntries(
      ids.map((id, i) => [id, i % 2 === 0 ? { x: 0, y: 0 } : { x: 100, y: 30 }]),
    );
    const laid = layoutGraph(REVISIONS[2].nodes, REVISIONS[2].edges, {
      flavor: "topology",
      hintPositions: hints,
    });
    const shown: Cache = Object.fromEntries(laid.nodes.map((n) => [n.id, n.position]));
    expect(Object.keys(shown)).toHaveLength(ids.length);
    expect(overlaps(shown)).toEqual([]);
  });
});
