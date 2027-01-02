// Handoff 103 (ADR-0011 decisions 11–14) for the pure part of the Flows
// section: what the `Focus` control lists (spec 60 §Flows navigation, layout
// and layer names, Focus), the arithmetic of the canvas (Canvas), the gap
// bounds and the layered layout that replaced the column layout of handoff 95
// (Spacing and layout), and the words of the layers and of the legend (Layer
// names). The rules are written out from the spec text.
//
// "The default world" is the snapshot and the events the real engine gave on
// the default config (`test/default-world.json`). Every other id is fixture
// data of an invented world.

import { describe, expect, it } from 'vitest'
import {
  FIT_FALLBACK,
  FIT_PAD,
  FLOW_LAYERS,
  FLOW_LEGEND_NOTE,
  FOCUS_HEADINGS,
  GAP_MAX,
  GAP_MIN,
  LABEL_LANE,
  LAYER_GAP_DEFAULT,
  MOTION_MS,
  NODE_GAP_DEFAULT,
  NODE_WIDTH,
  STOCK_ROW,
  ZOOM_MAX,
  ZOOM_MIN,
  ZOOM_STEP,
  boundsOf,
  boxesOverlap,
  buildGraph,
  clampGap,
  clampZoom,
  defaultGaps,
  defaultLayers,
  defaultView,
  filterFocusGroups,
  fitView,
  focusGroups,
  layerLabel,
  layerX,
  layoutLayered,
  neighborhood,
  nodeHeight,
  nodeKey,
  stocksOf,
  tickFlows,
  zoomAt,
} from './flows'
import type { Box, FlowGraph, FocusGroup, Neighborhood, ShownNode } from './flows'
import { defaultWorld } from './test/defaultWorld'
import type { FlowGaps, FlowNodeRef, FlowPoint, FlowView, LogEntry, PopSnap, ProductSnap, Snapshot } from './types'

// ---------------------------------------------------------------- fixtures

const V = (id: string) => nodeKey('vendor', id)
const P = (id: string) => nodeKey('product', id)
const POP = (id: string) => nodeKey('pop', id)
const MAL = (id: string) => nodeKey('mal', id)

function product(id: string, bound: string[] = [], label = `Label of ${id}`): ProductSnap {
  return { product_id: id, product_label: label, bound_products: bound.map((product_id, index) => ({ role: `role_${index}`, product_id })) }
}

function vendors(spec: Record<string, ProductSnap[]>, labels: Record<string, string> = {}): Snapshot['vendors'] {
  const out: NonNullable<Snapshot['vendors']> = {}
  for (const [vendorId, products] of Object.entries(spec)) {
    out[vendorId] = {
      vendor_id: vendorId,
      vendor_label: labels[vendorId] ?? `Label of ${vendorId}`,
      products: Object.fromEntries(products.map((entry) => [entry.product_id as string, entry])),
    }
  }
  return out
}

const pop = (id: string, extra: Partial<PopSnap> = {}): PopSnap => ({ pop_id: id, pop_label: `Label of ${id}`, ...extra })

const WORLD = defaultWorld()
const WORLD_GRAPH = buildGraph(WORLD.snapshot)
/** Every node of the default world: each can be the focus. */
const WORLD_FOCUSES: FlowNodeRef[] = [...WORLD_GRAPH.nodes.values()].map((node) => ({ kind: node.kind, id: node.id }))
const FIRST_VENDOR: FlowNodeRef = { kind: 'vendor', id: Object.keys(WORLD.snapshot.vendors ?? {})[0] }
/** The node with the most neighbours: the first such in snapshot order. */
const BUSY: FlowNodeRef = WORLD_FOCUSES.reduce((best, node) =>
  (WORLD_GRAPH.adjacency.get(nodeKey(node.kind, node.id))?.size ?? 0) > (WORLD_GRAPH.adjacency.get(nodeKey(best.kind, best.id))?.size ?? 0) ? node : best,
)
const ALL_HOPS = [0, 1, 2, 3, 4, 5, 6, 7, 8]
const GAP_SETS: FlowGaps[] = [
  { node: 16, layer: 16 },
  { node: 48, layer: 160 },
  { node: 320, layer: 320 },
  { node: 16, layer: 320 },
  { node: 320, layer: 16 },
]

const rowsIn = (snapshot: Snapshot) => (node: ShownNode) => stocksOf(node, snapshot).length

function hoodOf(graph: FlowGraph, focus: FlowNodeRef, hops: number): Neighborhood {
  const hood = neighborhood(graph, focus, hops)
  if (!hood) throw new Error(`no node ${focus.kind}:${focus.id}`)
  return hood
}

/** The product nodes of a neighborhood of an invented world, and the edges
 *  between them: the vendors are left out so a test can name every box. */
function productsOf(snapshot: Snapshot, focusId: string, hops: number) {
  const hood = hoodOf(buildGraph(snapshot), { kind: 'product', id: focusId }, hops)
  const nodes = hood.nodes.filter((node) => node.kind === 'product')
  const keys = new Set(nodes.map((node) => node.key))
  return { nodes, edges: hood.edges.filter((edge) => keys.has(edge.a) && keys.has(edge.b)) }
}

/** The layout of one neighborhood of the default world. */
function layWorld(focus: FlowNodeRef, hops: number, gaps: FlowGaps = defaultGaps(), dragged: Record<string, FlowPoint> = {}) {
  const hood = hoodOf(WORLD_GRAPH, focus, hops)
  const layout = layoutLayered({ nodes: hood.nodes, edges: hood.edges, rows: rowsIn(WORLD.snapshot), gaps, dragged })
  return { hood, ...layout }
}

/** Whether two boxes share any area. Written out here, apart from the code
 *  under test: two boxes that only touch do not overlap. */
function shareArea(a: Box, b: Box): boolean {
  const apart = a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y
  return !apart
}

/** Every pair of boxes that share area, as `a × b`. */
function overlapping(boxes: Map<string, Box>): string[] {
  const list = [...boxes]
  const out: string[] = []
  for (let i = 0; i < list.length; i++) {
    for (let j = i + 1; j < list.length; j++) {
      if (shareArea(list[i][1], list[j][1])) out.push(`${list[i][0]} × ${list[j][0]}`)
    }
  }
  return out
}

/**
 * How many pairs of structural edges between two neighbouring layers cross,
 * counted from where the boxes lie: two edges cross when their ends are in
 * the opposite vertical order in the two layers. `top` gives the vertical
 * place of a node.
 */
function crossingCount(nodes: readonly ShownNode[], edges: readonly { a: string; b: string }[], top: (key: string) => number): number {
  const distance = new Map(nodes.map((node) => [node.key, node.distance] as const))
  const spans: { layer: number; near: number; far: number }[] = []
  for (const edge of edges) {
    const da = distance.get(edge.a) as number
    const db = distance.get(edge.b) as number
    if (Math.abs(da - db) !== 1) continue
    const [near, far] = da < db ? [edge.a, edge.b] : [edge.b, edge.a]
    spans.push({ layer: Math.min(da, db), near: top(near), far: top(far) })
  }
  let count = 0
  for (let i = 0; i < spans.length; i++) {
    for (let j = i + 1; j < spans.length; j++) {
      if (spans[i].layer !== spans[j].layer) continue
      if ((spans[i].near - spans[j].near) * (spans[i].far - spans[j].far) < 0) count += 1
    }
  }
  return count
}

/** A repeatable stream of numbers in `[0, 1)`: the tests that try many drops
 *  try the same ones on every run. */
function sequence(seed: number): () => number {
  let state = seed >>> 0
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0
    return state / 2 ** 32
  }
}

// ---------------------------------------------------------------- layer words

describe('layer words and the legend (spec 60 §Layer names, criterion 6)', () => {
  it('the toggles read Transfers, Payments, Population and Messages, in that order', () => {
    expect(FLOW_LAYERS.map((layer) => layer.label)).toEqual(['Transfers', 'Payments', 'Population', 'Messages'])
    // The ids are those of handoff 95: the events a layer reads do not change.
    expect(FLOW_LAYERS.map((layer) => layer.id)).toEqual(['money', 'settlement', 'population', 'messages'])
    expect(layerLabel('money')).toBe('Transfers')
    expect(layerLabel('settlement')).toBe('Payments')
    expect(layerLabel('population')).toBe('Population')
    expect(layerLabel('messages')).toBe('Messages')
  })

  it('Transfers and Payments are on by default, Population and Messages are off', () => {
    const layers = defaultLayers()
    const on = FLOW_LAYERS.filter((layer) => layers[layer.id]).map((layer) => layer.label)
    expect(on).toEqual(['Transfers', 'Payments'])
  })

  it('each layer has its sentence of the legend: what it draws', () => {
    const draws = Object.fromEntries(FLOW_LAYERS.map((layer) => [layer.label, layer.draws]))
    expect(draws).toEqual({
      Transfers: 'container balances that moved this tick.',
      Payments: 'invoices paid this tick.',
      Population: 'onboarded and active counts on a Pop–instrument edge, and the absorbed amount on a Pop–MAL edge.',
      Messages: 'intents that were not rejected, from one product to another.',
    })
  })

  it('the legend says in one sentence that a payment and its transfers are two layers', () => {
    expect(FLOW_LEGEND_NOTE).toBe('A paid invoice and the balance transfers that paid it are shown separately.')
  })

  it('the words Money and Settlement are in no word the operator reads', () => {
    const words = [...FLOW_LAYERS.flatMap((layer) => [layer.label, layer.draws]), FLOW_LEGEND_NOTE, ...Object.values(FOCUS_HEADINGS)]
    for (const word of words) {
      expect(word).not.toMatch(/money/i)
      expect(word).not.toMatch(/settlement/i)
    }
  })
})

// ---------------------------------------------------------------- the Focus list

describe('focusGroups: what the Focus control lists (spec 60 §Focus, criterion 1)', () => {
  const entries = (groups: FocusGroup[]) => groups.map((group) => [group.heading, group.options.map((node) => node.id)])

  it('lists every vendor, product, Pop and MAL of the default world under four headings, in snapshot order', () => {
    const snapshot = WORLD.snapshot
    const vendorIds = Object.keys(snapshot.vendors ?? {})
    const productIds = vendorIds.flatMap((id) => Object.keys(snapshot.vendors?.[id]?.products ?? {}))
    const popIds = Object.keys(snapshot.pops ?? {})
    const malId = snapshot.mal?.mal_id as string
    // The captured world is the default one: eight vendors with one product
    // each, one Pop and `MAL`.
    expect([vendorIds.length, productIds.length, popIds.length, typeof malId]).toEqual([8, 8, 1, 'string'])

    const groups = focusGroups(WORLD_GRAPH)
    expect(entries(groups)).toEqual([
      ['Vendors', vendorIds],
      ['Products', productIds],
      ['Pops', popIds],
      ['MAL', [malId]],
    ])
    expect(groups.map((group) => group.kind)).toEqual(['vendor', 'product', 'pop', 'mal'])
    // Every node of the diagram is listed once, and nothing else is.
    const listed = groups.flatMap((group) => group.options.map((node) => node.key))
    expect([...listed].sort()).toEqual([...WORLD_GRAPH.nodes.keys()].sort())
    expect(new Set(listed).size).toBe(listed.length)
  })

  it('each entry carries the label and the id the snapshot gives', () => {
    const snapshot = WORLD.snapshot
    for (const group of focusGroups(WORLD_GRAPH)) {
      for (const node of group.options) {
        expect(node.kind).toBe(group.kind)
        expect(node.key).toBe(nodeKey(node.kind, node.id))
        if (node.kind === 'vendor') expect(node.label).toBe(snapshot.vendors?.[node.id]?.vendor_label)
        if (node.kind === 'pop') expect(node.label).toBe(snapshot.pops?.[node.id]?.pop_label)
        if (node.kind === 'mal') expect(node.label).toBe(snapshot.mal?.mal_label)
        if (node.kind === 'product') expect(node.label).toBe(snapshot.vendors?.[node.vendorId as string]?.products?.[node.id]?.product_label)
      }
    }
  })

  it('keeps snapshot order within a group, which need not be sort order', () => {
    const graph = buildGraph({
      vendors: vendors({ v_zeta: [product('p_late'), product('p_early')], v_alpha: [product('p_mid')] }),
      pops: { pop_z: pop('pop_z'), pop_a: pop('pop_a') },
      mal: { mal_id: 'mal_x', mal_label: 'Everything Else' },
    })
    expect(entries(focusGroups(graph))).toEqual([
      ['Vendors', ['v_zeta', 'v_alpha']],
      ['Products', ['p_late', 'p_early', 'p_mid']],
      ['Pops', ['pop_z', 'pop_a']],
      ['MAL', ['mal_x']],
    ])
  })

  it('a heading with no entry is left out; no snapshot lists nothing', () => {
    expect(focusGroups(buildGraph(null))).toEqual([])
    expect(entries(focusGroups(buildGraph({ pops: { pop_a: pop('pop_a') } })))).toEqual([['Pops', ['pop_a']]])
    expect(entries(focusGroups(buildGraph({ vendors: vendors({ v_one: [] }) })))).toEqual([['Vendors', ['v_one']]])
  })

  it('a vendor and a product with one id are two entries', () => {
    const graph = buildGraph({ vendors: vendors({ same_id: [product('same_id')] }) })
    const groups = focusGroups(graph)
    expect(entries(groups)).toEqual([
      ['Vendors', ['same_id']],
      ['Products', ['same_id']],
    ])
    expect(groups.flatMap((group) => group.options.map((node) => node.key))).toEqual([V('same_id'), P('same_id')])
  })

  it('a product id that is a Pop or MAL is listed once, as that party', () => {
    // The built-in containers carry the party id as their product id (the
    // Pop cash container, the `MAL` sink): they are no product entries.
    const graph = buildGraph({
      vendors: vendors({ v_one: [product('p_one')] }),
      pops: { pop_a: pop('pop_a') },
      mal: { mal_id: 'mal_x' },
      containers: [
        { product_id: 'pop_a', container_ref: 'cash', current_balance: 5 },
        { product_id: 'mal_x', container_ref: 'sink', current_balance: 7 },
      ],
    })
    expect(entries(focusGroups(graph))).toEqual([
      ['Vendors', ['v_one']],
      ['Products', ['p_one']],
      ['Pops', ['pop_a']],
      ['MAL', ['mal_x']],
    ])
  })

  it('a product a vendor lists under the id of a Pop or of MAL is that party: it is no second entry', () => {
    // Spec 60 §Layers: a product id that equals a Pop id is that Pop, and one
    // that equals `mal_id` is `MAL`. The list names the party once, and the
    // other products of that vendor stay.
    const graph = buildGraph({
      vendors: vendors({ v_one: [product('pop_a'), product('p_one'), product('mal_x')] }),
      pops: { pop_a: pop('pop_a') },
      mal: { mal_id: 'mal_x' },
    })
    const groups = focusGroups(graph)
    expect(entries(groups)).toEqual([
      ['Vendors', ['v_one']],
      ['Products', ['p_one']],
      ['Pops', ['pop_a']],
      ['MAL', ['mal_x']],
    ])
    expect(groups.flatMap((group) => group.options.map((node) => node.key))).toEqual([V('v_one'), P('p_one'), POP('pop_a'), MAL('mal_x')])
    // Typing the id finds the party, once.
    expect(filterFocusGroups(groups, 'pop_a').flatMap((group) => group.options.map((node) => node.key))).toEqual([POP('pop_a')])
    expect(filterFocusGroups(groups, 'mal_x').flatMap((group) => group.options.map((node) => node.key))).toEqual([MAL('mal_x')])
    // A vendor whose only product is such an id leaves no Products heading.
    const bare = buildGraph({ vendors: vendors({ v_one: [product('pop_a')] }), pops: { pop_a: pop('pop_a') } })
    expect(entries(focusGroups(bare))).toEqual([
      ['Vendors', ['v_one']],
      ['Pops', ['pop_a']],
    ])
  })

  it('the same snapshot gives the same list', () => {
    expect(focusGroups(buildGraph(defaultWorld().snapshot))).toEqual(focusGroups(WORLD_GRAPH))
  })
})

describe('filterFocusGroups: typing in the control (spec 60 §Focus, criterion 2)', () => {
  const graph = buildGraph({
    vendors: vendors({ v_north: [product('p_card', [], 'Blue Card'), product('p_rail', [], 'Rail Access')], v_south: [product('p_shop', [], 'Shop')] }, { v_north: 'Northern Issuer', v_south: 'Southern Bank' }),
    pops: { pop_main: pop('pop_main', { pop_label: 'Main Segment' }) },
    mal: { mal_id: 'mal_x', mal_label: 'Everything Else' },
  })
  const groups = focusGroups(graph)
  const kept = (typed: string) => filterFocusGroups(groups, typed).map((group) => [group.heading, group.options.map((node) => node.id)])

  it('an empty filter shows every entry', () => {
    expect(filterFocusGroups(groups, '')).toEqual(groups)
    expect(kept('')).toEqual([
      ['Vendors', ['v_north', 'v_south']],
      ['Products', ['p_card', 'p_rail', 'p_shop']],
      ['Pops', ['pop_main']],
      ['MAL', ['mal_x']],
    ])
  })

  it('keeps the entries whose label contains the typed text, ignoring case', () => {
    expect(kept('issuer')).toEqual([['Vendors', ['v_north']]])
    expect(kept('ISSUER')).toEqual([['Vendors', ['v_north']]])
    expect(kept('ern')).toEqual([['Vendors', ['v_north', 'v_south']]])
    expect(kept('Blue C')).toEqual([['Products', ['p_card']]])
    expect(kept('else')).toEqual([['MAL', ['mal_x']]])
    expect(kept('segment')).toEqual([['Pops', ['pop_main']]])
  })

  it('keeps the entries whose id contains the typed text, ignoring case', () => {
    expect(kept('p_ra')).toEqual([['Products', ['p_rail']]])
    expect(kept('P_RAIL')).toEqual([['Products', ['p_rail']]])
    expect(kept('_main')).toEqual([['Pops', ['pop_main']]])
    expect(kept('MAL_')).toEqual([['MAL', ['mal_x']]])
    // An id matches where the label does not, and the other way round.
    expect(kept('v_s')).toEqual([['Vendors', ['v_south']]])
    expect(kept('bank')).toEqual([['Vendors', ['v_south']]])
  })

  it('matches across the groups, keeps snapshot order, and drops a group left with no entry', () => {
    // `sh` is in the label and the id of the shop; `p_` is in three product
    // ids and in the id of the Pop; `n` is in many labels and ids.
    expect(kept('sh')).toEqual([['Products', ['p_shop']]])
    expect(kept('p_')).toEqual([
      ['Products', ['p_card', 'p_rail', 'p_shop']],
      ['Pops', ['pop_main']],
    ])
    expect(kept('n')).toEqual([
      ['Vendors', ['v_north', 'v_south']],
      ['Pops', ['pop_main']],
      ['MAL', ['mal_x']],
    ])
    expect(kept('no such thing')).toEqual([])
  })

  it('the typed text is matched as typed: a space is a character of it, at either end too', () => {
    // "Contains the typed text": nothing is cut off the ends.
    expect(kept(' ')).toEqual([
      ['Vendors', ['v_north', 'v_south']],
      ['Products', ['p_card', 'p_rail']],
      ['Pops', ['pop_main']],
      ['MAL', ['mal_x']],
    ])
    expect(kept('n ')).toEqual([
      ['Vendors', ['v_north', 'v_south']],
      ['Pops', ['pop_main']],
    ])
    expect(kept(' bank')).toEqual([['Vendors', ['v_south']]])
    expect(kept('bank ')).toEqual([])
    expect(kept(' shop')).toEqual([])
  })

  it('the heading is not an entry: typing it keeps only what contains it', () => {
    expect(kept('vendors')).toEqual([])
    expect(kept('products')).toEqual([])
  })

  it('does not change the list it is given', () => {
    const before = JSON.stringify(groups)
    const all = filterFocusGroups(groups, '')
    all[0].options.length = 0
    filterFocusGroups(groups, 'card')[0].options.length = 0
    expect(JSON.stringify(groups)).toBe(before)
  })

  it('on the default world, part of a label or of an id leaves the entries that carry it', () => {
    const world = focusGroups(WORLD_GRAPH)
    for (const node of WORLD_GRAPH.nodes.values()) {
      for (const typed of [node.id, node.id.toUpperCase(), node.id.slice(1, -1), node.label, node.label.toLowerCase(), node.label.slice(0, 4)]) {
        const found = filterFocusGroups(world, typed).flatMap((group) => group.options)
        expect(found.map((entry) => entry.key)).toContain(node.key)
        const needle = typed.toLowerCase()
        for (const entry of found) {
          expect(entry.label.toLowerCase().includes(needle) || entry.id.toLowerCase().includes(needle)).toBe(true)
        }
        // And every entry that carries it is there.
        const carriers = [...WORLD_GRAPH.nodes.values()].filter(
          (entry) => entry.label.toLowerCase().includes(needle) || entry.id.toLowerCase().includes(needle),
        )
        expect(found).toHaveLength(carriers.length)
      }
    }
  })
})

// ---------------------------------------------------------------- the canvas

describe('zoom (spec 60 §Canvas, criterion 3)', () => {
  it('the bounds are 0.1 and 2.5', () => {
    expect([ZOOM_MIN, ZOOM_MAX]).toEqual([0.1, 2.5])
    expect(ZOOM_STEP).toBeGreaterThan(1)
    expect(defaultView()).toEqual({ x: 0, y: 0, zoom: 1 })
    // Each call gives its own object.
    expect(defaultView()).not.toBe(defaultView())
  })

  it('clampZoom keeps a zoom within the bounds', () => {
    expect(clampZoom(1)).toBe(1)
    expect(clampZoom(0.1)).toBe(0.1)
    expect(clampZoom(2.5)).toBe(2.5)
    expect(clampZoom(0.0999)).toBe(0.1)
    expect(clampZoom(2.5001)).toBe(2.5)
    expect(clampZoom(0)).toBe(0.1)
    expect(clampZoom(-3)).toBe(0.1)
    expect(clampZoom(100)).toBe(2.5)
    expect(clampZoom(Infinity)).toBe(2.5)
    expect(clampZoom(-Infinity)).toBe(0.1)
    expect(clampZoom(0.37)).toBe(0.37)
    for (const nothing of [NaN, undefined, null, '2', {}]) expect(clampZoom(nothing as number)).toBe(1)
  })

  /** The diagram point that is on screen at `at`. */
  const under = (view: FlowView, at: FlowPoint): FlowPoint => ({ x: (at.x - view.x) / view.zoom, y: (at.y - view.y) / view.zoom })

  it('zoomAt leaves the diagram point under the pointer where it is', () => {
    const views: FlowView[] = [
      { x: 0, y: 0, zoom: 1 },
      { x: -340, y: 120, zoom: 0.5 },
      { x: 75.5, y: -900, zoom: 2 },
      { x: 12, y: 8, zoom: 0.1 },
    ]
    const pointers: FlowPoint[] = [
      { x: 0, y: 0 },
      { x: 400, y: 300 },
      { x: 1199, y: 1 },
      { x: -20, y: 650 },
    ]
    for (const view of views) {
      for (const at of pointers) {
        for (const zoom of [0.1, 0.25, 0.8, 1, 1.25, 2.5]) {
          const next = zoomAt(view, zoom, at)
          expect(next.zoom).toBe(zoom)
          const before = under(view, at)
          const after = under(next, at)
          expect(after.x).toBeCloseTo(before.x, 6)
          expect(after.y).toBeCloseTo(before.y, 6)
        }
      }
    }
  })

  it('zoomAt never leaves 0.1 through 2.5, and at a bound moves nothing', () => {
    const at = { x: 310, y: 95 }
    const low = zoomAt({ x: 40, y: -60, zoom: 0.1 }, 0.1 / ZOOM_STEP, at)
    expect(low).toEqual({ x: 40, y: -60, zoom: 0.1 })
    const high = zoomAt({ x: 40, y: -60, zoom: 2.5 }, 2.5 * ZOOM_STEP, at)
    expect(high).toEqual({ x: 40, y: -60, zoom: 2.5 })
    for (const wild of [0, -1, 0.01, 99, Infinity, -Infinity]) {
      const zoom = zoomAt({ x: 0, y: 0, zoom: 1 }, wild, at).zoom
      expect(zoom).toBeGreaterThanOrEqual(0.1)
      expect(zoom).toBeLessThanOrEqual(2.5)
    }
    // A value that is no number is zoom 1.
    expect(zoomAt({ x: 5, y: 5, zoom: 2 }, NaN, at).zoom).toBe(1)
  })

  it('stepping in from the lowest zoom and out from the highest stays within the bounds', () => {
    let view: FlowView = { x: 0, y: 0, zoom: ZOOM_MIN }
    const centre = { x: 600, y: 350 }
    const seen: number[] = []
    for (let step = 0; step < 40; step++) {
      view = zoomAt(view, view.zoom * ZOOM_STEP, centre)
      seen.push(view.zoom)
    }
    expect(view.zoom).toBe(ZOOM_MAX)
    for (let step = 0; step < 40; step++) {
      view = zoomAt(view, view.zoom / ZOOM_STEP, centre)
      seen.push(view.zoom)
    }
    expect(view.zoom).toBe(ZOOM_MIN)
    for (const zoom of seen) {
      expect(zoom).toBeGreaterThanOrEqual(ZOOM_MIN)
      expect(zoom).toBeLessThanOrEqual(ZOOM_MAX)
    }
    // The point at the centre of the viewport is the one it was at the start.
    expect(under(view, centre).x).toBeCloseTo(6000, 3)
    expect(under(view, centre).y).toBeCloseTo(3500, 3)
  })

  it('zoomAt reads a view whose zoom is outside the bounds as the nearest view that is', () => {
    const next = zoomAt({ x: 0, y: 0, zoom: 0 }, 1, { x: 100, y: 100 })
    expect(next.zoom).toBe(1)
    expect(Number.isFinite(next.x) && Number.isFinite(next.y)).toBe(true)
  })
})

describe('fitView: Fit shows every drawn node (spec 60 §Canvas, criterion 3)', () => {
  /** Where a diagram box is on screen. */
  const onScreen = (box: Box, view: FlowView): Box => ({
    x: box.x * view.zoom + view.x,
    y: box.y * view.zoom + view.y,
    width: box.width * view.zoom,
    height: box.height * view.zoom,
  })

  const VIEWPORTS = [
    { width: 1200, height: 700 },
    { width: 640, height: 900 },
    { width: 300, height: 200 },
    { width: 2400, height: 1300 },
  ]

  it('shows all of the bounds inside the viewport, with the padding, centred', () => {
    const bounds: Box[] = [
      { x: 0, y: 0, width: 360, height: 52 },
      { x: 0, y: -230, width: 1860, height: 757 },
      { x: -5000, y: 4000, width: 3360, height: 742 },
      { x: 10, y: 10, width: 400, height: 6000 },
    ]
    let fitted = 0
    for (const size of VIEWPORTS) {
      for (const box of bounds) {
        const view = fitView(box, size)
        const shown = onScreen(box, view)
        // The zoom that shows all of it; the zoom never goes below its bound,
        // so a diagram that needs less is centred and not shown whole.
        const needed = Math.min((size.width - 2 * FIT_PAD) / box.width, (size.height - 2 * FIT_PAD) / box.height)
        if (needed >= ZOOM_MIN) {
          expect(shown.x).toBeGreaterThanOrEqual(FIT_PAD - 1e-6)
          expect(shown.y).toBeGreaterThanOrEqual(FIT_PAD - 1e-6)
          expect(shown.x + shown.width).toBeLessThanOrEqual(size.width - FIT_PAD + 1e-6)
          expect(shown.y + shown.height).toBeLessThanOrEqual(size.height - FIT_PAD + 1e-6)
          // As large as the room allows, and never above zoom 1.
          expect(view.zoom).toBeCloseTo(Math.min(1, needed), 9)
          fitted += 1
        } else {
          expect(view.zoom).toBe(ZOOM_MIN)
        }
        // Centred: as much room left as right, above as below.
        expect(shown.x).toBeCloseTo(size.width - (shown.x + shown.width), 6)
        expect(shown.y).toBeCloseTo(size.height - (shown.y + shown.height), 6)
        expect(view.zoom).toBeLessThanOrEqual(1)
        expect(view.zoom).toBeGreaterThanOrEqual(ZOOM_MIN)
      }
    }
    expect(fitted).toBeGreaterThan(VIEWPORTS.length * 2)
  })

  it('a diagram larger than the room is shrunk until one side fills it', () => {
    const size = { width: 1200, height: 700 }
    const wide = fitView({ x: 0, y: 0, width: 4608, height: 100 }, size)
    expect(wide.zoom).toBeCloseTo((1200 - 2 * FIT_PAD) / 4608, 9)
    const tall = fitView({ x: 0, y: 0, width: 100, height: 3260 }, size)
    expect(tall.zoom).toBeCloseTo((700 - 2 * FIT_PAD) / 3260, 9)
  })

  it('never zooms in past 1: a small diagram is centred at its own size', () => {
    const view = fitView({ x: 100, y: 40, width: 360, height: 52 }, { width: 1200, height: 700 })
    expect(view.zoom).toBe(1)
    expect(view.x).toBe((1200 - 360) / 2 - 100)
    expect(view.y).toBe((700 - 52) / 2 - 40)
  })

  it('never zooms out past 0.1, however large the diagram', () => {
    const view = fitView({ x: 0, y: 0, width: 1_000_000, height: 1_000_000 }, { width: 1200, height: 700 })
    expect(view.zoom).toBe(ZOOM_MIN)
    // Still centred on the middle of the diagram.
    expect(view.x + 500_000 * view.zoom).toBeCloseTo(600, 6)
    expect(view.y + 500_000 * view.zoom).toBeCloseTo(350, 6)
  })

  it('an empty diagram is zoom 1 with its origin at the centre of the viewport', () => {
    expect(fitView(boundsOf([]), { width: 1200, height: 700 })).toEqual({ zoom: 1, x: 600, y: 350 })
  })

  it('a viewport with no size is read as the fallback size', () => {
    const box = { x: 0, y: -230, width: 1860, height: 757 }
    const expected = fitView(box, FIT_FALLBACK)
    for (const size of [
      { width: 0, height: 0 },
      { width: -10, height: -10 },
      { width: NaN, height: NaN },
    ]) {
      expect(fitView(box, size)).toEqual(expected)
    }
    // One side unknown: only that side is the fallback.
    expect(fitView(box, { width: 0, height: 500 })).toEqual(fitView(box, { width: FIT_FALLBACK.width, height: 500 }))
    for (const part of Object.values(expected)) expect(Number.isFinite(part)).toBe(true)
  })

  it('a viewport smaller than the padding still gives a view within the bounds', () => {
    const view = fitView({ x: 0, y: 0, width: 360, height: 52 }, { width: 30, height: 20 })
    expect(view.zoom).toBeGreaterThanOrEqual(ZOOM_MIN)
    expect(view.zoom).toBeLessThanOrEqual(1)
    for (const part of Object.values(view)) expect(Number.isFinite(part)).toBe(true)
  })

  it('takes another padding when given one', () => {
    const box = { x: 0, y: 0, width: 2000, height: 100 }
    const view = fitView(box, { width: 1000, height: 600 }, 100)
    expect(view.zoom).toBeCloseTo(800 / 2000, 9)
    expect(onScreen(box, view).x).toBeCloseTo(100, 6)
  })

  it('on the default world, Fit shows every node box of every neighborhood, at any gap', () => {
    // Viewports a browser window gives. The widest picture of the default
    // world (the largest gaps, every hop) still fits at a zoom above 0.1.
    const windows = [
      { width: 1200, height: 700 },
      { width: 640, height: 900 },
      { width: 2400, height: 1300 },
      { width: 800, height: 400 },
    ]
    for (const focus of WORLD_FOCUSES) {
      for (const [hops, gaps] of [
        [0, GAP_SETS[1]],
        [2, GAP_SETS[1]],
        [8, GAP_SETS[1]],
        [8, GAP_SETS[2]],
      ] as const) {
        const { boxes, bounds } = layWorld(focus, hops, gaps)
        for (const size of windows) {
          const view = fitView(bounds, size)
          expect(view.zoom).toBeGreaterThan(ZOOM_MIN)
          for (const box of boxes.values()) {
            const shown = onScreen(box, view)
            expect(shown.x).toBeGreaterThanOrEqual(-1e-6)
            expect(shown.y).toBeGreaterThanOrEqual(-1e-6)
            expect(shown.x + shown.width).toBeLessThanOrEqual(size.width + 1e-6)
            expect(shown.y + shown.height).toBeLessThanOrEqual(size.height + 1e-6)
          }
        }
      }
    }
  })
})

describe('the gaps (spec 60 §Spacing and layout, criterion 5)', () => {
  it('each is an integer from 16 through 320; the defaults are 48 and 160', () => {
    expect([GAP_MIN, GAP_MAX, NODE_GAP_DEFAULT, LAYER_GAP_DEFAULT]).toEqual([16, 320, 48, 160])
    expect(defaultGaps()).toEqual({ node: 48, layer: 160 })
    expect(defaultGaps()).not.toBe(defaultGaps())
  })

  it('clampGap accepts 16 through 320', () => {
    for (const value of [16, 17, 48, 160, 319, 320]) expect(clampGap(value)).toBe(value)
  })

  it('a value outside the range takes the nearer bound, and a fraction is cut off', () => {
    expect(clampGap(15)).toBe(16)
    expect(clampGap(0)).toBe(16)
    expect(clampGap(-40)).toBe(16)
    expect(clampGap(321)).toBe(320)
    expect(clampGap(10_000)).toBe(320)
    expect(clampGap(Infinity)).toBe(320)
    expect(clampGap(-Infinity)).toBe(16)
    expect(clampGap(48.9)).toBe(48)
    expect(clampGap(16.5)).toBe(16)
    expect(clampGap(15.99)).toBe(16)
    expect(clampGap(320.7)).toBe(320)
  })

  it('a value that is no number is no gap', () => {
    for (const nothing of [NaN, undefined, null, '', '48', {}, [], true]) expect(clampGap(nothing)).toBeNull()
  })

  it('a mark travels for 600 ms (spec 60 §Motion)', () => {
    expect(MOTION_MS).toBe(600)
  })
})

// ---------------------------------------------------------------- the boxes

describe('boxes', () => {
  it('a box grows by one row for each stock', () => {
    expect(nodeHeight(1) - nodeHeight(0)).toBe(STOCK_ROW)
    expect(nodeHeight(7) - nodeHeight(2)).toBe(5 * STOCK_ROW)
    expect(nodeHeight(0)).toBeGreaterThan(0)
    // No rows, and a count that is none, is the bare box.
    for (const none of [-1, NaN, undefined]) expect(nodeHeight(none as number)).toBe(nodeHeight(0))
  })

  it('a layer is one node wide; between two layers lie the label lane and the layer gap', () => {
    expect(layerX(0, 160)).toBe(0)
    expect(layerX(1, 160)).toBe(NODE_WIDTH + LABEL_LANE + 160)
    expect(layerX(3, 16)).toBe(3 * (NODE_WIDTH + LABEL_LANE + 16))
    // The lane has room for a label between the two half gaps.
    expect(LABEL_LANE).toBeGreaterThan(0)
    expect(layerX(1, GAP_MIN) - NODE_WIDTH).toBe(LABEL_LANE + GAP_MIN)
  })

  it('boxesOverlap: sharing area overlaps, touching does not; a margin widens each box', () => {
    const a = { x: 0, y: 0, width: 100, height: 50 }
    expect(boxesOverlap(a, { x: 99, y: 49, width: 10, height: 10 })).toBe(true)
    expect(boxesOverlap(a, { x: 100, y: 0, width: 10, height: 10 })).toBe(false)
    expect(boxesOverlap(a, { x: 0, y: 50, width: 10, height: 10 })).toBe(false)
    expect(boxesOverlap(a, { x: 20, y: 10, width: 10, height: 10 })).toBe(true)
    expect(boxesOverlap({ x: 20, y: 10, width: 10, height: 10 }, a)).toBe(true)
    expect(boxesOverlap(a, { x: 110, y: 0, width: 10, height: 10 }, 10)).toBe(false)
    expect(boxesOverlap(a, { x: 109, y: 0, width: 10, height: 10 }, 10)).toBe(true)
    // It agrees with the check these tests use.
    const others = [
      { x: -50, y: -50, width: 50, height: 50 },
      { x: -50, y: -50, width: 51, height: 51 },
      { x: 50, y: 25, width: 1, height: 1 },
      { x: 0, y: -10, width: 100, height: 10 },
    ]
    for (const other of others) expect(boxesOverlap(a, other)).toBe(shareArea(a, other))
  })

  it('boundsOf is the smallest box that holds every box; none is the empty box at the origin', () => {
    expect(boundsOf([])).toEqual({ x: 0, y: 0, width: 0, height: 0 })
    expect(boundsOf([{ x: 5, y: -7, width: 10, height: 20 }])).toEqual({ x: 5, y: -7, width: 10, height: 20 })
    expect(
      boundsOf([
        { x: 5, y: -7, width: 10, height: 20 },
        { x: -30, y: 40, width: 10, height: 10 },
        { x: 100, y: 0, width: 50, height: 5 },
      ]),
    ).toEqual({ x: -30, y: -7, width: 180, height: 57 })
  })
})

// ---------------------------------------------------------------- the layout

describe('layoutLayered: layered, left to right (spec 60 §Spacing and layout)', () => {
  it('places every shown node: hop 0 is the left layer and each further hop the next layer to the right', () => {
    for (const focus of WORLD_FOCUSES) {
      const { hood, boxes } = layWorld(focus, 8)
      expect([...boxes.keys()]).toEqual(hood.nodes.map((node) => node.key))
      for (const node of hood.nodes) {
        const box = boxes.get(node.key) as Box
        expect(box.x).toBe(layerX(node.distance, LAYER_GAP_DEFAULT))
        expect(box.width).toBe(NODE_WIDTH)
        expect(box.height).toBe(nodeHeight(stocksOf(node, WORLD.snapshot).length))
      }
      // The focus is in the left layer, and no box lies left of it.
      expect((boxes.get(hood.focus.key) as Box).x).toBe(0)
      expect(Math.min(...[...boxes.values()].map((box) => box.x))).toBe(0)
      // One column per hop distance, in order, with room between two columns.
      const columns = [...new Set(hood.nodes.map((node) => (boxes.get(node.key) as Box).x))]
      expect(columns).toEqual([...columns].sort((a, b) => a - b))
      expect(columns).toHaveLength(new Set(hood.nodes.map((node) => node.distance)).size)
      for (let at = 1; at < columns.length; at++) expect(columns[at] - columns[at - 1]).toBeGreaterThan(NODE_WIDTH)
    }
  })

  it('a vendor focus has its products in the left layer with it', () => {
    const { hood, boxes } = layWorld(FIRST_VENDOR, 2)
    const left = hood.nodes.filter((node) => node.distance === 0)
    expect(left.map((node) => node.kind)).toEqual(['vendor', 'product'])
    for (const node of left) expect((boxes.get(node.key) as Box).x).toBe(0)
    // The vendor stands above the product it owns.
    expect((boxes.get(left[0].key) as Box).y).toBeLessThan((boxes.get(left[1].key) as Box).y)
  })

  it('criterion 5: at hop 2 on the default world no two node boxes overlap', () => {
    // The first focus of the page (the first vendor), at the default gaps.
    const first = layWorld(FIRST_VENDOR, 2)
    expect(first.hood.nodes.length).toBeGreaterThan(3)
    expect(new Set(first.hood.nodes.map((node) => node.distance))).toEqual(new Set([0, 1, 2]))
    expect(overlapping(first.boxes)).toEqual([])
    // And every other focus the operator can choose.
    let largest = 0
    for (const focus of WORLD_FOCUSES) {
      const { hood, boxes } = layWorld(focus, 2)
      expect(boxes.size).toBe(hood.nodes.length)
      expect(overlapping(boxes)).toEqual([])
      largest = Math.max(largest, hood.nodes.length)
    }
    // Some of those neighborhoods are most of the world.
    expect(largest).toBeGreaterThan(12)
  })

  it('no two node boxes overlap for any focus of the default world, at any hop count, at any gap', () => {
    let layouts = 0
    let most = 0
    for (const focus of WORLD_FOCUSES) {
      for (const hops of ALL_HOPS) {
        for (const gaps of GAP_SETS) {
          const { hood, boxes, bounds } = layWorld(focus, hops, gaps)
          expect(overlapping(boxes)).toEqual([])
          // Two nodes of one layer are at least the node gap apart.
          const byLayer = new Map<number, Box[]>()
          for (const node of hood.nodes) {
            if (!byLayer.has(node.distance)) byLayer.set(node.distance, [])
            byLayer.get(node.distance)?.push(boxes.get(node.key) as Box)
          }
          for (const layer of byLayer.values()) {
            const sorted = [...layer].sort((a, b) => a.y - b.y)
            for (let at = 1; at < sorted.length; at++) {
              expect(sorted[at].y - (sorted[at - 1].y + sorted[at - 1].height)).toBeGreaterThanOrEqual(gaps.node)
            }
          }
          // The bounds hold every box, and no more.
          const all = [...boxes.values()]
          expect(bounds.x).toBe(Math.min(...all.map((box) => box.x)))
          expect(bounds.y).toBe(Math.min(...all.map((box) => box.y)))
          expect(bounds.x + bounds.width).toBe(Math.max(...all.map((box) => box.x + box.width)))
          expect(bounds.y + bounds.height).toBe(Math.max(...all.map((box) => box.y + box.height)))
          layouts += 1
          most = Math.max(most, hood.nodes.length)
        }
      }
    }
    expect(layouts).toBe(WORLD_FOCUSES.length * ALL_HOPS.length * GAP_SETS.length)
    // Some neighborhood is the whole world.
    expect(most).toBe(WORLD_GRAPH.nodes.size)
  })

  it('an empty neighborhood has no box', () => {
    const { boxes, bounds } = layoutLayered({ nodes: [], edges: [], rows: () => 0, gaps: defaultGaps() })
    expect(boxes.size).toBe(0)
    expect(bounds).toEqual({ x: 0, y: 0, width: 0, height: 0 })
  })

  it('a node with more stock rows is taller, and still no two boxes overlap', () => {
    const hood = hoodOf(WORLD_GRAPH, FIRST_VENDOR, 3)
    const real = rowsIn(WORLD.snapshot)
    for (const grown of hood.nodes) {
      for (const extra of [1, 6, 40]) {
        const rows = (node: ShownNode) => real(node) + (node.key === grown.key ? extra : 0)
        const { boxes } = layoutLayered({ nodes: hood.nodes, edges: hood.edges, rows, gaps: defaultGaps() })
        expect((boxes.get(grown.key) as Box).height).toBe(nodeHeight(real(grown)) + extra * STOCK_ROW)
        expect(overlapping(boxes)).toEqual([])
      }
    }
    // No rows at all, and many on every node.
    for (const rows of [() => 0, () => 25]) {
      expect(overlapping(layoutLayered({ nodes: hood.nodes, edges: hood.edges, rows, gaps: defaultGaps() }).boxes)).toEqual([])
    }
  })
})

describe('layoutLayered: the gaps redraw (spec 60 §Spacing and layout, criterion 5)', () => {
  it('the layer gap sets how far apart two layers are, and moves no node up or down', () => {
    const narrow = layWorld(FIRST_VENDOR, 3, { node: 48, layer: 16 })
    const wide = layWorld(FIRST_VENDOR, 3, { node: 48, layer: 320 })
    let moved = 0
    for (const node of narrow.hood.nodes) {
      const a = narrow.boxes.get(node.key) as Box
      const b = wide.boxes.get(node.key) as Box
      // Each layer is further right by the difference, once per layer before it.
      expect(b.x - a.x).toBe(node.distance * (320 - 16))
      expect(b.y).toBe(a.y)
      if (b.x !== a.x) moved += 1
    }
    expect(moved).toBeGreaterThan(0)
    expect(wide.bounds.width).toBeGreaterThan(narrow.bounds.width)
    expect(wide.bounds.height).toBe(narrow.bounds.height)
  })

  it('every value of the layer gap from 16 through 320 gives another picture', () => {
    const widths = new Set<number>()
    for (let gap = GAP_MIN; gap <= GAP_MAX; gap++) widths.add(layWorld(FIRST_VENDOR, 2, { node: 48, layer: gap }).bounds.width)
    expect(widths.size).toBe(GAP_MAX - GAP_MIN + 1)
  })

  it('the node gap sets how far apart two nodes of a layer are, and moves no node left or right', () => {
    // One focus with several neighbours that all wish to lie beside it: the
    // layer is one stack, each box exactly the node gap under the one above.
    const focus = WORLD_FOCUSES.find((node) => node.kind === 'pop') as FlowNodeRef
    const heights: number[] = []
    for (const gap of [16, 48, 100, 320]) {
      const { hood, boxes, bounds } = layWorld(focus, 1, { node: gap, layer: 160 })
      const ring = hood.nodes.filter((node) => node.distance === 1).map((node) => boxes.get(node.key) as Box)
      expect(ring.length).toBeGreaterThan(2)
      const sorted = [...ring].sort((a, b) => a.y - b.y)
      for (let at = 1; at < sorted.length; at++) expect(sorted[at].y - (sorted[at - 1].y + sorted[at - 1].height)).toBe(gap)
      for (const node of hood.nodes) expect((boxes.get(node.key) as Box).x).toBe(layerX(node.distance, 160))
      heights.push(bounds.height)
    }
    // A larger gap makes a taller picture.
    expect(heights).toEqual([...heights].sort((a, b) => a - b))
    expect(new Set(heights).size).toBe(heights.length)
  })

  it('every value of the node gap from 16 through 320 gives another picture', () => {
    const heights = new Set<number>()
    for (let gap = GAP_MIN; gap <= GAP_MAX; gap++) heights.add(layWorld(FIRST_VENDOR, 2, { node: gap, layer: 160 }).bounds.height)
    expect(heights.size).toBe(GAP_MAX - GAP_MIN + 1)
  })
})

describe('layoutLayered: near its neighbours, with no needless height', () => {
  it('a chain lies on one line: each node beside the one before it', () => {
    // v_a owns p_a; p_a binds p_b; p_b binds p_c.
    const snapshot: Snapshot = { vendors: vendors({ v_a: [product('p_a', ['p_b'])], v_b: [product('p_b', ['p_c'])], v_c: [product('p_c')] }) }
    const { nodes, edges } = productsOf(snapshot, 'p_a', 2)
    expect(nodes.map((node) => node.distance)).toEqual([0, 1, 2])
    const { boxes } = layoutLayered({ nodes, edges, rows: (node) => node.distance * 3, gaps: defaultGaps() })
    const centre = (key: string) => (boxes.get(key) as Box).y + (boxes.get(key) as Box).height / 2
    expect(centre(P('p_b'))).toBe(centre(P('p_a')))
    expect(centre(P('p_c'))).toBe(centre(P('p_b')))
  })

  it('the neighbours of one node are stacked around its middle', () => {
    const focus = WORLD_FOCUSES.find((node) => node.kind === 'pop') as FlowNodeRef
    const { hood, boxes } = layWorld(focus, 1)
    const own = boxes.get(hood.focus.key) as Box
    const ring = hood.nodes.filter((node) => node.distance === 1).map((node) => boxes.get(node.key) as Box)
    const top = Math.min(...ring.map((box) => box.y))
    const bottom = Math.max(...ring.map((box) => box.y + box.height))
    // The stack is as short as the boxes and the gaps allow.
    expect(bottom - top).toBe(ring.reduce((sum, box) => sum + box.height, 0) + (ring.length - 1) * NODE_GAP_DEFAULT)
    // And the focus lies within it, not above or below it.
    expect(top).toBeLessThan(own.y + own.height / 2)
    expect(bottom).toBeGreaterThan(own.y + own.height / 2)
  })

  it('two nodes with room between them each lie beside their own neighbour', () => {
    // The focus has two tall neighbours; each of those has one neighbour of
    // its own further right, which lies beside it.
    const snapshot: Snapshot = {
      vendors: vendors({
        v_f: [product('p_f', ['p_up', 'p_down'])],
        v_up: [product('p_up', ['p_up_far'])],
        v_down: [product('p_down', ['p_down_far'])],
        v_far: [product('p_up_far'), product('p_down_far')],
      }),
    }
    const { nodes, edges } = productsOf(snapshot, 'p_f', 2)
    const rows = (node: ShownNode) => (node.distance === 1 ? 12 : 0)
    const { boxes } = layoutLayered({ nodes, edges, rows, gaps: defaultGaps() })
    const centre = (key: string) => (boxes.get(key) as Box).y + (boxes.get(key) as Box).height / 2
    expect(centre(P('p_up_far'))).toBe(centre(P('p_up')))
    expect(centre(P('p_down_far'))).toBe(centre(P('p_down')))
    expect(overlapping(boxes)).toEqual([])
  })

  it('the picture of a neighborhood is no taller than its tallest layer needs, plus the room to lie beside a neighbour', () => {
    for (const focus of WORLD_FOCUSES) {
      for (const hops of [1, 2, 8]) {
        const { hood, boxes, bounds } = layWorld(focus, hops)
        const stack = new Map<number, number>()
        for (const node of hood.nodes) {
          stack.set(node.distance, (stack.get(node.distance) ?? -NODE_GAP_DEFAULT) + (boxes.get(node.key) as Box).height + NODE_GAP_DEFAULT)
        }
        const tallest = Math.max(...stack.values())
        expect(bounds.height).toBeLessThanOrEqual(2 * tallest)
      }
    }
  })
})

describe('layoutLayered: the order within a layer reduces crossings (spec 60 §Spacing and layout)', () => {
  /**
   * A world whose snapshot order crosses: the focus binds p_up then p_down;
   * p_up binds p_late and p_down binds p_early, and p_early comes before
   * p_late in the snapshot. Stacked in snapshot order, the two edges to the
   * right layer cross.
   */
  const crossed: Snapshot = {
    vendors: vendors({
      v_f: [product('p_f', ['p_up', 'p_down'])],
      v_mid: [product('p_up', ['p_late']), product('p_down', ['p_early'])],
      v_far: [product('p_early'), product('p_late')],
    }),
  }
  it('where snapshot order crosses, the layout does not', () => {
    const { nodes, edges } = productsOf(crossed, 'p_f', 2)
    expect(nodes.map((node) => `${node.distance}:${node.id}`)).toEqual(['0:p_f', '1:p_up', '1:p_down', '2:p_early', '2:p_late'])
    // In snapshot order (the order the nodes are given in) the edges cross.
    const given = new Map(nodes.map((node, at) => [node.key, at] as const))
    expect(crossingCount(nodes, edges, (key) => given.get(key) as number)).toBe(1)

    const { boxes } = layoutLayered({ nodes, edges, rows: () => 0, gaps: defaultGaps() })
    expect(crossingCount(nodes, edges, (key) => (boxes.get(key) as Box).y)).toBe(0)
    // p_late lies beside p_up, above p_early beside p_down.
    expect((boxes.get(P('p_up')) as Box).y).toBeLessThan((boxes.get(P('p_down')) as Box).y)
    expect((boxes.get(P('p_late')) as Box).y).toBeLessThan((boxes.get(P('p_early')) as Box).y)
    expect(overlapping(boxes)).toEqual([])
  })

  it('a node joined to two nodes of the layer before lies between the nodes joined to one of them', () => {
    // p_1, p_2, p_3 in the middle; on the right, in snapshot order: p_both
    // (joined to p_1 and p_3), p_first (p_1), p_last (p_3), p_mid (p_2).
    const snapshot: Snapshot = {
      vendors: vendors({
        v_f: [product('p_f', ['p_1', 'p_2', 'p_3'])],
        v_mid: [product('p_1', ['p_both', 'p_first']), product('p_2', ['p_mid']), product('p_3', ['p_both', 'p_last'])],
        v_far: [product('p_both'), product('p_first'), product('p_last'), product('p_mid')],
      }),
    }
    const { nodes, edges } = productsOf(snapshot, 'p_f', 2)
    const given = new Map(nodes.map((node, at) => [node.key, at] as const))
    const before = crossingCount(nodes, edges, (key) => given.get(key) as number)
    const { boxes } = layoutLayered({ nodes, edges, rows: () => 0, gaps: defaultGaps() })
    const after = crossingCount(nodes, edges, (key) => (boxes.get(key) as Box).y)
    expect(before).toBeGreaterThan(2)
    expect(after).toBeLessThan(before)
    const y = (id: string) => (boxes.get(P(id)) as Box).y
    expect(y('p_first')).toBeLessThan(y('p_mid'))
    expect(y('p_mid')).toBeLessThan(y('p_last'))
    expect(overlapping(boxes)).toEqual([])
  })

  it('on the default world the layout never crosses more than snapshot order does', () => {
    let fewer = 0
    for (const focus of WORLD_FOCUSES) {
      for (const hops of ALL_HOPS) {
        const { hood, boxes } = layWorld(focus, hops)
        const given = new Map(hood.nodes.map((node, at) => [node.key, at] as const))
        const before = crossingCount(hood.nodes, hood.edges, (key) => given.get(key) as number)
        const after = crossingCount(hood.nodes, hood.edges, (key) => (boxes.get(key) as Box).y)
        expect(after).toBeLessThanOrEqual(before)
        if (after < before) fewer += 1
      }
    }
    // And for some neighborhoods it crosses less.
    expect(fewer).toBeGreaterThan(0)
  })

  it('where ordering each layer by its neighbours would cross more than snapshot order, snapshot order is kept', () => {
    // A world found by trying many: sweeping the layers by the mean place of
    // each node's neighbours ends with two crossings, snapshot order has one.
    const snapshot: Snapshot = {
      vendors: vendors({
        v_a: [product('p_a0'), product('p_a1', ['p_b0', 'p_c2'])],
        v_b: [product('p_b0'), product('p_b1', ['p_b0'])],
        v_c: [product('p_c0', ['p_c0']), product('p_c1', ['p_a0']), product('p_c2')],
      }),
    }
    const hood = hoodOf(buildGraph(snapshot), { kind: 'vendor', id: 'v_a' }, 8)
    expect(hood.nodes).toHaveLength(10)
    const given = new Map(hood.nodes.map((node, at) => [node.key, at] as const))
    const before = crossingCount(hood.nodes, hood.edges, (key) => given.get(key) as number)
    expect(before).toBe(1)
    const { boxes } = layoutLayered({ nodes: hood.nodes, edges: hood.edges, rows: () => 0, gaps: defaultGaps() })
    expect(crossingCount(hood.nodes, hood.edges, (key) => (boxes.get(key) as Box).y)).toBeLessThanOrEqual(before)
    expect(overlapping(boxes)).toEqual([])
  })

  it('on invented worlds of many shapes the layout never crosses more than snapshot order does, and no two boxes overlap', () => {
    // The same worlds on every run: up to four vendors of one to three
    // products, each product binding up to two products picked by `next`.
    const next = sequence(20270102)
    let fewer = 0
    for (let world = 0; world < 150; world++) {
      const ids: string[] = []
      const owners: string[][] = []
      const vendorCount = 1 + Math.floor(next() * 4)
      for (let v = 0; v < vendorCount; v++) {
        owners.push([])
        const productCount = 1 + Math.floor(next() * 3)
        for (let p = 0; p < productCount; p++) {
          ids.push(`p_${v}_${p}`)
          owners[v].push(`p_${v}_${p}`)
        }
      }
      const spec: Record<string, ProductSnap[]> = {}
      owners.forEach((owned, v) => {
        spec[`v_${v}`] = owned.map((id) => {
          const bound: string[] = []
          for (let b = Math.floor(next() * 3); b > 0; b--) bound.push(ids[Math.floor(next() * ids.length)])
          return product(id, bound)
        })
      })
      const graph = buildGraph({ vendors: vendors(spec) })
      for (const focus of graph.nodes.values()) {
        const hood = hoodOf(graph, focus, 8)
        const given = new Map(hood.nodes.map((node, at) => [node.key, at] as const))
        const before = crossingCount(hood.nodes, hood.edges, (key) => given.get(key) as number)
        const { boxes } = layoutLayered({ nodes: hood.nodes, edges: hood.edges, rows: (node) => node.id.length % 4, gaps: defaultGaps() })
        const after = crossingCount(hood.nodes, hood.edges, (key) => (boxes.get(key) as Box).y)
        expect(after, `world ${world}, focus ${focus.key}`).toBeLessThanOrEqual(before)
        expect(overlapping(boxes), `world ${world}, focus ${focus.key}`).toEqual([])
        if (after < before) fewer += 1
      }
    }
    expect(fewer).toBeGreaterThan(0)
  })

  it('an order that crosses no less than snapshot order is not taken for it', () => {
    // Nothing crosses in snapshot order: the layout keeps that order.
    const snapshot: Snapshot = {
      vendors: vendors({ v_f: [product('p_f', ['p_1', 'p_2', 'p_3'])], v_mid: [product('p_1'), product('p_2'), product('p_3')] }),
    }
    const { nodes, edges } = productsOf(snapshot, 'p_f', 1)
    const { boxes } = layoutLayered({ nodes, edges, rows: () => 0, gaps: defaultGaps() })
    const y = (id: string) => (boxes.get(P(id)) as Box).y
    expect(y('p_1')).toBeLessThan(y('p_2'))
    expect(y('p_2')).toBeLessThan(y('p_3'))
  })
})

describe('layoutLayered: a new tick does not move a node (spec 60 §Spacing and layout, criterion 4)', () => {
  it('is the same for the same input', () => {
    for (const hops of [0, 2, 8]) {
      const first = layWorld(FIRST_VENDOR, hops)
      const second = layWorld(FIRST_VENDOR, hops)
      expect([...second.boxes]).toEqual([...first.boxes])
      expect(second.bounds).toEqual(first.bounds)
    }
    // Also from another copy of the snapshot.
    const copy = defaultWorld().snapshot
    const hood = hoodOf(buildGraph(copy), FIRST_VENDOR, 2)
    const again = layoutLayered({ nodes: hood.nodes, edges: hood.edges, rows: rowsIn(copy), gaps: defaultGaps() })
    expect([...again.boxes]).toEqual([...layWorld(FIRST_VENDOR, 2).boxes])
  })

  /** The snapshot of a later tick: the same parties, products, links and
   *  container rows, and another figure in every stock. */
  function laterTick(snapshot: Snapshot): Snapshot {
    const bump = (value: unknown): unknown => {
      if (typeof value === 'number') return value + 17.25
      if (value && typeof value === 'object' && 'amount' in value) {
        const money = value as { amount: unknown; currency?: unknown }
        return { ...money, amount: (Number(money.amount) + 17.25).toFixed(2) }
      }
      return value
    }
    const next = JSON.parse(JSON.stringify(snapshot)) as Snapshot
    next.tick_id = (snapshot.tick_id ?? 0) + 1
    next.last_event_seq = (snapshot.last_event_seq ?? 0) + 300
    for (const row of next.containers ?? []) row.current_balance = bump(row.current_balance) as number
    for (const entry of Object.values(next.pops ?? {})) {
      entry.cash_in_hand = bump(entry.cash_in_hand) as never
      entry.bank_claim = bump(entry.bank_claim) as never
      for (const link of entry.product_links ?? []) {
        link.instrument_balance = bump(link.instrument_balance)
        link.held_amount = bump(link.held_amount)
        link.onboarded_count = (link.onboarded_count as number) + 9
        link.active_count = (link.active_count as number) + 4
      }
    }
    for (const vendor of Object.values(next.vendors ?? {})) {
      for (const entry of Object.values(vendor.products ?? {})) {
        if (entry.held_amount !== undefined) entry.held_amount = bump(entry.held_amount) as never
      }
    }
    if (next.mal) next.mal.container_balance = bump(next.mal.container_balance) as never
    return next
  }

  it('the snapshot of a later tick, with other figures in every stock, gives the same boxes', () => {
    const later = laterTick(WORLD.snapshot)
    const laterGraph = buildGraph(later)
    let changed = 0
    for (const focus of WORLD_FOCUSES) {
      for (const hops of [0, 1, 2, 5, 8]) {
        const now = layWorld(focus, hops)
        const hood = hoodOf(laterGraph, focus, hops)
        // The figures did change.
        for (const node of hood.nodes) {
          const before = stocksOf(node, WORLD.snapshot)
          const after = stocksOf(node, later)
          expect(after.map((stock) => stock.label)).toEqual(before.map((stock) => stock.label))
          if (JSON.stringify(after.map((stock) => stock.value)) !== JSON.stringify(before.map((stock) => stock.value))) changed += 1
        }
        const then = layoutLayered({ nodes: hood.nodes, edges: hood.edges, rows: rowsIn(later), gaps: defaultGaps() })
        expect([...then.boxes]).toEqual([...now.boxes])
        expect(then.bounds).toEqual(now.bounds)
      }
    }
    expect(changed).toBeGreaterThan(0)
  })

  it('the flows of a tick do not enter the layout: with them and without them it is the same', () => {
    // The layout reads the shown nodes, the structural edges, the row counts
    // and the gaps. The committed tick of the default world has flows between
    // the shown nodes, and nothing of them is an input.
    const { hood, boxes } = layWorld(BUSY, 2)
    const lines = (names: string[]): LogEntry[] =>
      WORLD.events
        .filter((record) => names.includes(record.event))
        .map((record, id) => ({ id, tick: record.tick_id, event: record.event, text: '', data: record.data }) as LogEntry)
    const flows = tickFlows(WORLD_GRAPH, hood.shown, WORLD.tick, {
      accounts: lines(['value_transfer_event']),
      books: lines(['settlement_resolution_event']),
      pipeline: lines(['transaction_intent_event']),
      logs: lines(['action_outcome']),
    })
    expect(flows.money.length).toBeGreaterThan(0)
    expect(flows.settlement.length).toBeGreaterThan(0)
    const input = { nodes: hood.nodes, edges: hood.edges, rows: rowsIn(WORLD.snapshot), gaps: defaultGaps() }
    expect(Object.keys(input).sort()).toEqual(['edges', 'gaps', 'nodes', 'rows'])
    expect([...layoutLayered(input).boxes]).toEqual([...boxes])
  })
})

describe('layoutLayered: a dragged node (spec 60 §Canvas and §Spacing and layout, criterion 4)', () => {
  const HOPS = 3
  const FOCUS = BUSY
  const base = layWorld(FOCUS, HOPS)
  const keys = base.hood.nodes.map((node) => node.key)
  const layerOf = new Map(base.hood.nodes.map((node) => [node.key, node.distance] as const))
  /** A place no laid-out box is near. */
  const AWAY: FlowPoint = { x: base.bounds.x + base.bounds.width + 500, y: base.bounds.y + base.bounds.height + 500 }

  it('sits exactly where it was dropped, whatever the place', () => {
    const drops: FlowPoint[] = [AWAY, { x: -1234.5, y: 77.25 }, { x: 0, y: 0 }, { x: 410.125, y: -9000 }]
    for (const key of keys) {
      for (const at of drops) {
        const { boxes } = layWorld(FOCUS, HOPS, defaultGaps(), { [key]: at })
        const box = boxes.get(key) as Box
        expect([box.x, box.y]).toEqual([at.x, at.y])
        // Its size is its own.
        expect([box.width, box.height]).toEqual([(base.boxes.get(key) as Box).width, (base.boxes.get(key) as Box).height])
        expect([...boxes.keys()]).toEqual(keys)
      }
    }
  })

  it('dropped where no node lies, it moves no other node', () => {
    for (const key of keys) {
      const { boxes, bounds } = layWorld(FOCUS, HOPS, defaultGaps(), { [key]: AWAY })
      for (const other of keys) {
        if (other !== key) expect(boxes.get(other)).toEqual(base.boxes.get(other))
      }
      // The place it left stays empty: the picture is the other boxes as
      // they were, and the dropped one.
      const others = keys.filter((other) => other !== key).map((other) => base.boxes.get(other) as Box)
      expect(bounds).toEqual(boundsOf([...others, boxes.get(key) as Box]))
      expect(bounds.x + bounds.width).toBe(AWAY.x + NODE_WIDTH)
    }
  })

  it('moved a little, within the room around it, it moves no other node', () => {
    // Up and down by less than the node gap, and sideways into the lane.
    for (const key of keys) {
      const own = base.boxes.get(key) as Box
      for (const [dx, dy] of [
        [0, -(NODE_GAP_DEFAULT - 1)],
        [0, NODE_GAP_DEFAULT - 1],
        [LABEL_LANE + LAYER_GAP_DEFAULT - 1, 0],
        [-20, 10],
      ]) {
        const at = { x: own.x + dx, y: own.y + dy }
        const { boxes } = layWorld(FOCUS, HOPS, defaultGaps(), { [key]: at })
        expect(boxes.get(key)).toEqual({ ...own, ...at })
        for (const other of keys) {
          if (other === key) continue
          const moved = JSON.stringify(boxes.get(other)) !== JSON.stringify(base.boxes.get(other))
          // Only a node it now lies on has moved.
          if (moved) expect(shareArea({ ...own, ...at }, base.boxes.get(other) as Box)).toBe(true)
        }
      }
    }
  })

  it('dropped on a node, that node moves below it by the node gap, and nothing overlaps', () => {
    let cases = 0
    for (const key of keys) {
      for (const target of keys) {
        if (target === key) continue
        const under = base.boxes.get(target) as Box
        // Its top-left corner on the middle of the other box.
        const at = { x: under.x + 40, y: under.y + under.height / 2 }
        const { boxes } = layWorld(FOCUS, HOPS, defaultGaps(), { [key]: at })
        const dropped = boxes.get(key) as Box
        const moved = boxes.get(target) as Box
        expect([dropped.x, dropped.y]).toEqual([at.x, at.y])
        expect(moved.x).toBe(under.x)
        expect(moved.y).toBeGreaterThanOrEqual(dropped.y + dropped.height + NODE_GAP_DEFAULT)
        expect(overlapping(boxes)).toEqual([])
        // A node of another layer that the dropped box does not reach stays.
        for (const other of keys) {
          if (other === key || layerOf.get(other) === layerOf.get(target)) continue
          if (!shareArea(dropped, base.boxes.get(other) as Box)) expect(boxes.get(other)).toEqual(base.boxes.get(other))
        }
        // The nodes of that layer keep their order from top to bottom.
        const layer = keys.filter((other) => other !== key && layerOf.get(other) === layerOf.get(target))
        const before = [...layer].sort((a, b) => (base.boxes.get(a) as Box).y - (base.boxes.get(b) as Box).y)
        const after = [...layer].sort((a, b) => (boxes.get(a) as Box).y - (boxes.get(b) as Box).y)
        expect(after).toEqual(before)
        cases += 1
      }
    }
    expect(cases).toBe(keys.length * (keys.length - 1))
  })

  it('a node that makes room is the node gap below the dropped one, and the ones under it follow only as far as needed', () => {
    // The stack of the second layer: drop a node of another layer on its top box.
    const stack = keys.filter((key) => layerOf.get(key) === 1).sort((a, b) => (base.boxes.get(a) as Box).y - (base.boxes.get(b) as Box).y)
    expect(stack.length).toBeGreaterThan(2)
    const carried = keys.find((key) => layerOf.get(key) === 2) as string
    const top = base.boxes.get(stack[0]) as Box
    const at = { x: top.x, y: top.y - 10 }
    const { boxes } = layWorld(FOCUS, HOPS, defaultGaps(), { [carried]: at })
    const dropped = boxes.get(carried) as Box
    expect((boxes.get(stack[0]) as Box).y).toBe(dropped.y + dropped.height + NODE_GAP_DEFAULT)
    for (let n = 1; n < stack.length; n++) {
      const above = boxes.get(stack[n - 1]) as Box
      const own = boxes.get(stack[n]) as Box
      // Where the layout put it, or the node gap under the one above.
      expect(own.y).toBe(Math.max((base.boxes.get(stack[n]) as Box).y, above.y + above.height + NODE_GAP_DEFAULT))
    }
    expect(overlapping(boxes)).toEqual([])
  })

  it('dropped across two layers, no laid-out node of either layer lies on it', () => {
    // At the narrowest layer gap a box is wider than the room between two
    // layers, so one dropped between them reaches both.
    const gaps = { node: 48, layer: GAP_MIN }
    const plain = layWorld(FOCUS, HOPS, gaps)
    const carried = keys.find((key) => layerOf.get(key) === 3) ?? keys[keys.length - 1]
    const left = plain.hood.nodes.filter((node) => node.distance === 1 && node.key !== carried)
    const right = plain.hood.nodes.filter((node) => node.distance === 2 && node.key !== carried)
    const a = plain.boxes.get(left[0].key) as Box
    const b = plain.boxes.get(right[0].key) as Box
    // Its left part on a box of layer 1, its right part on a box of layer 2.
    const at = { x: a.x + NODE_WIDTH - 60, y: Math.min(a.y, b.y) + 5 }
    const box = { x: at.x, y: at.y, width: NODE_WIDTH, height: (plain.boxes.get(carried) as Box).height + 400 }
    expect(at.x + NODE_WIDTH).toBeGreaterThan(b.x)
    const tall = (node: ShownNode) => (node.key === carried ? 20 + stocksOf(node, WORLD.snapshot).length : stocksOf(node, WORLD.snapshot).length)
    const before = layoutLayered({ nodes: plain.hood.nodes, edges: plain.hood.edges, rows: tall, gaps })
    const after = layoutLayered({ nodes: plain.hood.nodes, edges: plain.hood.edges, rows: tall, gaps, dragged: { [carried]: at } })
    const dropped = after.boxes.get(carried) as Box
    expect([dropped.x, dropped.y]).toEqual([at.x, at.y])
    expect(dropped.height).toBe(box.height)
    // It did lie on nodes of both layers, and they made room.
    const hit = (nodes: ShownNode[]) => nodes.filter((node) => shareArea(dropped, before.boxes.get(node.key) as Box))
    expect(hit(left).length).toBeGreaterThan(0)
    expect(hit(right).length).toBeGreaterThan(0)
    expect(overlapping(after.boxes)).toEqual([])
  })

  it('several dropped nodes in the way: a laid-out node goes below all of them', () => {
    // Three nodes dropped one under the other on a box of the second layer,
    // each reaching into the room the one above leaves.
    const stack = keys.filter((key) => layerOf.get(key) === 1).sort((a, b) => (base.boxes.get(a) as Box).y - (base.boxes.get(b) as Box).y)
    const target = stack[0]
    const under = base.boxes.get(target) as Box
    const carried = keys.filter((key) => layerOf.get(key) !== 1).slice(0, 3)
    expect(carried).toHaveLength(3)
    const dragged: Record<string, FlowPoint> = {}
    let y = under.y + 5
    for (const key of carried) {
      dragged[key] = { x: under.x + 15, y }
      // The next one starts a little under this one: nearer than the node gap.
      y += (base.boxes.get(key) as Box).height + 3
    }
    const { boxes } = layWorld(FOCUS, HOPS, defaultGaps(), dragged)
    for (const key of carried) expect([(boxes.get(key) as Box).x, (boxes.get(key) as Box).y]).toEqual([dragged[key].x, dragged[key].y])
    const lowest = Math.max(...carried.map((key) => (boxes.get(key) as Box).y + (boxes.get(key) as Box).height))
    expect((boxes.get(target) as Box).y).toBeGreaterThanOrEqual(lowest)
    // No laid-out node lies on a dropped one, and no two laid-out nodes overlap.
    const laid = new Map([...boxes].filter(([key]) => !carried.includes(key)))
    expect(overlapping(laid)).toEqual([])
    for (const key of carried) {
      for (const [other, box] of laid) expect([other, shareArea(box, boxes.get(key) as Box)]).toEqual([other, false])
    }
  })

  it('whatever is dropped wherever, no laid-out node lies on a dropped node or on another laid-out node', () => {
    const next = sequence(103)
    let trials = 0
    for (const focus of WORLD_FOCUSES) {
      for (const hops of [1, 2, 4, 8]) {
        for (const gaps of [GAP_SETS[0], GAP_SETS[1], GAP_SETS[4]]) {
          const plain = layWorld(focus, hops, gaps)
          const shown = plain.hood.nodes.map((node) => node.key)
          const dragged: Record<string, FlowPoint> = {}
          const count = 1 + Math.floor(next() * Math.min(5, shown.length))
          for (let n = 0; n < count; n++) {
            const key = shown[Math.floor(next() * shown.length)]
            // Somewhere on the picture, so that it often lands on a node.
            dragged[key] = {
              x: Math.round(plain.bounds.x - 100 + next() * (plain.bounds.width + 200)),
              y: Math.round(plain.bounds.y - 100 + next() * (plain.bounds.height + 200)),
            }
          }
          const { boxes } = layWorld(focus, hops, gaps, dragged)
          expect([...boxes.keys()]).toEqual(shown)
          const laid = new Map([...boxes].filter(([key]) => !(key in dragged)))
          expect(overlapping(laid)).toEqual([])
          for (const key of Object.keys(dragged)) {
            const dropped = boxes.get(key) as Box
            expect([dropped.x, dropped.y]).toEqual([dragged[key].x, dragged[key].y])
            for (const [other, box] of laid) {
              if (shareArea(box, dropped)) throw new Error(`${other} lies on the dropped ${key} (${focus.kind}:${focus.id}, hops ${hops})`)
              // A laid-out node stays in its layer.
              expect(box.x).toBe((plain.boxes.get(other) as Box).x)
              // And one the dropped nodes do not reach, whose layer nobody
              // made room in, is where the layout put it.
            }
          }
          const untouched = [...laid].filter(([key]) => {
            const layer = plain.hood.nodes.filter((node) => node.distance === (plain.hood.nodes.find((node) => node.key === key) as ShownNode).distance)
            return layer.every((node) => node.key in dragged || Object.keys(dragged).every((drop) => !shareArea(boxes.get(drop) as Box, plain.boxes.get(node.key) as Box)))
          })
          for (const [key, box] of untouched) expect(box).toEqual(plain.boxes.get(key))
          trials += 1
        }
      }
    }
    expect(trials).toBe(WORLD_FOCUSES.length * 4 * 3)
  })

  it('a dropped position of a node that is not shown is not read', () => {
    const hidden = [...WORLD_GRAPH.nodes.keys()].find((key) => !base.hood.shown.has(key)) ?? 'product:not_in_the_world'
    const origin = base.boxes.get(keys[0]) as Box
    const withStale = layWorld(FOCUS, HOPS, defaultGaps(), {
      [hidden]: { x: origin.x, y: origin.y },
      'product:never_existed': { x: origin.x + 5, y: origin.y + 5 },
    })
    expect([...withStale.boxes]).toEqual([...base.boxes])
    expect(withStale.bounds).toEqual(base.bounds)
  })

  it('a key every object inherits is no dropped position', () => {
    // `dragged` is read by its own keys only.
    const inherited = Object.create({ [keys[0]]: AWAY }) as Record<string, FlowPoint>
    expect([...layWorld(FOCUS, HOPS, defaultGaps(), inherited).boxes]).toEqual([...base.boxes])
  })

  it('Reset layout: with the dropped positions cleared, every node is where the layout puts it', () => {
    const dragged = { [keys[1]]: { x: 10, y: 10 }, [keys[2]]: AWAY }
    const moved = layWorld(FOCUS, HOPS, defaultGaps(), dragged)
    expect([...moved.boxes]).not.toEqual([...base.boxes])
    expect([...layWorld(FOCUS, HOPS, defaultGaps(), {}).boxes]).toEqual([...base.boxes])
    expect([...layoutLayered({ nodes: base.hood.nodes, edges: base.hood.edges, rows: rowsIn(WORLD.snapshot), gaps: defaultGaps() }).boxes]).toEqual([
      ...base.boxes,
    ])
  })

  it('stays where it was dropped when the shown set, the gaps or the tick change', () => {
    const key = keys.find((candidate) => layerOf.get(candidate) === 1) as string
    const at = { x: 777, y: -333 }
    for (const hops of [1, 2, 3, 8]) {
      for (const gaps of GAP_SETS) {
        const box = layWorld(FOCUS, hops, gaps, { [key]: at }).boxes.get(key) as Box
        expect([box.x, box.y]).toEqual([at.x, at.y])
      }
    }
  })

  it('two dropped nodes lie where the operator put them, also on each other', () => {
    const dragged = { [keys[0]]: { x: 50, y: 50 }, [keys[1]]: { x: 60, y: 60 } }
    const { boxes } = layWorld(FOCUS, HOPS, defaultGaps(), dragged)
    expect([(boxes.get(keys[0]) as Box).x, (boxes.get(keys[0]) as Box).y]).toEqual([50, 50])
    expect([(boxes.get(keys[1]) as Box).x, (boxes.get(keys[1]) as Box).y]).toEqual([60, 60])
  })

  it('the bounds hold the dropped nodes too', () => {
    const { boxes, bounds } = layWorld(FOCUS, HOPS, defaultGaps(), { [keys[0]]: { x: -4000, y: -3000 }, [keys[1]]: AWAY })
    expect(bounds.x).toBe(-4000)
    expect(bounds.y).toBe(-3000)
    const far = boxes.get(keys[1]) as Box
    expect(bounds.x + bounds.width).toBe(far.x + far.width)
    expect(bounds.y + bounds.height).toBe(far.y + far.height)
  })
})

describe('the keys this file uses are the keys of the diagram', () => {
  it('a node key names the kind and the id', () => {
    expect([V('x'), P('x'), POP('x'), MAL('x')]).toEqual(['vendor:x', 'product:x', 'pop:x', 'mal:x'])
  })
})
