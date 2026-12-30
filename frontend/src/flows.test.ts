// Handoff 95 (ADR-0011) for the pure part of the Flows section: the structural
// graph and the hop sets of spec 60 §Neighborhood flows (Focus and hops), the
// stocks spec 52 §Neighborhood flows names, and the flows of the committed
// tick of spec 60 §Layers. The rules below are written out from the spec
// text. Every id is fixture data of an invented world.
//
// Handoff 96 (criterion 9; spec 60 §Container kinds, the last Links bullet):
// a stock is labelled with the kind words Accounts / Balances uses, and a
// Pop's cash-in-hand and bank-claim stocks open their Balances rows.

import { describe, expect, it } from 'vitest'
import { KIND_WORDS, containerStatement, describeContainer, popCashTarget, popClaimTarget, rowKey, stockLabel } from './containers'
import {
  COLUMN_GAP,
  FLOW_LAYERS,
  HOPS_DEFAULT,
  HOPS_MAX,
  HOPS_MIN,
  NODE_WIDTH,
  agentNodeKey,
  buildGraph,
  clampHops,
  defaultLayers,
  firstVendor,
  focusInSnapshot,
  holderNodeKey,
  layoutNodes,
  listHoldsTick,
  neighborhood,
  nodeKey,
  popLink,
  productNodeKey,
  resolveFocus,
  stocksOf,
  tickFlows,
} from './flows'
import type { FlowEdge, FlowGraph, Neighborhood, ShownNode, TickEvents } from './flows'
import { fmtAmount } from './format'
import type { ContainerRow, FlowNodeRef, LogEntry, Money, Payload, PopSnap, ProductSnap, Snapshot } from './types'

// ---------------------------------------------------------------- fixtures

const usd = (amount: string): Money => ({ amount, currency: 'USD' })

/** A product entry that binds the named products, one role each. */
function product(id: string, bound: string[] = [], extra: Payload = {}): ProductSnap {
  return {
    product_id: id,
    product_label: `Label of ${id}`,
    bound_products: bound.map((product_id, index) => ({ role: `role_${index}`, product_id })),
    ...extra,
  }
}

/** `vendors` of a snapshot: vendor id to its product entries, in the order given. */
function vendors(spec: Record<string, ProductSnap[]>): Snapshot['vendors'] {
  const out: NonNullable<Snapshot['vendors']> = {}
  for (const [vendorId, products] of Object.entries(spec)) {
    out[vendorId] = {
      vendor_id: vendorId,
      vendor_label: `Label of ${vendorId}`,
      products: Object.fromEntries(products.map((entry) => [entry.product_id as string, entry])),
    }
  }
  return out
}

function pop(id: string, extra: Partial<PopSnap> = {}): PopSnap {
  return { pop_id: id, pop_label: `Label of ${id}`, ...extra }
}

const link = (product_id: string, extra: Payload = {}) => ({ vendor_id: 'unused', product_id, ...extra })

function row(product_id: string, container_ref: string, extra: Partial<ContainerRow> = {}): ContainerRow {
  return { product_id, container_ref, holder_id: null, claim_ref: null, pop_id: null, currency: 'USD', current_balance: 1, ...extra }
}

/** Every undirected edge of the graph once, as `a — b` with the two keys sorted. */
function edgesOf(graph: FlowGraph): string[] {
  const out = new Set<string>()
  for (const [a, neighbors] of graph.adjacency) {
    for (const b of neighbors) {
      // Undirected: each end lists the other.
      expect(graph.adjacency.get(b)?.has(a)).toBe(true)
      expect(a).not.toBe(b)
      out.add([a, b].sort().join(' — '))
    }
  }
  return [...out].sort()
}

const keysOf = (hood: Neighborhood | null): string[] => (hood?.nodes ?? []).map((node) => node.key)
const hoodEdges = (hood: Neighborhood | null): string[] => (hood?.edges ?? []).map((edge) => [edge.a, edge.b].sort().join(' — ')).sort()
const V = (id: string) => nodeKey('vendor', id)
const P = (id: string) => nodeKey('product', id)
const POP = (id: string) => nodeKey('pop', id)
const MAL = (id: string) => nodeKey('mal', id)

/**
 * The world most tests read. Snapshot order is deliberately not sort order.
 *
 *   v_zeta owns p_card (binds p_bank, p_rail and itself) and p_extra
 *   v_bank owns p_bank; v_rail owns p_rail (binds itself)
 *   v_shop owns p_shop (binds p_acq); v_acq owns p_acq
 *   v_island owns p_island: joined to nothing else
 *   pop_m holds p_card, uses p_shop, banks at p_bank; pop_b holds nothing
 *   the bank holds a deposit row of pop_m and one of p_card
 */
function worldSnapshot(): Snapshot {
  return {
    tick_id: 7,
    vendors: vendors({
      v_zeta: [product('p_card', ['p_bank', 'p_rail', 'p_card'], { held_amount: usd('12.34') }), product('p_extra')],
      v_bank: [product('p_bank')],
      v_rail: [product('p_rail', ['p_rail'])],
      v_shop: [product('p_shop', ['p_acq'])],
      v_acq: [product('p_acq')],
      v_island: [product('p_island')],
    }),
    pops: {
      pop_m: pop('pop_m', {
        cash_in_hand: usd('500.00'),
        bank_claim: usd('1500.00'),
        custodian_product_id: 'p_bank',
        product_links: [
          link('p_card', { onboarded_count: 40, active_count: 30, instrument_balance: usd('77.70'), held_amount: usd('3.30') }),
        ],
        channel_links: [link('p_shop')],
      }),
      pop_b: pop('pop_b'),
    },
    mal: { mal_id: 'mal_x', mal_label: 'Everything Else', container_balance: usd('900.00') },
    containers: [
      row('mal_x', 'sink', { current_balance: 900 }),
      row('pop_m', 'cash', { current_balance: 500 }),
      row('p_bank', 'vault', { current_balance: 10000 }),
      row('p_bank', 'deposits', { holder_id: 'pop_m', pop_id: 'pop_m', claim_ref: 'own_funds', current_balance: 1500 }),
      row('p_bank', 'deposits', { holder_id: 'p_card', claim_ref: 'fees', current_balance: 150 }),
      row('p_bank', 'deposits', { holder_id: 'p_card', claim_ref: 'settlement', current_balance: 0 }),
      row('p_card', 'customer_cash', { current_balance: 77.7 }),
      row('p_card', 'customer_funds', { holder_id: 'pop_m', pop_id: 'pop_m', current_balance: 77.7 }),
    ],
  }
}

const WORLD_NODES = [
  V('v_zeta'),
  P('p_card'),
  P('p_extra'),
  V('v_bank'),
  P('p_bank'),
  V('v_rail'),
  P('p_rail'),
  V('v_shop'),
  P('p_shop'),
  V('v_acq'),
  P('p_acq'),
  V('v_island'),
  P('p_island'),
  POP('pop_m'),
  POP('pop_b'),
  MAL('mal_x'),
]

const WORLD_EDGES = [
  // a vendor and each product it owns
  [V('v_zeta'), P('p_card')],
  [V('v_zeta'), P('p_extra')],
  [V('v_bank'), P('p_bank')],
  [V('v_rail'), P('p_rail')],
  [V('v_shop'), P('p_shop')],
  [V('v_acq'), P('p_acq')],
  [V('v_island'), P('p_island')],
  // a product and each product it binds
  [P('p_card'), P('p_bank')],
  [P('p_card'), P('p_rail')],
  [P('p_shop'), P('p_acq')],
  // a Pop and its instruments, channels, custodian (and the holder rows)
  [POP('pop_m'), P('p_card')],
  [POP('pop_m'), P('p_shop')],
  [POP('pop_m'), P('p_bank')],
  // MAL and every Pop
  [MAL('mal_x'), POP('pop_m')],
  [MAL('mal_x'), POP('pop_b')],
]
  .map((pair) => [...pair].sort().join(' — '))
  .sort()

// ---------------------------------------------------------------- constants

describe('Flows constants (ADR-0011 decisions 4 and 8)', () => {
  it('the hop range is 0 through 8 and the default is 1', () => {
    expect([HOPS_MIN, HOPS_MAX, HOPS_DEFAULT]).toEqual([0, 8, 1])
  })

  it('Money and Settlement are on, Population and Messages are off', () => {
    expect(defaultLayers()).toEqual({ money: true, settlement: true, population: false, messages: false })
    expect(FLOW_LAYERS.map((layer) => [layer.id, layer.label])).toEqual([
      ['money', 'Money'],
      ['settlement', 'Settlement'],
      ['population', 'Population'],
      ['messages', 'Messages'],
    ])
  })

  it('defaultLayers hands out a fresh object each time', () => {
    const first = defaultLayers()
    first.messages = true
    expect(defaultLayers().messages).toBe(false)
  })

  it('clampHops keeps integers of the range and brings everything else into it', () => {
    for (let hops = 0; hops <= 8; hops++) expect(clampHops(hops)).toBe(hops)
    expect(clampHops(-1)).toBe(0)
    expect(clampHops(-300)).toBe(0)
    expect(clampHops(9)).toBe(8)
    expect(clampHops(1e9)).toBe(8)
    expect(clampHops(Infinity)).toBe(8)
    expect(clampHops(-Infinity)).toBe(0)
    // A fraction is cut off, toward zero.
    expect(clampHops(2.9)).toBe(2)
    expect(clampHops(7.999)).toBe(7)
    expect(clampHops(8.5)).toBe(8)
    expect(clampHops(-0.5)).toBe(0)
    expect(clampHops(NaN)).toBe(HOPS_DEFAULT)
    expect(clampHops('3' as unknown as number)).toBe(HOPS_DEFAULT)
    expect(clampHops(undefined as unknown as number)).toBe(HOPS_DEFAULT)
  })
})

// ---------------------------------------------------------------- the graph

describe('buildGraph: nodes (spec 60 §Focus and hops)', () => {
  it('has no node without a snapshot, and none for an empty one', () => {
    for (const snapshot of [null, {} as Snapshot, { vendors: {}, pops: {}, mal: null } as Snapshot]) {
      const graph = buildGraph(snapshot)
      expect(graph.nodes.size).toBe(0)
      expect(graph.adjacency.size).toBe(0)
      expect(graph.owned.size).toBe(0)
    }
  })

  it('lists vendors each followed by their products, then Pops, then MAL, in snapshot order', () => {
    const graph = buildGraph(worldSnapshot())
    expect([...graph.nodes.keys()]).toEqual(WORLD_NODES)
    // Snapshot order is not sort order in this world.
    expect([...WORLD_NODES].sort()).not.toEqual(WORLD_NODES)
    // Every node has an adjacency entry, joined or not.
    expect([...graph.adjacency.keys()]).toEqual(WORLD_NODES)
  })

  it('takes ids and labels from the snapshot, and the id where a label is absent', () => {
    const snapshot = worldSnapshot()
    delete snapshot.vendors!.v_bank.vendor_label
    snapshot.vendors!.v_bank.products!.p_bank.product_label = ''
    delete snapshot.pops!.pop_b.pop_label
    const graph = buildGraph(snapshot)
    expect(graph.nodes.get(V('v_zeta'))).toEqual({ key: V('v_zeta'), kind: 'vendor', id: 'v_zeta', label: 'Label of v_zeta', vendorId: undefined })
    expect(graph.nodes.get(P('p_card'))).toEqual({ key: P('p_card'), kind: 'product', id: 'p_card', label: 'Label of p_card', vendorId: 'v_zeta' })
    expect(graph.nodes.get(POP('pop_m'))).toMatchObject({ kind: 'pop', id: 'pop_m', label: 'Label of pop_m' })
    expect(graph.nodes.get(MAL('mal_x'))).toMatchObject({ kind: 'mal', id: 'mal_x', label: 'Everything Else' })
    expect(graph.nodes.get(V('v_bank'))?.label).toBe('v_bank')
    expect(graph.nodes.get(P('p_bank'))?.label).toBe('p_bank')
    expect(graph.nodes.get(POP('pop_b'))?.label).toBe('pop_b')
  })

  it('has no MAL node when the snapshot carries none, and no vendor node without vendors', () => {
    const graph = buildGraph({ pops: { pop_m: pop('pop_m'), pop_b: pop('pop_b') } })
    expect([...graph.nodes.keys()]).toEqual([POP('pop_m'), POP('pop_b')])
    expect(edgesOf(graph)).toEqual([])
    for (const mal of [null, {}, { mal_id: '' }]) {
      expect([...buildGraph({ pops: { pop_m: pop('pop_m') }, mal }).nodes.keys()]).toEqual([POP('pop_m')])
    }
  })

  it('a vendor and a product with the same id are two nodes', () => {
    const graph = buildGraph({ vendors: vendors({ same_id: [product('same_id')], v_other: [product('p_other', ['same_id'])] }) })
    expect([...graph.nodes.keys()]).toEqual([V('same_id'), P('same_id'), V('v_other'), P('p_other')])
    expect(edgesOf(graph)).toEqual([
      [P('p_other'), P('same_id')].sort().join(' — '),
      [P('p_other'), V('v_other')].sort().join(' — '),
      [P('same_id'), V('same_id')].sort().join(' — '),
    ].sort())
  })

  it('a vendor, a Pop and MAL with one id are three nodes', () => {
    const graph = buildGraph({ vendors: vendors({ shared: [] }), pops: { shared: pop('shared') }, mal: { mal_id: 'shared' } })
    expect([...graph.nodes.keys()]).toEqual([V('shared'), POP('shared'), MAL('shared')])
    expect(edgesOf(graph)).toEqual([[MAL('shared'), POP('shared')].sort().join(' — ')])
  })
})

describe('buildGraph: the seven structural rules, one at a time', () => {
  it('rule 1: a vendor and each product it owns, and nothing between two vendors', () => {
    const graph = buildGraph({ vendors: vendors({ v_one: [product('p_a'), product('p_b')], v_two: [product('p_c')], v_none: [] }) })
    expect(edgesOf(graph)).toEqual([`${P('p_a')} — ${V('v_one')}`, `${P('p_b')} — ${V('v_one')}`, `${P('p_c')} — ${V('v_two')}`])
    expect([...(graph.owned.get(V('v_one')) ?? [])]).toEqual([P('p_a'), P('p_b')])
    expect([...(graph.owned.get(V('v_two')) ?? [])]).toEqual([P('p_c')])
    expect([...(graph.owned.get(V('v_none')) ?? [])]).toEqual([])
  })

  const two = () => vendors({ v_one: [product('p_a')], v_two: [product('p_c')] })
  const owning = [`${P('p_a')} — ${V('v_one')}`, `${P('p_c')} — ${V('v_two')}`]

  it('rule 2: a Pop and each product_links[] product', () => {
    const graph = buildGraph({ vendors: two(), pops: { pop_m: pop('pop_m', { product_links: [link('p_a'), link('p_c')] }) } })
    expect(edgesOf(graph)).toEqual([...owning, `${POP('pop_m')} — ${P('p_a')}`, `${POP('pop_m')} — ${P('p_c')}`].sort())
  })

  it('rule 3: a Pop and each channel_links[] product', () => {
    const graph = buildGraph({ vendors: two(), pops: { pop_m: pop('pop_m', { channel_links: [link('p_c')] }) } })
    expect(edgesOf(graph)).toEqual([...owning, `${POP('pop_m')} — ${P('p_c')}`].sort())
  })

  it('rule 4: a Pop and its custodian_product_id, only when that id is set', () => {
    const graph = buildGraph({ vendors: two(), pops: { pop_m: pop('pop_m', { custodian_product_id: 'p_a' }) } })
    expect(edgesOf(graph)).toEqual([...owning, `${POP('pop_m')} — ${P('p_a')}`].sort())
    for (const custodian_product_id of [null, undefined, '']) {
      const unbanked = buildGraph({ vendors: two(), pops: { pop_m: pop('pop_m', { custodian_product_id }) } })
      expect(edgesOf(unbanked)).toEqual(owning)
    }
    expect(edgesOf(buildGraph({ vendors: two(), pops: { pop_m: pop('pop_m') } }))).toEqual(owning)
  })

  it('rule 5: a product and each bound_products[].product_id', () => {
    const graph = buildGraph({ vendors: vendors({ v_one: [product('p_a', ['p_c'])], v_two: [product('p_c')], v_three: [product('p_d')] }) })
    expect(edgesOf(graph)).toEqual([`${P('p_a')} — ${P('p_c')}`, `${P('p_a')} — ${V('v_one')}`, `${P('p_c')} — ${V('v_two')}`, `${P('p_d')} — ${V('v_three')}`].sort())
  })

  it('rule 5: a product that binds itself adds no edge', () => {
    const graph = buildGraph({ vendors: vendors({ v_one: [product('p_a', ['p_a'])], v_two: [product('p_c', ['p_c', 'p_c'])] }) })
    expect(edgesOf(graph)).toEqual(owning)
    expect(graph.adjacency.get(P('p_a'))?.has(P('p_a'))).toBe(false)
  })

  it('rule 5: a bound product id the snapshot does not carry adds no node and no edge', () => {
    const graph = buildGraph({ vendors: vendors({ v_one: [product('p_a', ['p_nowhere'])], v_two: [product('p_c')] }) })
    expect([...graph.nodes.keys()]).toEqual([V('v_one'), P('p_a'), V('v_two'), P('p_c')])
    expect(edgesOf(graph)).toEqual(owning)
  })

  it('rule 5: a product without bound_products, or with a malformed one, adds no edge', () => {
    const snapshot: Snapshot = { vendors: two() }
    delete snapshot.vendors!.v_one.products!.p_a.bound_products
    snapshot.vendors!.v_two.products!.p_c.bound_products = [null, {}, { role: 'r' }, { product_id: 7 }, 'p_a'] as unknown as ProductSnap['bound_products']
    expect(edgesOf(buildGraph(snapshot))).toEqual(owning)
    snapshot.vendors!.v_two.products!.p_c.bound_products = 'p_a' as unknown as ProductSnap['bound_products']
    expect(edgesOf(buildGraph(snapshot))).toEqual(owning)
  })

  it('rule 6: a container holder that is a Pop is joined to the container product', () => {
    const graph = buildGraph({ vendors: two(), pops: { pop_m: pop('pop_m') }, containers: [row('p_a', 'rows', { holder_id: 'pop_m' })] })
    expect(edgesOf(graph)).toEqual([...owning, `${POP('pop_m')} — ${P('p_a')}`].sort())
  })

  it('rule 6: a container holder that is a product is joined to the container product', () => {
    const graph = buildGraph({ vendors: two(), containers: [row('p_a', 'rows', { holder_id: 'p_c' })] })
    expect(edgesOf(graph)).toEqual([...owning, `${P('p_a')} — ${P('p_c')}`].sort())
  })

  it('rule 6: no edge when the holder equals the product, is absent, or is neither a Pop nor a product', () => {
    const containers = [
      row('p_a', 'own', { holder_id: 'p_a' }),
      row('p_a', 'plain'),
      row('p_a', 'undefined-holder', { holder_id: undefined }),
      row('p_a', 'vendor-holder', { holder_id: 'v_two' }),
      row('p_a', 'unknown-holder', { holder_id: 'nobody' }),
      row('p_a', 'mal-holder', { holder_id: 'mal_x' }),
      // A row of a product the snapshot does not carry.
      row('p_nowhere', 'rows', { holder_id: 'pop_m' }),
      { container_ref: 'no-product', holder_id: 'pop_m' } as ContainerRow,
    ]
    const graph = buildGraph({ vendors: two(), pops: { pop_m: pop('pop_m') }, mal: { mal_id: 'mal_x' }, containers })
    expect(edgesOf(graph)).toEqual([...owning, `${MAL('mal_x')} — ${POP('pop_m')}`].sort())
  })

  it('rule 6: the two ids must differ, also where one id names a product and MAL', () => {
    // The holder `mal_x` is the product of that id; the container's product
    // `mal_x` is MAL. The ids are equal, so the row joins nothing.
    const graph = buildGraph({
      vendors: vendors({ v_one: [product('mal_x')] }),
      mal: { mal_id: 'mal_x' },
      containers: [row('mal_x', 'sink', { holder_id: 'mal_x' })],
    })
    expect([...graph.nodes.keys()]).toEqual([V('v_one'), P('mal_x'), MAL('mal_x')])
    expect(edgesOf(graph)).toEqual([`${P('mal_x')} — ${V('v_one')}`])
  })

  it('rule 6 reads holder_id, not pop_id', () => {
    const graph = buildGraph({ vendors: two(), pops: { pop_m: pop('pop_m') }, containers: [row('p_a', 'rows', { pop_id: 'pop_m' })] })
    expect(edgesOf(graph)).toEqual(owning)
  })

  it('rule 7: MAL and every Pop, and MAL is joined to nothing else', () => {
    const graph = buildGraph(worldSnapshot())
    expect([...(graph.adjacency.get(MAL('mal_x')) ?? [])]).toEqual([POP('pop_m'), POP('pop_b')])
    // Also with Pops that have no link of any kind, and no vendor at all.
    const bare = buildGraph({ pops: { pop_m: pop('pop_m'), pop_b: pop('pop_b'), pop_c: pop('pop_c') }, mal: { mal_id: 'mal_x' } })
    expect(edgesOf(bare)).toEqual([`${MAL('mal_x')} — ${POP('pop_b')}`, `${MAL('mal_x')} — ${POP('pop_c')}`, `${MAL('mal_x')} — ${POP('pop_m')}`])
  })

  it('a link whose product id the snapshot does not carry joins nothing', () => {
    const graph = buildGraph({
      vendors: two(),
      pops: {
        pop_m: pop('pop_m', {
          product_links: [link('p_gone'), {} as never, null as never],
          channel_links: [link('p_gone_too')],
          custodian_product_id: 'p_not_here',
        }),
      },
    })
    expect([...graph.nodes.keys()]).toEqual([V('v_one'), P('p_a'), V('v_two'), P('p_c'), POP('pop_m')])
    expect(edgesOf(graph)).toEqual(owning)
  })
})

describe('buildGraph: the rules combined', () => {
  it('builds exactly the edges the seven rules give', () => {
    expect(edgesOf(buildGraph(worldSnapshot()))).toEqual(WORLD_EDGES)
  })

  it('a pair joined by several rules has one edge', () => {
    // pop_m and p_a: instrument link, channel link, custodian and two holder rows.
    const graph = buildGraph({
      vendors: vendors({ v_one: [product('p_a', ['p_c', 'p_c']), product('p_b', ['p_a'])], v_two: [product('p_c', ['p_a'])] }),
      pops: { pop_m: pop('pop_m', { product_links: [link('p_a'), link('p_a')], channel_links: [link('p_a')], custodian_product_id: 'p_a' }) },
      containers: [row('p_a', 'rows', { holder_id: 'pop_m' }), row('p_a', 'more', { holder_id: 'pop_m' }), row('p_a', 'held', { holder_id: 'p_c' }), row('p_c', 'held', { holder_id: 'p_a' })],
    })
    expect([...(graph.adjacency.get(POP('pop_m')) ?? [])]).toEqual([P('p_a')])
    expect([...(graph.adjacency.get(P('p_c')) ?? [])].sort()).toEqual([P('p_a'), V('v_two')].sort())
    const hood = neighborhood(graph, { kind: 'pop', id: 'pop_m' }, 8)
    expect(hoodEdges(hood)).toEqual([
      `${P('p_a')} — ${P('p_b')}`,
      `${P('p_a')} — ${P('p_c')}`,
      `${P('p_a')} — ${V('v_one')}`,
      `${P('p_b')} — ${V('v_one')}`,
      `${P('p_c')} — ${V('v_two')}`,
      `${POP('pop_m')} — ${P('p_a')}`,
    ].sort())
    // Each once.
    expect(new Set(hoodEdges(hood)).size).toBe(hood?.edges.length)
  })

  it('a product id that equals a Pop id is that Pop, and one that equals mal_id is MAL', () => {
    const graph = buildGraph({ vendors: vendors({ v_one: [product('p_a')] }), pops: { pop_m: pop('pop_m') }, mal: { mal_id: 'mal_x' } })
    expect(productNodeKey(graph, 'p_a')).toBe(P('p_a'))
    expect(productNodeKey(graph, 'pop_m')).toBe(POP('pop_m'))
    expect(productNodeKey(graph, 'mal_x')).toBe(MAL('mal_x'))
    expect(productNodeKey(graph, 'v_one')).toBeNull()
    for (const nothing of [null, undefined, '', 7, {}, 'unknown']) expect(productNodeKey(graph, nothing)).toBeNull()
    // A holder is a Pop or a product, never a vendor or MAL.
    expect(holderNodeKey(graph, 'pop_m')).toBe(POP('pop_m'))
    expect(holderNodeKey(graph, 'p_a')).toBe(P('p_a'))
    expect(holderNodeKey(graph, 'mal_x')).toBeNull()
    expect(holderNodeKey(graph, 'v_one')).toBeNull()
    expect(holderNodeKey(graph, null)).toBeNull()
    // An agent is a vendor, a Pop or MAL, never a product.
    expect(agentNodeKey(graph, 'v_one')).toBe(V('v_one'))
    expect(agentNodeKey(graph, 'pop_m')).toBe(POP('pop_m'))
    expect(agentNodeKey(graph, 'mal_x')).toBe(MAL('mal_x'))
    expect(agentNodeKey(graph, 'p_a')).toBeNull()
    expect(agentNodeKey(graph, undefined)).toBeNull()
  })

  it('ids that are Object.prototype keys behave like any other id', () => {
    // JSON.parse, as the session reads a snapshot: `__proto__` is an own key.
    const snapshot = JSON.parse(`{
      "vendors": {
        "constructor": { "vendor_label": "C", "products": {
          "toString": { "product_label": "T", "held_amount": 4, "bound_products": [{ "role": "r", "product_id": "__proto__" }, { "role": "s", "product_id": "valueOf" }] },
          "__proto__": { "product_label": "P", "bound_products": [] }
        } },
        "__proto__": { "vendor_label": "V", "products": { "hasOwnProperty": { "bound_products": [] } } }
      },
      "pops": {
        "isPrototypeOf": { "pop_label": "I", "cash_in_hand": 5, "custodian_product_id": "hasOwnProperty", "product_links": [{ "product_id": "toString", "active_count": 2 }] },
        "__proto__": { "pop_label": "Q", "channel_links": [{ "product_id": "__proto__" }] }
      },
      "mal": { "mal_id": "propertyIsEnumerable" },
      "containers": [
        { "product_id": "hasOwnProperty", "container_ref": "c", "holder_id": "__proto__", "current_balance": 9, "currency": "USD" },
        { "product_id": "toString", "container_ref": "c", "holder_id": "constructor", "current_balance": 1 }
      ]
    }`) as Snapshot
    const graph = buildGraph(snapshot)
    expect([...graph.nodes.keys()]).toEqual([
      V('constructor'),
      P('toString'),
      P('__proto__'),
      V('__proto__'),
      P('hasOwnProperty'),
      POP('isPrototypeOf'),
      POP('__proto__'),
      MAL('propertyIsEnumerable'),
    ])
    expect(graph.nodes.get(V('__proto__'))?.label).toBe('V')
    expect(graph.nodes.get(P('__proto__'))).toMatchObject({ label: 'P', vendorId: 'constructor' })
    expect(edgesOf(graph)).toEqual(
      [
        [V('constructor'), P('toString')],
        [V('constructor'), P('__proto__')],
        [V('__proto__'), P('hasOwnProperty')],
        // `valueOf` is no product of this world: no node, no edge. The holder
        // `__proto__` of the first container is the Pop of that id; the holder
        // `constructor` of the second is a vendor, which no rule joins.
        [P('toString'), POP('__proto__')],
        [POP('isPrototypeOf'), P('toString')],
        [POP('isPrototypeOf'), P('hasOwnProperty')],
        [POP('__proto__'), P('hasOwnProperty')],
        [MAL('propertyIsEnumerable'), POP('isPrototypeOf')],
        [MAL('propertyIsEnumerable'), POP('__proto__')],
      ]
        .map((pair) => pair.sort().join(' — '))
        .sort(),
    )
    expect(firstVendor(snapshot)).toEqual({ kind: 'vendor', id: 'constructor' })
    for (const focus of [
      { kind: 'vendor', id: '__proto__' },
      { kind: 'vendor', id: 'constructor' },
      { kind: 'product', id: '__proto__' },
      { kind: 'product', id: 'hasOwnProperty' },
      { kind: 'pop', id: '__proto__' },
      { kind: 'pop', id: 'isPrototypeOf' },
      { kind: 'mal', id: 'propertyIsEnumerable' },
    ] as FlowNodeRef[]) {
      expect(focusInSnapshot(snapshot, focus)).toBe(true)
      expect(resolveFocus(snapshot, focus)).toBe(focus)
      expect(neighborhood(graph, focus, 0)?.focus.id).toBe(focus.id)
    }
    expect(keysOf(neighborhood(graph, { kind: 'vendor', id: '__proto__' }, 0))).toEqual([V('__proto__'), P('hasOwnProperty')])
    expect(stocksOf({ kind: 'pop', id: 'isPrototypeOf' }, snapshot).map((stock) => [stock.key, stock.value])).toEqual([['cash_in_hand', 5]])
    expect(stocksOf({ kind: 'product', id: 'toString' }, snapshot).map((stock) => [stock.key, stock.value])).toEqual([
      ['container1', 1],
      ['held_amount', 4],
    ])
    // `hasOwnProperty` is a product; its one row is held by the Pop `__proto__`.
    expect(stocksOf({ kind: 'product', id: 'hasOwnProperty' }, snapshot).map((stock) => [stock.label, stock.value])).toEqual([
      ['Instrument balance of __proto__', 9],
    ])
    // `__proto__` names a Pop here, so the product of that id lists no container row.
    expect(stocksOf({ kind: 'product', id: '__proto__' }, snapshot)).toEqual([])
    expect(popLink(snapshot, 'isPrototypeOf', 'toString')).toMatchObject({ active_count: 2 })
  })

  it('an Object.prototype key the snapshot does not carry names nothing', () => {
    const snapshot = worldSnapshot()
    const graph = buildGraph(snapshot)
    for (const id of ['constructor', 'toString', '__proto__', 'hasOwnProperty', 'valueOf']) {
      for (const kind of ['vendor', 'product', 'pop', 'mal'] as const) {
        expect(focusInSnapshot(snapshot, { kind, id })).toBe(false)
        expect(resolveFocus(snapshot, { kind, id })).toEqual({ kind: 'vendor', id: 'v_zeta' })
        expect(neighborhood(graph, { kind, id }, 8)).toBeNull()
        expect(stocksOf({ kind, id }, snapshot)).toEqual([])
      }
      expect(productNodeKey(graph, id)).toBeNull()
      expect(holderNodeKey(graph, id)).toBeNull()
      expect(agentNodeKey(graph, id)).toBeNull()
      expect(popLink(snapshot, id, 'p_card')).toBeNull()
      expect(popLink(snapshot, 'pop_m', id)).toBeNull()
    }
  })
})

// ---------------------------------------------------------------- hops

describe('neighborhood: the hop sets (spec 60 §Focus and hops, criteria 4–7)', () => {
  const graph = buildGraph(worldSnapshot())
  const at = (focus: FlowNodeRef, hops: number) => neighborhood(graph, focus, hops)
  const zeta: FlowNodeRef = { kind: 'vendor', id: 'v_zeta' }

  it('hop 0 on a vendor is the vendor and exactly its own products', () => {
    const hood = at(zeta, 0)
    expect(keysOf(hood)).toEqual([V('v_zeta'), P('p_card'), P('p_extra')])
    expect(hood?.nodes.every((node) => node.distance === 0)).toBe(true)
    expect(hood?.focus).toMatchObject({ kind: 'vendor', id: 'v_zeta', key: V('v_zeta') })
    // p_bank and p_rail are bound by p_card: adjacent, not owned, not hop 0.
    expect(hood?.shown.has(P('p_bank'))).toBe(false)
    expect(hoodEdges(hood)).toEqual([`${P('p_card')} — ${V('v_zeta')}`, `${P('p_extra')} — ${V('v_zeta')}`])
  })

  it('hop 0 on a vendor with no product is that vendor alone', () => {
    const bare = buildGraph({ vendors: vendors({ v_none: [], v_one: [product('p_a')] }) })
    expect(keysOf(neighborhood(bare, { kind: 'vendor', id: 'v_none' }, 0))).toEqual([V('v_none')])
    expect(neighborhood(bare, { kind: 'vendor', id: 'v_none' }, 8)).toMatchObject({ reach: 0, complete: true })
  })

  it('hop 0 on a product, a Pop or MAL is that node alone', () => {
    for (const focus of [
      { kind: 'product', id: 'p_card' },
      { kind: 'pop', id: 'pop_m' },
      { kind: 'mal', id: 'mal_x' },
    ] as FlowNodeRef[]) {
      const hood = at(focus, 0)
      expect(keysOf(hood)).toEqual([nodeKey(focus.kind, focus.id)])
      expect(hood?.edges).toEqual([])
      expect(hood?.shown.size).toBe(1)
    }
  })

  it('hop 1 on a vendor adds every node one structural edge from the hop-0 set, bound products included', () => {
    const hood = at(zeta, 1)
    // Ring 0 in snapshot order, then ring 1 in snapshot order.
    expect(keysOf(hood)).toEqual([V('v_zeta'), P('p_card'), P('p_extra'), P('p_bank'), P('p_rail'), POP('pop_m')])
    expect(hood?.nodes.map((node) => node.distance)).toEqual([0, 0, 0, 1, 1, 1])
    // The vendors of the bound products are two edges away.
    expect(hood?.shown.has(V('v_bank'))).toBe(false)
    expect(hood?.shown.has(V('v_rail'))).toBe(false)
    expect(hoodEdges(hood)).toEqual(
      [
        `${P('p_card')} — ${V('v_zeta')}`,
        `${P('p_extra')} — ${V('v_zeta')}`,
        `${P('p_bank')} — ${P('p_card')}`,
        `${P('p_card')} — ${P('p_rail')}`,
        `${POP('pop_m')} — ${P('p_card')}`,
        // Both ends shown: the Pop banks at p_bank.
        `${POP('pop_m')} — ${P('p_bank')}`,
      ].sort(),
    )
  })

  it('hop 1 on a product, a Pop and MAL', () => {
    expect(keysOf(at({ kind: 'product', id: 'p_card' }, 1))).toEqual([P('p_card'), V('v_zeta'), P('p_bank'), P('p_rail'), POP('pop_m')])
    expect(keysOf(at({ kind: 'pop', id: 'pop_m' }, 1))).toEqual([POP('pop_m'), P('p_card'), P('p_bank'), P('p_shop'), MAL('mal_x')])
    expect(keysOf(at({ kind: 'mal', id: 'mal_x' }, 1))).toEqual([MAL('mal_x'), POP('pop_m'), POP('pop_b')])
    expect(keysOf(at({ kind: 'pop', id: 'pop_b' }, 1))).toEqual([POP('pop_b'), MAL('mal_x')])
  })

  it('each further hop adds the next ring, and a lower count removes what it does not reach', () => {
    const rings = [
      [V('v_zeta'), P('p_card'), P('p_extra')],
      [P('p_bank'), P('p_rail'), POP('pop_m')],
      [V('v_bank'), V('v_rail'), P('p_shop'), MAL('mal_x')],
      [V('v_shop'), P('p_acq'), POP('pop_b')],
      [V('v_acq')],
    ]
    let expected: string[] = []
    rings.forEach((ring, hops) => {
      expected = [...expected, ...ring]
      const hood = at(zeta, hops)
      expect(keysOf(hood)).toEqual(expected)
      expect(hood?.nodes.filter((node) => node.distance === hops).map((node) => node.key)).toEqual(ring)
      expect(hood?.shown).toEqual(new Set(expected))
    })
    // Lowering: 4 → 2 → 0 gives the same sets as raising did.
    expect(keysOf(at(zeta, 2))).toEqual(rings.slice(0, 3).flat())
    expect(keysOf(at(zeta, 0))).toEqual(rings[0])
    // The focus is the same node at every count.
    for (let hops = 0; hops <= 8; hops++) expect(at(zeta, hops)?.focus.key).toBe(V('v_zeta'))
  })

  it('lists exactly the structural edges whose two ends are shown, each once', () => {
    const all = edgesOf(graph)
    for (const focus of [zeta, { kind: 'pop', id: 'pop_m' }, { kind: 'product', id: 'p_shop' }, { kind: 'mal', id: 'mal_x' }] as FlowNodeRef[]) {
      for (let hops = 0; hops <= 8; hops++) {
        const hood = at(focus, hops) as Neighborhood
        const expected = all.filter((edge) => edge.split(' — ').every((key) => hood.shown.has(key)))
        expect(hoodEdges(hood)).toEqual(expected)
        expect(hood.edges.length).toBe(expected.length)
        // `a` is the end that comes first in snapshot order.
        for (const edge of hood.edges) expect(WORLD_NODES.indexOf(edge.a)).toBeLessThan(WORLD_NODES.indexOf(edge.b))
      }
    }
  })

  it('says the neighborhood is complete exactly when a higher count adds no node', () => {
    // v_zeta reaches v_acq at 4 hops; v_island and p_island are not reachable.
    for (let hops = 0; hops <= 8; hops++) {
      const hood = at(zeta, hops) as Neighborhood
      expect(hood.reach).toBe(4)
      expect(hood.complete).toBe(hops >= 4)
      const more = keysOf(at(zeta, 8)).length > hood.nodes.length
      expect(hood.complete).toBe(!more)
    }
    expect(keysOf(at(zeta, 4))).toEqual(keysOf(at(zeta, 8)))
    expect(keysOf(at(zeta, 8))).toHaveLength(WORLD_NODES.length - 2)
  })

  it('an island is never shown, and it is complete by itself', () => {
    for (let hops = 0; hops <= 8; hops++) {
      const hood = at(zeta, hops)
      expect(hood?.shown.has(V('v_island'))).toBe(false)
      expect(hood?.shown.has(P('p_island'))).toBe(false)
    }
    expect(at({ kind: 'vendor', id: 'v_island' }, 0)).toMatchObject({ reach: 0, complete: true })
    expect(keysOf(at({ kind: 'vendor', id: 'v_island' }, 8))).toEqual([V('v_island'), P('p_island')])
    expect(at({ kind: 'product', id: 'p_island' }, 0)).toMatchObject({ reach: 1, complete: false })
    expect(at({ kind: 'product', id: 'p_island' }, 1)).toMatchObject({ reach: 1, complete: true })
  })

  it('distance is the shortest path', () => {
    // p_a reaches p_e directly and by the long way round p_b, p_c, p_d.
    const ring = buildGraph({
      vendors: vendors({
        v_a: [product('p_a', ['p_b', 'p_e'])],
        v_b: [product('p_b', ['p_c'])],
        v_c: [product('p_c', ['p_d'])],
        v_d: [product('p_d', ['p_e'])],
        v_e: [product('p_e')],
      }),
    })
    const hood = neighborhood(ring, { kind: 'product', id: 'p_a' }, 8) as Neighborhood
    const distance = Object.fromEntries(hood.nodes.map((node) => [node.key, node.distance]))
    expect(distance).toEqual({
      [P('p_a')]: 0,
      [V('v_a')]: 1,
      [P('p_b')]: 1,
      [P('p_e')]: 1,
      [V('v_b')]: 2,
      [P('p_c')]: 2,
      [P('p_d')]: 2,
      [V('v_e')]: 2,
      [V('v_c')]: 3,
      [V('v_d')]: 3,
    })
    expect(hood.reach).toBe(3)
    // From the vendor, both of its hop-0 products count as distance 0.
    const fromVendor = buildGraph({
      vendors: vendors({ v_a: [product('p_a', ['p_far']), product('p_b', ['p_mid'])], v_x: [product('p_mid', ['p_far']), product('p_far')] }),
    })
    const hoodV = neighborhood(fromVendor, { kind: 'vendor', id: 'v_a' }, 8) as Neighborhood
    expect(Object.fromEntries(hoodV.nodes.map((node) => [node.key, node.distance]))).toEqual({
      [V('v_a')]: 0,
      [P('p_a')]: 0,
      [P('p_b')]: 0,
      [P('p_mid')]: 1,
      [P('p_far')]: 1,
      [V('v_x')]: 2,
    })
  })

  it('a reach above 8 is never complete, and hop 8 stops at ring 8', () => {
    // A chain of twelve products, each of its own vendor, each binding the next.
    const spec: Record<string, ProductSnap[]> = {}
    for (let i = 0; i < 12; i++) spec[`v_${i}`] = [product(`p_${i}`, i < 11 ? [`p_${i + 1}`] : [])]
    const chain = buildGraph({ vendors: vendors(spec) })
    const focus: FlowNodeRef = { kind: 'product', id: 'p_0' }
    for (let hops = 0; hops <= 8; hops++) {
      const hood = neighborhood(chain, focus, hops) as Neighborhood
      expect(hood.reach).toBe(12)
      expect(hood.complete).toBe(false)
      // Products p_0..p_hops, and the vendors of p_0..p_(hops-1).
      expect(hood.nodes).toHaveLength(2 * hops + 1)
      expect(Math.max(...hood.nodes.map((node) => node.distance))).toBe(hops)
    }
    expect(neighborhood(chain, focus, 8)?.shown.has(P('p_8'))).toBe(true)
    expect(neighborhood(chain, focus, 8)?.shown.has(P('p_9'))).toBe(false)
    expect(neighborhood(chain, focus, 8)?.shown.has(V('v_8'))).toBe(false)
  })

  it('a hop count outside 0..8 or with a fraction is clamped', () => {
    expect(keysOf(at(zeta, -4))).toEqual(keysOf(at(zeta, 0)))
    expect(keysOf(at(zeta, 2.9))).toEqual(keysOf(at(zeta, 2)))
    expect(keysOf(at(zeta, 1000))).toEqual(keysOf(at(zeta, 8)))
    expect(keysOf(at(zeta, Infinity))).toEqual(keysOf(at(zeta, 8)))
    expect(keysOf(at(zeta, NaN))).toEqual(keysOf(at(zeta, HOPS_DEFAULT)))
    expect(at(zeta, 3.5)?.complete).toBe(false)
    expect(at(zeta, 4.5)?.complete).toBe(true)
  })

  it('a focus the graph does not carry gives null', () => {
    expect(at({ kind: 'vendor', id: 'v_gone' }, 1)).toBeNull()
    // The id exists, under another kind.
    expect(at({ kind: 'product', id: 'v_zeta' }, 1)).toBeNull()
    expect(at({ kind: 'vendor', id: 'pop_m' }, 1)).toBeNull()
    expect(at({ kind: 'pop', id: 'mal_x' }, 1)).toBeNull()
    expect(neighborhood(buildGraph(null), zeta, 1)).toBeNull()
  })

  it('refocus: any shown node can be the next focus, at the same hop count', () => {
    const first = at(zeta, 1) as Neighborhood
    for (const node of first.nodes) {
      const next = at({ kind: node.kind, id: node.id }, 1) as Neighborhood
      expect(next.focus.key).toBe(node.key)
      expect(next.nodes[0].distance).toBe(0)
      expect(next.shown.has(node.key)).toBe(true)
    }
  })

  it('two vendors listing one product id share the node, and each has it at hop 0', () => {
    const shared = buildGraph({ vendors: vendors({ v_one: [product('p_shared'), product('p_a')], v_two: [product('p_shared'), product('p_c')] }) })
    expect([...shared.nodes.keys()]).toEqual([V('v_one'), P('p_shared'), P('p_a'), V('v_two'), P('p_c')])
    expect(shared.nodes.get(P('p_shared'))?.vendorId).toBe('v_one')
    expect(keysOf(neighborhood(shared, { kind: 'vendor', id: 'v_one' }, 0))).toEqual([V('v_one'), P('p_shared'), P('p_a')])
    // Within a ring the order is snapshot order: the shared product comes first.
    expect(keysOf(neighborhood(shared, { kind: 'vendor', id: 'v_two' }, 0))).toEqual([P('p_shared'), V('v_two'), P('p_c')])
    expect(neighborhood(shared, { kind: 'vendor', id: 'v_two' }, 0)?.focus.key).toBe(V('v_two'))
  })

  it('does not change the graph it reads', () => {
    const fresh = buildGraph(worldSnapshot())
    const before = JSON.stringify([...fresh.adjacency].map(([key, set]) => [key, [...set]]))
    neighborhood(fresh, zeta, 8)
    neighborhood(fresh, { kind: 'pop', id: 'pop_b' }, 3)
    expect(JSON.stringify([...fresh.adjacency].map(([key, set]) => [key, [...set]]))).toBe(before)
    expect([...fresh.nodes.keys()]).toEqual(WORLD_NODES)
  })
})

describe('neighborhood: size', () => {
  /** A deterministic generator, so the big world is the same on every run. */
  function generator(seed: number): () => number {
    let state = seed
    return () => {
      state = (state * 1103515245 + 12345) % 2147483648
      return state / 2147483648
    }
  }

  /** `vendorCount` vendors of `perVendor` products; bindings up to `edgeCount` structural edges. */
  function bigWorld(vendorCount: number, perVendor: number, edgeCount: number, seed: number): Snapshot {
    const random = generator(seed)
    const total = vendorCount * perVendor
    const bound: string[][] = Array.from({ length: total }, () => [])
    const seen = new Set<string>()
    let edges = total
    // A chain first, so that most of the world is within reach of the focus.
    for (let i = 0; i + 1 < total && edges < edgeCount; i += 7) {
      bound[i].push(`p_${i + 7 < total ? i + 7 : total - 1}`)
      seen.add(`${i}:${i + 7 < total ? i + 7 : total - 1}`)
      edges += 1
    }
    while (edges < edgeCount) {
      const a = Math.floor(random() * total)
      const b = Math.floor(random() * total)
      const id = a < b ? `${a}:${b}` : `${b}:${a}`
      if (a === b || seen.has(id)) continue
      seen.add(id)
      bound[a].push(`p_${b}`)
      edges += 1
    }
    const spec: Record<string, ProductSnap[]> = {}
    for (let v = 0; v < vendorCount; v++) {
      spec[`v_${v}`] = Array.from({ length: perVendor }, (_, p) => product(`p_${v * perVendor + p}`, bound[v * perVendor + p]))
    }
    return { vendors: vendors(spec) }
  }

  /** The hop sets written the plain way: positions searched for, not looked up. */
  function reference(graph: FlowGraph, focusKey: string, hops: number): { nodes: [string, number][]; edges: string[] } {
    const order = [...graph.nodes.keys()]
    const focus = graph.nodes.get(focusKey)!
    const distance = new Map<string, number>([[focusKey, 0]])
    if (focus.kind === 'vendor') for (const key of graph.owned.get(focusKey) ?? []) distance.set(key, 0)
    let ring = [...distance.keys()]
    while (ring.length) {
      const next: string[] = []
      for (const key of ring) {
        for (const neighbor of graph.adjacency.get(key) ?? []) {
          if (distance.has(neighbor)) continue
          distance.set(neighbor, (distance.get(key) as number) + 1)
          next.push(neighbor)
        }
      }
      ring = next
    }
    const nodes = order
      .filter((key) => (distance.get(key) ?? Infinity) <= hops)
      .map((key): [string, number] => [key, distance.get(key) as number])
      .sort((a, b) => a[1] - b[1] || order.indexOf(a[0]) - order.indexOf(b[0]))
    const shown = new Set(nodes.map(([key]) => key))
    const edges: string[] = []
    for (const [key] of nodes) {
      for (const neighbor of graph.adjacency.get(key) ?? []) {
        if (shown.has(neighbor) && order.indexOf(key) < order.indexOf(neighbor)) edges.push(`${key}>${neighbor}`)
      }
    }
    return { nodes, edges }
  }

  it('gives the same nodes and edges, in the same order, as the plain search', () => {
    const graph = buildGraph(bigWorld(30, 9, 700, 20261230))
    expect(graph.nodes.size).toBe(300)
    for (const focusKey of [V('v_0'), P('p_0'), V('v_17'), P('p_133'), P('p_269')]) {
      const focus = graph.nodes.get(focusKey)!
      for (const hops of [0, 1, 2, 3, 5, 8]) {
        const hood = neighborhood(graph, focus, hops) as Neighborhood
        const expected = reference(graph, focusKey, hops)
        expect(hood.nodes.map((node) => [node.key, node.distance])).toEqual(expected.nodes)
        expect(hood.edges.map((edge) => `${edge.a}>${edge.b}`)).toEqual(expected.edges)
      }
    }
  })

  it('stays fast with 2,000 nodes and 6,000 structural edges', () => {
    const snapshot = bigWorld(100, 19, 6000, 95)
    const graph = buildGraph(snapshot)
    expect(graph.nodes.size).toBe(2000)
    expect(edgesOf(graph)).toHaveLength(6000)
    const focus = firstVendor(snapshot) as FlowNodeRef
    const focusKey = nodeKey(focus.kind, focus.id)
    /** The quickest of a few runs, so that a pause of the machine does not decide. */
    const quickest = (runs: number, work: () => void): number => {
      let best = Infinity
      for (let i = 0; i < runs; i++) {
        const started = performance.now()
        work()
        best = Math.min(best, performance.now() - started)
      }
      return best
    }
    let hood = neighborhood(graph, focus, 8) as Neighborhood
    let plain = reference(graph, focusKey, 8)
    const elapsed = quickest(5, () => {
      hood = neighborhood(graph, focus, 8) as Neighborhood
    })
    const elapsedPlain = quickest(2, () => {
      plain = reference(graph, focusKey, 8)
    })
    expect(hood.nodes.length).toBeGreaterThan(1900)
    expect(hood.edges.length).toBeGreaterThan(5800)
    // The same answer as the plain search, in the same order.
    expect(hood.nodes.map((node) => [node.key, node.distance])).toEqual(plain.nodes)
    expect(hood.edges.map((edge) => `${edge.a}>${edge.b}`)).toEqual(plain.edges)
    // Measured here: about 3 ms, against 55 ms or more when the position of a
    // node is searched for in the node list. Both bounds are generous.
    expect(elapsed).toBeLessThan(250)
    expect(elapsed * 3).toBeLessThan(elapsedPlain)
  })
})

// ---------------------------------------------------------------- focus

describe('resolveFocus, firstVendor, focusInSnapshot (spec 60 §Focus and hops)', () => {
  const snapshot = worldSnapshot()

  it('the first focus is the first vendor in snapshot order, not in sort order', () => {
    expect(firstVendor(snapshot)).toEqual({ kind: 'vendor', id: 'v_zeta' })
    expect(Object.keys(snapshot.vendors!).sort()[0]).not.toBe('v_zeta')
    expect(resolveFocus(snapshot, null)).toEqual({ kind: 'vendor', id: 'v_zeta' })
  })

  it('there is no focus without a snapshot or without a vendor', () => {
    expect(firstVendor(null)).toBeNull()
    expect(firstVendor({})).toBeNull()
    expect(firstVendor({ vendors: {} })).toBeNull()
    expect(resolveFocus(null, null)).toBeNull()
    expect(resolveFocus(null, { kind: 'vendor', id: 'v_zeta' })).toBeNull()
    expect(resolveFocus({ pops: { pop_m: pop('pop_m') } }, { kind: 'vendor', id: 'v_zeta' })).toBeNull()
    expect(focusInSnapshot(null, { kind: 'vendor', id: 'v_zeta' })).toBe(false)
    expect(focusInSnapshot(snapshot, null)).toBe(false)
  })

  it('a stored focus the snapshot carries is kept, for each kind', () => {
    for (const stored of [
      { kind: 'vendor', id: 'v_shop' },
      { kind: 'product', id: 'p_card' },
      // A product is found under any vendor, not only the first.
      { kind: 'product', id: 'p_acq' },
      { kind: 'product', id: 'p_island' },
      { kind: 'pop', id: 'pop_b' },
      { kind: 'mal', id: 'mal_x' },
    ] as FlowNodeRef[]) {
      expect(focusInSnapshot(snapshot, stored)).toBe(true)
      expect(resolveFocus(snapshot, stored)).toBe(stored)
      // What the snapshot carries, the graph has as a node.
      expect(buildGraph(snapshot).nodes.has(nodeKey(stored.kind, stored.id))).toBe(true)
    }
  })

  it('a stored focus the snapshot does not carry gives the first vendor', () => {
    for (const stored of [
      { kind: 'vendor', id: 'v_gone' },
      { kind: 'product', id: 'p_gone' },
      { kind: 'pop', id: 'pop_gone' },
      { kind: 'mal', id: 'mal_other' },
      // The id is in the snapshot under another kind.
      { kind: 'vendor', id: 'p_card' },
      { kind: 'product', id: 'v_zeta' },
      { kind: 'product', id: 'pop_m' },
      { kind: 'pop', id: 'v_zeta' },
      { kind: 'mal', id: 'pop_m' },
      { kind: 'pop', id: 'mal_x' },
    ] as FlowNodeRef[]) {
      expect(focusInSnapshot(snapshot, stored)).toBe(false)
      expect(resolveFocus(snapshot, stored)).toEqual({ kind: 'vendor', id: 'v_zeta' })
    }
  })

  it('a focus on MAL is lost when the snapshot has no MAL', () => {
    expect(focusInSnapshot({ ...snapshot, mal: null }, { kind: 'mal', id: 'mal_x' })).toBe(false)
    const without = { ...snapshot }
    delete without.mal
    expect(resolveFocus(without, { kind: 'mal', id: 'mal_x' })).toEqual({ kind: 'vendor', id: 'v_zeta' })
  })
})

// ---------------------------------------------------------------- stocks

describe('stocksOf (spec 52 §Neighborhood flows, spec 60 §Clicks, criterion 9)', () => {
  it('a Pop lists cash_in_hand, bank_claim and each link balance and hold, as the snapshot carries them', () => {
    const snapshot = worldSnapshot()
    const source = snapshot.pops!.pop_m
    const links = source.product_links as Payload[]
    const stocks = stocksOf({ kind: 'pop', id: 'pop_m' }, snapshot)
    expect(stocks.map((stock) => stock.key)).toEqual(['cash_in_hand', 'bank_claim', 'link0:balance', 'link0:held'])
    // The very objects of the snapshot: nothing is recomputed.
    expect(stocks[0].value).toBe(source.cash_in_hand)
    expect(stocks[1].value).toBe(source.bank_claim)
    expect(stocks[2].value).toBe(links[0].instrument_balance)
    expect(stocks[3].value).toBe(links[0].held_amount)
    expect(stocks.map((stock) => stock.label)).toEqual(['Cash in hand', 'Bank claim', 'p_card balance', 'p_card held'])
    // Spec 60 §Clicks, after handoff 96: cash in hand and bank claim open
    // their Balances rows; a link stock still opens World / Pops for that Pop.
    const rows = snapshot.containers as ContainerRow[]
    expect(stocks[0].target).toEqual({ kind: 'balances', target: { productId: 'pop_m', row: rowKey(rows[1]) } })
    expect(stocks[1].target).toEqual({ kind: 'balances', target: { productId: 'p_bank', popId: 'pop_m', row: rowKey(rows[3]) } })
    for (const stock of stocks.slice(2)) expect(stock.target).toEqual({ kind: 'pop', popId: 'pop_m' })
    expect(stocks.map((stock) => fmtAmount(stock.value, 2, stock.currency))).toEqual(['500.00 USD', '1,500.00 USD', '77.70 USD', '3.30 USD'])
  })

  it('a Pop field that is null or absent makes no stock; zero does', () => {
    const snapshot: Snapshot = {
      pops: {
        pop_m: pop('pop_m', {
          cash_in_hand: 0,
          bank_claim: null,
          product_links: [
            link('p_one', { instrument_balance: usd('0.00') }),
            link('p_two', { instrument_balance: null, held_amount: 0 }),
            link('p_three'),
            link('p_four', { instrument_balance: 8.5, held_amount: 1.25, available_balance: 7.25 }),
          ],
        }),
        pop_b: pop('pop_b'),
      },
    }
    const stocks = stocksOf({ kind: 'pop', id: 'pop_m' }, snapshot)
    expect(stocks.map((stock) => [stock.key, stock.label, stock.value])).toEqual([
      ['cash_in_hand', 'Cash in hand', 0],
      ['link0:balance', 'p_one balance', { amount: '0.00', currency: 'USD' }],
      ['link1:held', 'p_two held', 0],
      ['link3:balance', 'p_four balance', 8.5],
      ['link3:held', 'p_four held', 1.25],
    ])
    expect(new Set(stocks.map((stock) => stock.key)).size).toBe(stocks.length)
    expect(stocksOf({ kind: 'pop', id: 'pop_b' }, snapshot)).toEqual([])
    expect(stocksOf({ kind: 'pop', id: 'pop_gone' }, snapshot)).toEqual([])
  })

  it('two links of one Pop to one product id keep apart', () => {
    const snapshot: Snapshot = {
      pops: { pop_m: pop('pop_m', { product_links: [link('p_one', { instrument_balance: 1 }), link('p_one', { instrument_balance: 2 })] }) },
    }
    const stocks = stocksOf({ kind: 'pop', id: 'pop_m' }, snapshot)
    expect(stocks.map((stock) => [stock.key, stock.value])).toEqual([
      ['link0:balance', 1],
      ['link1:balance', 2],
    ])
  })

  it('a product lists every container row of its product_id with the row balance and currency, then its held_amount', () => {
    const snapshot = worldSnapshot()
    const rows = snapshot.containers as ContainerRow[]
    const bank = stocksOf({ kind: 'product', id: 'p_bank' }, snapshot)
    // The kind words of spec 60 §Container kinds, not the container ref. This
    // world names no product class, so the bank's own row is plain cash.
    expect(bank.map((stock) => [stock.label, stock.value, stock.currency])).toEqual([
      ['Cash', 10000, 'USD'],
      ['Claim of pop_m · own_funds', 1500, 'USD'],
      ['Claim of p_card · fees', 150, 'USD'],
      // A zero balance is a stock.
      ['Claim of p_card · settlement', 0, 'USD'],
    ])
    expect(bank.map((stock) => stock.value)).toEqual(rows.filter((entry) => entry.product_id === 'p_bank').map((entry) => entry.current_balance))
    // Rows that differ only in holder or in claim_ref can be told apart.
    expect(new Set(bank.map((stock) => stock.label)).size).toBe(bank.length)
    expect(new Set(bank.map((stock) => stock.key)).size).toBe(bank.length)
    // Spec 60 §Clicks: a stock on a product or container opens Accounts / Balances for that product.
    for (const stock of bank) expect(stock.target).toEqual({ kind: 'product', productId: 'p_bank' })

    const card = stocksOf({ kind: 'product', id: 'p_card' }, snapshot)
    expect(card.map((stock) => [stock.key, stock.label, stock.currency])).toEqual([
      ['container6', 'Cash', 'USD'],
      ['container7', 'Instrument balance of pop_m', 'USD'],
      ['held_amount', 'held', null],
    ])
    expect(card[2].value).toBe(snapshot.vendors!.v_zeta.products!.p_card.held_amount)
    for (const stock of card) expect(stock.target).toEqual({ kind: 'product', productId: 'p_card' })
    expect(fmtAmount(card[2].value, 2, card[2].currency)).toBe('12.34 USD')
  })

  it('a container balance is the snapshot value, money object or number, null or absent left out', () => {
    const balance = usd('41.99')
    const snapshot: Snapshot = {
      vendors: vendors({ v_one: [product('p_a')] }),
      containers: [
        row('p_a', 'as_money', { current_balance: balance, currency: 'EUR' }),
        row('p_a', 'as_null', { current_balance: null }),
        { product_id: 'p_a', container_ref: 'absent' },
        row('p_a', 'no_currency', { current_balance: -3.5, currency: undefined }),
        { product_id: 'p_a', current_balance: 2, pop_id: 'pop_old_style' },
        row('p_other', 'elsewhere', { current_balance: 99 }),
      ],
    }
    const stocks = stocksOf({ kind: 'product', id: 'p_a' }, snapshot)
    expect(stocks.map((stock) => [stock.key, stock.label, stock.value, stock.currency])).toEqual([
      // Two plain cash rows of one node: both name their container.
      ['container0', 'Cash · as_money', balance, 'EUR'],
      ['container3', 'Cash · no_currency', -3.5, null],
      // A row that names its Pop in `pop_id` only is that Pop's balance.
      ['container4', 'Instrument balance of pop_old_style', 2, null],
    ])
    expect(stocks[0].value).toBe(balance)
  })

  it('a product without held_amount lists none; null lists none; zero lists one', () => {
    const snapshot: Snapshot = {
      vendors: vendors({ v_one: [product('p_a'), product('p_b', [], { held_amount: null }), product('p_c', [], { held_amount: 0 })] }),
    }
    expect(stocksOf({ kind: 'product', id: 'p_a' }, snapshot)).toEqual([])
    expect(stocksOf({ kind: 'product', id: 'p_b' }, snapshot)).toEqual([])
    expect(stocksOf({ kind: 'product', id: 'p_c' }, snapshot)).toEqual([
      { key: 'held_amount', label: 'held', value: 0, currency: null, target: { kind: 'product', productId: 'p_c' } },
    ])
  })

  it('a container row whose product_id is a Pop id or mal_id is listed under no product node', () => {
    const snapshot = worldSnapshot()
    const graph = buildGraph(snapshot)
    const listed = new Set<number>()
    for (const node of graph.nodes.values()) {
      if (node.kind !== 'product') continue
      for (const stock of stocksOf(node, snapshot)) {
        const match = /^container(\d+)$/.exec(stock.key)
        if (match) listed.add(Number(match[1]))
      }
    }
    const rows = snapshot.containers as ContainerRow[]
    expect([...listed].sort((a, b) => a - b).map((index) => rows[index].product_id)).toEqual(['p_bank', 'p_bank', 'p_bank', 'p_bank', 'p_card', 'p_card'])
    // Also when a vendor lists a product under the id of a Pop or of MAL:
    // that id is the Pop, or MAL (spec 60 §Layers), so the rows are not the product's.
    const clash: Snapshot = {
      vendors: vendors({ v_one: [product('pop_m', [], { held_amount: 6 }), product('mal_x')] }),
      pops: { pop_m: pop('pop_m', { cash_in_hand: 500 }) },
      mal: { mal_id: 'mal_x', container_balance: 900 },
      containers: [row('pop_m', 'cash', { current_balance: 500 }), row('mal_x', 'sink', { current_balance: 900 })],
    }
    expect(stocksOf({ kind: 'product', id: 'pop_m' }, clash).map((stock) => stock.key)).toEqual(['held_amount'])
    expect(stocksOf({ kind: 'product', id: 'mal_x' }, clash)).toEqual([])
    expect(stocksOf({ kind: 'pop', id: 'pop_m' }, clash).map((stock) => [stock.key, stock.value])).toEqual([['cash_in_hand', 500]])
    expect(stocksOf({ kind: 'mal', id: 'mal_x' }, clash).map((stock) => [stock.key, stock.value])).toEqual([['container_balance', 900]])
  })

  it('two vendors listing one product id give one held stock each, with distinct keys', () => {
    const snapshot: Snapshot = {
      vendors: vendors({ v_one: [product('p_shared', [], { held_amount: 1 })], v_two: [product('p_shared', [], { held_amount: 2 })] }),
    }
    const stocks = stocksOf({ kind: 'product', id: 'p_shared' }, snapshot)
    expect(stocks.map((stock) => [stock.key, stock.label, stock.value])).toEqual([
      ['held_amount', 'held', 1],
      ['held_amount:v_two', 'held · v_two', 2],
    ])
  })

  it('MAL lists mal.container_balance, and opens World / Agents with MAL selected', () => {
    const snapshot = worldSnapshot()
    const stocks = stocksOf({ kind: 'mal', id: 'mal_x' }, snapshot)
    expect(stocks).toEqual([
      { key: 'container_balance', label: 'MAL sink', value: { amount: '900.00', currency: 'USD' }, currency: null, target: { kind: 'mal', malId: 'mal_x' } },
    ])
    expect(stocks[0].value).toBe(snapshot.mal!.container_balance)
    // Not the MAL of this snapshot: nothing.
    expect(stocksOf({ kind: 'mal', id: 'mal_other' }, snapshot)).toEqual([])
    expect(stocksOf({ kind: 'mal', id: 'mal_x' }, { mal: { mal_id: 'mal_x' } })).toEqual([])
    expect(stocksOf({ kind: 'mal', id: 'mal_x' }, { mal: { mal_id: 'mal_x', container_balance: null } })).toEqual([])
    expect(stocksOf({ kind: 'mal', id: 'mal_x' }, { mal: { mal_id: 'mal_x', container_balance: 0 } }).map((stock) => stock.value)).toEqual([0])
    expect(stocksOf({ kind: 'mal', id: 'mal_x' }, { mal: null })).toEqual([])
  })

  it('a vendor has no stock of its own, and nothing has one without a snapshot', () => {
    const snapshot = worldSnapshot()
    expect(stocksOf({ kind: 'vendor', id: 'v_zeta' }, snapshot)).toEqual([])
    expect(stocksOf({ kind: 'vendor', id: 'v_bank' }, snapshot)).toEqual([])
    for (const kind of ['vendor', 'product', 'pop', 'mal'] as const) expect(stocksOf({ kind, id: 'p_card' }, null)).toEqual([])
  })

  it('does not change the snapshot', () => {
    const snapshot = worldSnapshot()
    const before = JSON.stringify(snapshot)
    const graph = buildGraph(snapshot)
    for (const node of graph.nodes.values()) stocksOf(node, snapshot)
    expect(JSON.stringify(snapshot)).toBe(before)
  })

  it('popLink finds the link of a Pop to an instrument', () => {
    const snapshot = worldSnapshot()
    expect(popLink(snapshot, 'pop_m', 'p_card')).toBe((snapshot.pops!.pop_m.product_links as Payload[])[0])
    expect(popLink(snapshot, 'pop_m', 'p_shop')).toBeNull()
    expect(popLink(snapshot, 'pop_b', 'p_card')).toBeNull()
    expect(popLink(snapshot, 'pop_gone', 'p_card')).toBeNull()
    expect(popLink(null, 'pop_m', 'p_card')).toBeNull()
  })
})

// ---------------------------------------------------------------- stock labels and Pop stock targets (handoff 96)

/**
 * A world shaped like the default one (spec 52 §Money storage), with invented
 * ids: two issuers whose cards keep customer-funds cash and a balance row per
 * Pop, one bank that is custodian of the banked Pop and correspondent of both
 * issuers (cash, the Pop's claim, a fee claim and a settlement claim of each
 * issuer), a rail and a scheme whose containers are sinks, a product with one
 * plain container, a banked Pop, an unbanked Pop and `MAL`.
 */
function moneyWorld(): Snapshot {
  const card = (id: string) => product(id, ['p_bank', 'p_rail'], { product_class: 'RetailPayment-Card-Prepaid', held_amount: usd('4.00') })
  const held = (id: string, extra: Partial<ContainerRow> = {}) => ({ holder_id: id, pop_id: id, ...extra })
  return {
    tick_id: 3,
    vendors: vendors({
      v_one: [card('p_card_a')],
      v_two: [card('p_card_b')],
      v_bank: [product('p_bank', ['p_rail'], { product_class: 'CustodianProduct' })],
      v_rail: [product('p_rail', [], { product_class: 'SinkProduct' })],
      v_scheme: [product('p_scheme', [], { product_class: 'SinkProduct' })],
      v_plain: [product('p_plain', [], { product_class: 'GenericProduct' })],
    }),
    pops: {
      pop_m: pop('pop_m', {
        cash_in_hand: usd('400.00'),
        bank_claim: usd('1600.00'),
        custodian_product_id: 'p_bank',
        product_links: [
          link('p_card_a', { instrument_balance: usd('70.00'), held_amount: usd('4.00') }),
          link('p_card_b', { instrument_balance: usd('30.00'), held_amount: usd('0.00') }),
        ],
      }),
      pop_u: pop('pop_u', { cash_in_hand: usd('55.00'), bank_claim: usd('0.00'), custodian_product_id: null, product_links: [] }),
    },
    mal: { mal_id: 'mal_x', mal_label: 'Everything Else', container_balance: usd('900.00') },
    containers: [
      /*  0 */ row('mal_x', 'mal_sink_container', { is_sink: true, current_balance: 900 }),
      /*  1 */ row('pop_m', 'pop_cash', { is_sink: false, current_balance: 400 }),
      /*  2 */ row('pop_u', 'pop_cash', { is_sink: false, current_balance: 55 }),
      /*  3 */ row('p_rail', 'rail_settlement_container', { is_sink: true, current_balance: 12 }),
      /*  4 */ row('p_card_a', 'customer_funds_cash_container', { is_sink: false, current_balance: 70 }),
      /*  5 */ row('p_card_a', 'customer_funds_container', held('pop_m', { is_sink: false, current_balance: 70 })),
      /*  6 */ row('p_card_b', 'customer_funds_cash_container', { is_sink: false, current_balance: 30 }),
      /*  7 */ row('p_card_b', 'customer_funds_container', held('pop_m', { is_sink: false, current_balance: 30 })),
      /*  8 */ row('p_bank', 'custodian_cash_container', { is_sink: false, current_balance: 21630 }),
      /*  9 */ row('p_bank', 'deposit_container', held('pop_m', { claim_ref: 'own_funds', is_sink: false, current_balance: 1600 })),
      /* 10 */ row('p_bank', 'deposit_container', { holder_id: 'p_card_a', claim_ref: 'fees', is_sink: false, current_balance: 15 }),
      /* 11 */ row('p_bank', 'deposit_container', { holder_id: 'p_card_a', claim_ref: 'settlement', is_sink: false, current_balance: 10000 }),
      /* 12 */ row('p_bank', 'deposit_container', { holder_id: 'p_card_b', claim_ref: 'fees', is_sink: false, current_balance: 15 }),
      /* 13 */ row('p_bank', 'deposit_container', { holder_id: 'p_card_b', claim_ref: 'settlement', is_sink: false, current_balance: 10000 }),
      /* 14 */ row('p_scheme', 'scheme_settlement_container', { is_sink: true, current_balance: 0 }),
      /* 15 */ row('p_plain', 'float', { is_sink: false, current_balance: 8 }),
    ],
  }
}

const labelsOf = (node: FlowNodeRef, snapshot: Snapshot) => stocksOf(node, snapshot).map((stock) => stock.label)

describe('stocksOf: kind words on every stock (handoff 96 criterion 9, spec 60 §Container kinds)', () => {
  it('labels each container stock of a product with its kind, on a world shaped like the default one', () => {
    const snapshot = moneyWorld()
    // An issuer: its customer-funds cash, the Pop's balance on the instrument, then its holds.
    expect(labelsOf({ kind: 'product', id: 'p_card_a' }, snapshot)).toEqual(['Customer-funds cash', 'Instrument balance of pop_m', 'held'])
    expect(labelsOf({ kind: 'product', id: 'p_card_b' }, snapshot)).toEqual(['Customer-funds cash', 'Instrument balance of pop_m', 'held'])
    // The bank: its cash, the Pop's claim, and each issuer's two claims, told apart by claim ref.
    expect(labelsOf({ kind: 'product', id: 'p_bank' }, snapshot)).toEqual([
      'Custodian cash',
      'Claim of pop_m · own_funds',
      'Claim of p_card_a · fees',
      'Claim of p_card_a · settlement',
      'Claim of p_card_b · fees',
      'Claim of p_card_b · settlement',
    ])
    expect(labelsOf({ kind: 'product', id: 'p_rail' }, snapshot)).toEqual(['Sink'])
    expect(labelsOf({ kind: 'product', id: 'p_scheme' }, snapshot)).toEqual(['Sink'])
    expect(labelsOf({ kind: 'product', id: 'p_plain' }, snapshot)).toEqual(['Cash'])
  })

  it('labels the stocks of a Pop and of MAL with the same words', () => {
    const snapshot = moneyWorld()
    expect(labelsOf({ kind: 'pop', id: 'pop_m' }, snapshot)).toEqual([
      'Cash in hand',
      'Bank claim',
      'p_card_a balance',
      'p_card_a held',
      'p_card_b balance',
      'p_card_b held',
    ])
    expect(labelsOf({ kind: 'pop', id: 'pop_u' }, snapshot)).toEqual(['Cash in hand', 'Bank claim'])
    expect(labelsOf({ kind: 'mal', id: 'mal_x' }, snapshot)).toEqual(['MAL sink'])
    expect(KIND_WORDS.cash_in_hand).toBe('Cash in hand')
    expect(KIND_WORDS.mal_sink).toBe('MAL sink')
  })

  it('says of every container stock what Accounts / Balances says of that row, without the product', () => {
    const snapshot = moneyWorld()
    const rows = snapshot.containers as ContainerRow[]
    const words = Object.values(KIND_WORDS)
    let checked = 0
    for (const node of buildGraph(snapshot).nodes.values()) {
      for (const stock of stocksOf(node, snapshot)) {
        const match = /^container(\d+)$/.exec(stock.key)
        if (!match) continue
        const described = describeContainer(rows[Number(match[1])], snapshot)
        expect(stock.label).toBe(stockLabel(described))
        // The Balances statement of the row begins with the stock's label.
        expect(containerStatement(described).startsWith(stock.label)).toBe(true)
        expect(words.some((word) => stock.label === word || stock.label.startsWith(`${word} of `))).toBe(true)
        // No container ref is the label any more.
        expect(stock.label).not.toContain(rows[Number(match[1])].container_ref as string)
        checked += 1
      }
    }
    // Every row of a vendor product: all but the Pop and MAL rows.
    expect(checked).toBe(13)
  })

  it('keeps the values, keys, order, currencies and product targets it had', () => {
    const snapshot = moneyWorld()
    const rows = snapshot.containers as ContainerRow[]
    const bank = stocksOf({ kind: 'product', id: 'p_bank' }, snapshot)
    expect(bank.map((stock) => stock.key)).toEqual(['container8', 'container9', 'container10', 'container11', 'container12', 'container13'])
    expect(bank.map((stock) => stock.value)).toEqual(rows.slice(8, 14).map((entry) => entry.current_balance))
    for (const stock of bank) {
      expect(stock.currency).toBe('USD')
      expect(stock.target).toEqual({ kind: 'product', productId: 'p_bank' })
    }
    const card = stocksOf({ kind: 'product', id: 'p_card_a' }, snapshot)
    expect(card.map((stock) => [stock.key, stock.value])).toEqual([
      ['container4', 70],
      ['container5', 70],
      ['held_amount', { amount: '4.00', currency: 'USD' }],
    ])
    for (const stock of card) expect(stock.target).toEqual({ kind: 'product', productId: 'p_card_a' })
  })

  it('two rows of one node that would read the same both name their container', () => {
    const snapshot = moneyWorld()
    snapshot.containers = [
      ...(snapshot.containers as ContainerRow[]),
      /* 16 */ row('p_plain', 'reserve', { current_balance: 2 }),
      /* 17 */ row('p_bank', 'second_vault', { current_balance: 5 }),
      /* 18 */ row('p_rail', 'second_sink', { is_sink: true, current_balance: 1 }),
      /* 19 */ row('p_card_a', 'second_funds', { holder_id: 'pop_m', pop_id: 'pop_m', current_balance: 3 }),
      /* 20 */ row('p_bank', 'second_deposits', { holder_id: 'p_card_a', claim_ref: 'fees', current_balance: 6 }),
    ]
    expect(stocksOf({ kind: 'product', id: 'p_plain' }, snapshot).map((stock) => [stock.key, stock.label, stock.value])).toEqual([
      ['container15', 'Cash · float', 8],
      ['container16', 'Cash · reserve', 2],
    ])
    expect(labelsOf({ kind: 'product', id: 'p_rail' }, snapshot)).toEqual(['Sink · rail_settlement_container', 'Sink · second_sink'])
    expect(labelsOf({ kind: 'product', id: 'p_card_a' }, snapshot)).toEqual([
      'Customer-funds cash',
      'Instrument balance of pop_m · customer_funds_container',
      'Instrument balance of pop_m · second_funds',
      'held',
    ])
    // Only the rows that collide name their container; the others keep the short label.
    expect(labelsOf({ kind: 'product', id: 'p_bank' }, snapshot)).toEqual([
      'Custodian cash · custodian_cash_container',
      'Claim of pop_m · own_funds',
      'Claim of p_card_a · fees · deposit_container',
      'Claim of p_card_a · settlement',
      'Claim of p_card_b · fees',
      'Claim of p_card_b · settlement',
      'Custodian cash · second_vault',
      'Claim of p_card_a · fees · second_deposits',
    ])
    for (const id of ['p_plain', 'p_rail', 'p_card_a', 'p_bank']) {
      const labels = labelsOf({ kind: 'product', id }, snapshot)
      expect(new Set(labels).size).toBe(labels.length)
    }
    // A row that carries no container ref still gets a word for it.
    const bare: Snapshot = {
      vendors: vendors({ v_one: [product('p_a')] }),
      containers: [row('p_a', 'named'), { product_id: 'p_a', current_balance: 2 }],
    }
    expect(labelsOf({ kind: 'product', id: 'p_a' }, bare)).toEqual(['Cash · named', 'Cash · (container)'])
  })

  it('a kind is read from the snapshot: the same row reads differently in another world', () => {
    const snapshot = moneyWorld()
    // The bank is no custodian here, and the issuer's cash row has another ref.
    snapshot.vendors!.v_bank.products!.p_bank.product_class = 'GenericProduct'
    ;(snapshot.containers as ContainerRow[])[4].container_ref = 'operating_cash'
    expect(labelsOf({ kind: 'product', id: 'p_bank' }, snapshot)[0]).toBe('Cash')
    expect(labelsOf({ kind: 'product', id: 'p_card_a' }, snapshot)[0]).toBe('Cash')
    // A sink of a custodian is a sink, not custodian cash.
    const sinking = moneyWorld()
    ;(sinking.containers as ContainerRow[])[8].is_sink = true
    expect(labelsOf({ kind: 'product', id: 'p_bank' }, sinking)[0]).toBe('Sink')
  })
})

describe('stocksOf: where a Pop stock opens (handoff 96 criterion 9, spec 60 §Container kinds, Links)', () => {
  const targetOf = (snapshot: Snapshot, popId: string, key: string) =>
    stocksOf({ kind: 'pop', id: popId }, snapshot).find((stock) => stock.key === key)?.target

  it('cash in hand opens the Balances row the World / Pops link opens', () => {
    const snapshot = moneyWorld()
    const rows = snapshot.containers as ContainerRow[]
    for (const [popId, index] of [
      ['pop_m', 1],
      ['pop_u', 2],
    ] as const) {
      const target = targetOf(snapshot, popId, 'cash_in_hand')
      expect(target).toEqual({ kind: 'balances', target: popCashTarget(snapshot, popId) })
      expect(target).toEqual({ kind: 'balances', target: { productId: popId, row: rowKey(rows[index]) } })
    }
  })

  it('bank claim opens the custodian Balances row for that Pop', () => {
    const snapshot = moneyWorld()
    const rows = snapshot.containers as ContainerRow[]
    const target = targetOf(snapshot, 'pop_m', 'bank_claim')
    expect(target).toEqual({ kind: 'balances', target: popClaimTarget(snapshot, 'pop_m') })
    expect(target).toEqual({ kind: 'balances', target: { productId: 'p_bank', popId: 'pop_m', row: rowKey(rows[9]) } })
  })

  it('a Pop with no custodian keeps World / Pops for bank claim, and one with no cash row keeps it for cash in hand', () => {
    const snapshot = moneyWorld()
    expect(popClaimTarget(snapshot, 'pop_u')).toBeNull()
    expect(targetOf(snapshot, 'pop_u', 'bank_claim')).toEqual({ kind: 'pop', popId: 'pop_u' })
    snapshot.containers = (snapshot.containers as ContainerRow[]).filter((entry) => entry.product_id !== 'pop_u')
    expect(popCashTarget(snapshot, 'pop_u')).toBeNull()
    expect(targetOf(snapshot, 'pop_u', 'cash_in_hand')).toEqual({ kind: 'pop', popId: 'pop_u' })
    // No container list at all.
    delete snapshot.containers
    expect(targetOf(snapshot, 'pop_m', 'cash_in_hand')).toEqual({ kind: 'pop', popId: 'pop_m' })
    // The custodian is still named, so the claim stock still opens Balances on it, with no one row.
    expect(targetOf(snapshot, 'pop_m', 'bank_claim')).toEqual({ kind: 'balances', target: { productId: 'p_bank', popId: 'pop_m', row: undefined } })
  })

  it('names no row when several rows answer: Balances stays on the product, or on the custodian for that Pop', () => {
    const snapshot = moneyWorld()
    snapshot.containers = [
      ...(snapshot.containers as ContainerRow[]),
      row('pop_m', 'second_cash', { current_balance: 1 }),
      row('p_bank', 'deposit_container', { holder_id: 'pop_m', pop_id: 'pop_m', claim_ref: 'savings', current_balance: 1 }),
    ]
    expect(targetOf(snapshot, 'pop_m', 'cash_in_hand')).toEqual({ kind: 'balances', target: { productId: 'pop_m', row: undefined } })
    expect(targetOf(snapshot, 'pop_m', 'bank_claim')).toEqual({ kind: 'balances', target: { productId: 'p_bank', popId: 'pop_m', row: undefined } })
  })

  it('every other stock keeps its handoff 95 target', () => {
    const snapshot = moneyWorld()
    const pop = stocksOf({ kind: 'pop', id: 'pop_m' }, snapshot)
    expect(pop.slice(2).map((stock) => [stock.key, stock.target])).toEqual([
      ['link0:balance', { kind: 'pop', popId: 'pop_m' }],
      ['link0:held', { kind: 'pop', popId: 'pop_m' }],
      ['link1:balance', { kind: 'pop', popId: 'pop_m' }],
      ['link1:held', { kind: 'pop', popId: 'pop_m' }],
    ])
    for (const id of ['p_card_a', 'p_card_b', 'p_bank', 'p_rail', 'p_scheme', 'p_plain']) {
      for (const stock of stocksOf({ kind: 'product', id }, snapshot)) expect(stock.target).toEqual({ kind: 'product', productId: id })
    }
    expect(stocksOf({ kind: 'mal', id: 'mal_x' }, snapshot).map((stock) => stock.target)).toEqual([{ kind: 'mal', malId: 'mal_x' }])
  })

  it('the figures are the snapshot fields, whatever the stock opens', () => {
    const snapshot = moneyWorld()
    const source = snapshot.pops!.pop_m
    const stocks = stocksOf({ kind: 'pop', id: 'pop_m' }, snapshot)
    expect(stocks[0].value).toBe(source.cash_in_hand)
    expect(stocks[1].value).toBe(source.bank_claim)
    expect(stocks.map((stock) => fmtAmount(stock.value, 2, stock.currency))).toEqual([
      '400.00 USD',
      '1,600.00 USD',
      '70.00 USD',
      '4.00 USD',
      '30.00 USD',
      '0.00 USD',
    ])
    const before = JSON.stringify(snapshot)
    for (const node of buildGraph(snapshot).nodes.values()) stocksOf(node, snapshot)
    expect(JSON.stringify(snapshot)).toBe(before)
  })
})

// ---------------------------------------------------------------- flows of the tick

let nextLine = 1

/** One held line: `{ id, seq, tick, event, data, text, tone, ts }`. */
function line(event: string, tick: number, data: Payload): LogEntry {
  const id = nextLine++
  return { id, seq: id, tick, event, data: { tick_id: tick, ...data }, text: `${event} ${id}`, tone: 'text', ts: '00:00:00' }
}

interface Ends {
  /** `source_product_id`, `destination_product_id` */
  sp?: string | null
  dp?: string | null
  /** `source_holder_id`, `destination_holder_id` */
  sh?: string | null
  dh?: string | null
}

function transfer(tick: number, amount: unknown, ends: Ends, extra: Payload = {}): LogEntry {
  return line('value_transfer_event', tick, {
    amount,
    status: 'executed',
    source_product_id: ends.sp ?? null,
    destination_product_id: ends.dp ?? null,
    source_holder_id: ends.sh ?? null,
    destination_holder_id: ends.dh ?? null,
    ...extra,
  })
}

interface Parties {
  payer?: string | null
  debtor?: string | null
  beneficiary?: string | null
  creditor?: string | null
}

function resolution(tick: number, amount: unknown, parties: Parties, extra: Payload = {}): LogEntry {
  return line('settlement_resolution_event', tick, {
    settled_amount: amount,
    final_status: 'paid',
    payer_product_id: parties.payer ?? null,
    debtor_agent_id: parties.debtor ?? null,
    beneficiary_product_id: parties.beneficiary ?? null,
    creditor_agent_id: parties.creditor ?? null,
    ...extra,
  })
}

function intent(tick: number, from: string, to: string, intentId: string, amount: unknown, extra: Payload = {}): LogEntry {
  return line('transaction_intent_event', tick, { product_id: from, destination_product_id: to, intent_id: intentId, amount, status: 'executed', ...extra })
}

function absorb(tick: number, popId: string, amount: unknown, extra: Payload = {}): LogEntry {
  return line('action_outcome', tick, { intent_kind: 'Absorb', pop_id: popId, successful_total_amount: amount, ...extra })
}

const NONE: TickEvents = { accounts: [], books: [], pipeline: [], logs: [] }
const TICK = 7

describe('tickFlows (spec 60 §Layers, spec 52 §Neighborhood flows)', () => {
  const graph = buildGraph(worldSnapshot())
  const everything: ReadonlySet<string> = new Set(graph.nodes.keys())
  const without = (...keys: string[]): Set<string> => new Set([...graph.nodes.keys()].filter((key) => !keys.includes(key)))
  const brief = (edges: FlowEdge[]) => edges.map((edge) => [edge.from, edge.to, edge.amount, edge.currency, edge.count])

  it('has no flow without events', () => {
    const flows = tickFlows(graph, everything, TICK, NONE)
    expect(flows.money).toEqual([])
    expect(flows.settlement).toEqual([])
    expect(flows.messages).toEqual([])
    expect(flows.absorbed.size).toBe(0)
  })

  describe('money', () => {
    const money = (accounts: LogEntry[], shown: ReadonlySet<string> = everything, tick = TICK) => tickFlows(graph, shown, tick, { ...NONE, accounts }).money

    it('sums the transfers of the tick per ordered pair of ends', () => {
      const edges = money([
        transfer(TICK, usd('10.10'), { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, usd('20.20'), { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, usd('5.00'), { sp: 'p_card', dp: 'p_rail' }),
        transfer(TICK, usd('0.70'), { sp: 'p_rail', dp: 'p_card' }),
      ])
      expect(edges).toEqual([
        { layer: 'money', from: P('p_rail'), to: P('p_card'), amount: 31, currency: 'USD', count: 3, fromByProduct: true, toByProduct: true },
        // The other direction is an edge of its own.
        { layer: 'money', from: P('p_card'), to: P('p_rail'), amount: 5, currency: 'USD', count: 1, fromByProduct: true, toByProduct: true },
      ])
    })

    it('records for each end whether it is the product of that side on every transfer the figure sums', () => {
      const ends = (edges: FlowEdge[]) => edges.map((edge) => [edge.from, edge.to, edge.amount, edge.count, edge.fromByProduct, edge.toByProduct])
      // Both ends by product id.
      expect(ends(money([transfer(TICK, usd('1.00'), { sp: 'p_card', dp: 'p_rail' })]))).toEqual([[P('p_card'), P('p_rail'), 1, 1, true, true]])
      // The paying end by holder id: the card's claim at the bank pays the rail.
      // No field of the transfer names the card as a product.
      expect(ends(money([transfer(TICK, usd('2.00'), { sh: 'p_card', sp: 'p_bank', dp: 'p_rail' })]))).toEqual([
        [P('p_card'), P('p_rail'), 2, 1, false, true],
      ])
      // The receiving end by holder id: the rail pays into that claim.
      expect(ends(money([transfer(TICK, usd('3.00'), { sp: 'p_rail', dh: 'p_card', dp: 'p_bank' })]))).toEqual([
        [P('p_rail'), P('p_card'), 3, 1, true, false],
      ])
      // Holder rows at both ends, a Pop's among them.
      expect(ends(money([transfer(TICK, usd('4.00'), { sh: 'p_card', sp: 'p_bank', dh: 'pop_m', dp: 'p_card' })]))).toEqual([
        [P('p_card'), POP('pop_m'), 4, 1, false, false],
      ])
      // A mix on one edge: one transfer through a holder id is enough, whichever comes first.
      const byProduct = () => transfer(TICK, usd('0.50'), { sp: 'p_card', dp: 'p_rail' })
      const byHolder = () => transfer(TICK, usd('12.50'), { sh: 'p_card', sp: 'p_bank', dp: 'p_rail' })
      expect(ends(money([byProduct(), byHolder(), byProduct()]))).toEqual([[P('p_card'), P('p_rail'), 13.5, 3, false, true]])
      expect(ends(money([byHolder(), byProduct()]))).toEqual([[P('p_card'), P('p_rail'), 13, 2, false, true]])
      // Each direction and each currency is an edge of its own, with its own answer.
      expect(
        ends(
          money([
            byHolder(),
            transfer(TICK, usd('7.00'), { sp: 'p_rail', dp: 'p_card' }),
            transfer(TICK, { amount: '9.00', currency: 'EUR' }, { sp: 'p_card', dp: 'p_rail' }),
          ]),
        ),
      ).toEqual([
        [P('p_card'), P('p_rail'), 12.5, 1, false, true],
        [P('p_rail'), P('p_card'), 7, 1, true, true],
        [P('p_card'), P('p_rail'), 9, 1, true, true],
      ])
      // A holder that is not shown leaves the end at the row's product: by product id.
      expect(ends(money([transfer(TICK, usd('5.00'), { sh: 'pop_m', sp: 'p_bank', dp: 'p_rail' })], without(POP('pop_m'))))).toEqual([
        [P('p_bank'), P('p_rail'), 5, 1, true, true],
      ])
      // A failed transfer through a holder id is not summed and decides nothing.
      expect(ends(money([byProduct(), transfer(TICK, usd('99.00'), { sh: 'p_card', sp: 'p_bank', dp: 'p_rail' }, { status: 'failed' })]))).toEqual([
        [P('p_card'), P('p_rail'), 0.5, 1, true, true],
      ])
      // A holder id that is the row's own product id names the product all the same.
      expect(ends(money([transfer(TICK, usd('6.00'), { sh: 'p_card', sp: 'p_card', dp: 'p_rail' })]))).toEqual([
        [P('p_card'), P('p_rail'), 6, 1, true, true],
      ])
    })

    it('only a money edge says whether its ends are products of its transfers', () => {
      const flows = tickFlows(graph, everything, TICK, {
        ...NONE,
        books: [resolution(TICK, usd('1.00'), { payer: 'p_card', beneficiary: 'p_rail' })],
        pipeline: [intent(TICK, 'p_card', 'p_rail', 'Load', usd('1.00'))],
      })
      for (const edge of [...flows.settlement, ...flows.messages]) {
        expect(edge).not.toHaveProperty('fromByProduct')
        expect(edge).not.toHaveProperty('toByProduct')
      }
      expect(flows.settlement).toHaveLength(1)
      expect(flows.messages).toHaveLength(1)
    })

    it('reads only the events of the given tick', () => {
      const accounts = [
        transfer(6, usd('1000.00'), { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, usd('1.00'), { sp: 'p_rail', dp: 'p_card' }),
        transfer(8, usd('2000.00'), { sp: 'p_rail', dp: 'p_card' }),
      ]
      expect(brief(money(accounts))).toEqual([[P('p_rail'), P('p_card'), 1, 'USD', 1]])
      expect(brief(money(accounts, everything, 6))).toEqual([[P('p_rail'), P('p_card'), 1000, 'USD', 1]])
      expect(money(accounts, everything, 9)).toEqual([])
      // The tick is the payload's tick_id (spec 52), not where the line sits.
      const moved = { ...transfer(TICK, usd('3.00'), { sp: 'p_rail', dp: 'p_card' }), tick: 99 }
      expect(brief(money([moved]))).toEqual([[P('p_rail'), P('p_card'), 3, 'USD', 1]])
      expect(money([moved], everything, 99)).toEqual([])
    })

    it('leaves out a failed transfer, and counts every other status', () => {
      const edges = money([
        transfer(TICK, usd('1.00'), { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, usd('500.00'), { sp: 'p_rail', dp: 'p_card' }, { status: 'failed', reason_code: 'insufficient_funds' }),
        transfer(TICK, usd('2.00'), { sp: 'p_rail', dp: 'p_card' }, { status: 'scheduled' }),
        transfer(TICK, usd('4.00'), { sp: 'p_rail', dp: 'p_card' }, { status: undefined }),
      ])
      expect(brief(edges)).toEqual([[P('p_rail'), P('p_card'), 7, 'USD', 3]])
      expect(money([transfer(TICK, usd('500.00'), { sp: 'p_rail', dp: 'p_card' }, { status: 'failed' })])).toEqual([])
    })

    it('reads only value_transfer_event lines of the Accounts list', () => {
      const data = { amount: usd('9.00'), status: 'executed', source_product_id: 'p_rail', destination_product_id: 'p_card' }
      const other = line('posting_entry_event', TICK, data)
      const notice: LogEntry = { id: 0, seq: null, tick: TICK, event: null, data: null, text: 'a client notice', tone: 'muted', ts: '00:00:00' }
      expect(money([other, notice])).toEqual([])
      const real = line('value_transfer_event', TICK, data)
      expect(tickFlows(graph, everything, TICK, { accounts: [], books: [real], pipeline: [real], logs: [real] }).money).toEqual([])
      expect(brief(money([real]))).toEqual([[P('p_rail'), P('p_card'), 9, 'USD', 1]])
    })

    it('an end is its holder when that holder is a shown Pop or a shown product, else its product', () => {
      const accounts = [
        // The Pop's deposit row at the bank pays the rail.
        transfer(TICK, usd('40.00'), { sh: 'pop_m', sp: 'p_bank', dp: 'p_rail' }),
        // The card's claim at the bank receives from the rail.
        transfer(TICK, usd('30.00'), { sp: 'p_rail', dh: 'p_card', dp: 'p_bank' }),
        // The Pop's balance row at the card.
        transfer(TICK, usd('6.00'), { sp: 'p_bank', dh: 'pop_m', dp: 'p_card' }),
      ]
      expect(brief(money(accounts))).toEqual([
        [POP('pop_m'), P('p_rail'), 40, 'USD', 1],
        [P('p_rail'), P('p_card'), 30, 'USD', 1],
        [P('p_bank'), POP('pop_m'), 6, 'USD', 1],
      ])
      // The Pop is not shown: its ends are the products of those rows.
      expect(brief(money(accounts, without(POP('pop_m'))))).toEqual([
        [P('p_bank'), P('p_rail'), 40, 'USD', 1],
        [P('p_rail'), P('p_card'), 30, 'USD', 1],
        [P('p_bank'), P('p_card'), 6, 'USD', 1],
      ])
      // The holder product is not shown: that end is the bank.
      expect(brief(money(accounts, without(P('p_card'))))).toEqual([
        [POP('pop_m'), P('p_rail'), 40, 'USD', 1],
        [P('p_rail'), P('p_bank'), 30, 'USD', 1],
        [P('p_bank'), POP('pop_m'), 6, 'USD', 1],
      ])
    })

    it('a holder that is neither a Pop nor a product leaves the end at its product', () => {
      const edges = money([
        transfer(TICK, usd('1.00'), { sh: 'v_zeta', sp: 'p_bank', dp: 'p_rail' }),
        transfer(TICK, usd('2.00'), { sh: 'nobody', sp: 'p_bank', dp: 'p_rail' }),
        transfer(TICK, usd('4.00'), { sh: 'mal_x', sp: 'p_bank', dh: '', dp: 'p_rail' }),
      ])
      expect(brief(edges)).toEqual([[P('p_bank'), P('p_rail'), 7, 'USD', 3]])
    })

    it('a product id that equals a Pop id is that Pop; one that equals mal_id is MAL', () => {
      const edges = money([
        // The Pop's own cash container pays the rail; the bank row pays MAL.
        transfer(TICK, usd('15.00'), { sp: 'pop_m', dp: 'p_rail' }),
        transfer(TICK, usd('90.00'), { sh: 'pop_m', sp: 'p_bank', dp: 'mal_x' }),
        transfer(TICK, usd('8.00'), { sp: 'pop_b', dp: 'mal_x' }),
      ])
      expect(brief(edges)).toEqual([
        [POP('pop_m'), P('p_rail'), 15, 'USD', 1],
        [POP('pop_m'), MAL('mal_x'), 90, 'USD', 1],
        [POP('pop_b'), MAL('mal_x'), 8, 'USD', 1],
      ])
      // With the Pop not shown, its cash container is no shown node: no edge.
      expect(brief(money([transfer(TICK, usd('15.00'), { sp: 'pop_m', dp: 'p_rail' })], without(POP('pop_m'))))).toEqual([])
    })

    it('draws nothing for an end the event does not name, or one that is not shown', () => {
      const accounts = [
        // A backing-cash movement names one side only.
        transfer(TICK, usd('1.00'), { sp: 'p_bank' }, { backing_of_transfer_id: 'x1' }),
        transfer(TICK, usd('1.00'), { dp: 'p_bank' }, { backing_of_transfer_id: 'x2' }),
        transfer(TICK, usd('1.00'), {}),
        transfer(TICK, usd('1.00'), { sp: '', dp: 'p_bank' }),
        transfer(TICK, usd('1.00'), { sp: 'p_unknown', dp: 'p_bank' }),
        // A vendor id is no product id.
        transfer(TICK, usd('1.00'), { sp: 'v_zeta', dp: 'p_bank' }),
        // A holder alone does not name the end's product... but it is a shown Pop.
        transfer(TICK, usd('2.00'), { sh: 'pop_m', dp: 'p_bank' }),
      ]
      expect(brief(money(accounts))).toEqual([[POP('pop_m'), P('p_bank'), 2, 'USD', 1]])
      const both = [transfer(TICK, usd('3.00'), { sp: 'p_rail', dp: 'p_card' })]
      expect(money(both, without(P('p_rail')))).toEqual([])
      expect(money(both, without(P('p_card')))).toEqual([])
      expect(money(both, new Set())).toEqual([])
      expect(brief(money(both, new Set([P('p_rail'), P('p_card')])))).toEqual([[P('p_rail'), P('p_card'), 3, 'USD', 1]])
    })

    it('counts a backing-cash movement whose two ends are named, like any transfer', () => {
      const edges = money([
        transfer(TICK, usd('25.00'), { sp: 'p_bank', dp: 'p_card' }, { backing_of_transfer_id: 'xfer_1', transfer_id: 'xfer_1_cash' }),
        transfer(TICK, usd('25.00'), { sp: 'p_bank', dp: 'p_card' }),
      ])
      expect(brief(edges)).toEqual([[P('p_bank'), P('p_card'), 50, 'USD', 2]])
    })

    it('a flow whose two ends are one node is not drawn', () => {
      const accounts = [
        // From one claim of the card at the bank to another.
        transfer(TICK, usd('11.00'), { sh: 'p_card', sp: 'p_bank', dh: 'p_card', dp: 'p_bank' }),
        transfer(TICK, usd('12.00'), { sp: 'p_bank', dp: 'p_bank' }),
        // The Pop's row at the card to the card's own cash: Pop to card while the Pop is shown.
        transfer(TICK, usd('13.00'), { sh: 'pop_m', sp: 'p_card', dp: 'p_card' }),
      ]
      expect(brief(money(accounts))).toEqual([[POP('pop_m'), P('p_card'), 13, 'USD', 1]])
      // With the Pop not shown both ends are the card: nothing.
      expect(money(accounts, without(POP('pop_m')))).toEqual([])
    })

    it('keeps currencies apart', () => {
      const edges = money([
        transfer(TICK, usd('1.00'), { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, { amount: '2.00', currency: 'EUR' }, { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, usd('4.00'), { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, 8, { sp: 'p_rail', dp: 'p_card' }),
      ])
      expect(brief(edges)).toEqual([
        [P('p_rail'), P('p_card'), 5, 'USD', 2],
        [P('p_rail'), P('p_card'), 2, 'EUR', 1],
        [P('p_rail'), P('p_card'), 8, null, 1],
      ])
    })

    it('leaves out a transfer whose amount has no number', () => {
      const edges = money([
        transfer(TICK, null, { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, undefined, { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, { amount: '', currency: 'USD' }, { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, { amount: 'n/a', currency: 'USD' }, { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, { currency: 'USD' }, { sp: 'p_rail', dp: 'p_card' }),
      ])
      expect(edges).toEqual([])
    })

    it('a zero transfer is still a flow of the tick', () => {
      expect(brief(money([transfer(TICK, usd('0.00'), { sp: 'p_rail', dp: 'p_card' })]))).toEqual([[P('p_rail'), P('p_card'), 0, 'USD', 1]])
    })

    it('sums string amounts exactly: 0.10 and 0.20 are 0.30', () => {
      const edges = money([transfer(TICK, usd('0.10'), { sp: 'p_rail', dp: 'p_card' }), transfer(TICK, usd('0.20'), { sp: 'p_rail', dp: 'p_card' })])
      // A float sum gives 0.30000000000000004.
      expect(edges[0].amount).toBe(0.3)
    })

    it('sums 250 amounts to the cent, with no drift', () => {
      const accounts: LogEntry[] = []
      for (let i = 0; i < 250; i++) accounts.push(transfer(TICK, usd(i % 2 ? '0.10' : '0.20'), { sp: 'p_rail', dp: 'p_card' }))
      const [edge] = money(accounts)
      expect(edge.count).toBe(250)
      expect(edge.amount).toBe(37.5)
      expect(fmtAmount(edge.amount, 2, edge.currency)).toBe('37.50 USD')
    })

    it('sums 600 varied amounts to the cent: the figure is the sum in minor units', () => {
      let state = 9501
      const random = () => {
        state = (state * 1103515245 + 12345) % 2147483648
        return state / 2147483648
      }
      for (const scale of [1e4, 1e9, 1e12]) {
        const accounts: LogEntry[] = []
        let cents = 0
        let float = 0
        for (let i = 0; i < 600; i++) {
          const value = Math.floor(random() * scale)
          cents += value
          const amount = `${Math.floor(value / 100)}.${String(value % 100).padStart(2, '0')}`
          float += Number(amount)
          accounts.push(transfer(TICK, usd(amount), { sp: 'p_rail', dp: 'p_card' }))
        }
        const exact = `${Math.floor(cents / 100)}.${String(cents % 100).padStart(2, '0')}`
        const [edge] = money(accounts)
        expect(edge.amount).toBe(Number(exact))
        expect(fmtAmount(edge.amount, 2, edge.currency)).toBe(fmtAmount({ amount: exact, currency: 'USD' }, 2))
        // The fixture is one where adding floats does drift.
        if (scale === 1e4) expect(float).not.toBe(Number(exact))
      }
    })

    it('sums amounts of mixed form: bare numbers, scales, signs', () => {
      const pair: Ends = { sp: 'p_rail', dp: 'p_card' }
      expect(money([transfer(TICK, 0.1, pair), transfer(TICK, 0.2, pair)])[0].amount).toBe(0.3)
      expect(money([transfer(TICK, usd('1.5'), pair), transfer(TICK, usd('0.25'), pair), transfer(TICK, usd('2'), pair)])[0].amount).toBe(3.75)
      expect(money([transfer(TICK, usd('0.001'), pair), transfer(TICK, usd('0.002'), pair), transfer(TICK, usd('10'), pair)])[0].amount).toBe(10.003)
      expect(money([transfer(TICK, usd('5.00'), pair), transfer(TICK, usd('-1.25'), pair), transfer(TICK, usd('+0.05'), pair)])[0].amount).toBe(3.8)
      expect(money([transfer(TICK, usd('1.00'), pair), transfer(TICK, usd('-1.00'), pair)])[0].amount).toBe(0)
      expect(money([transfer(TICK, usd('-0.10'), pair), transfer(TICK, usd('-0.20'), pair)])[0].amount).toBe(-0.3)
      expect(money([transfer(TICK, usd(' 7.25 '), pair), transfer(TICK, { amount: 0.75, currency: 'USD' }, pair)])[0].amount).toBe(8)
      // A value written with an exponent is still added.
      expect(money([transfer(TICK, usd('1e2'), pair), transfer(TICK, usd('0.50'), pair)])[0].amount).toBe(100.5)
      expect(money([transfer(TICK, 1e21, pair), transfer(TICK, 1e21, pair)])[0].amount).toBe(2e21)
      expect(money([transfer(TICK, usd('123456789012345.67'), pair), transfer(TICK, usd('0.01'), pair)])[0].amount).toBe(Number('123456789012345.68'))
    })

    it('gives the same edges for the same events, whatever else the lists hold', () => {
      const accounts = [
        transfer(TICK, usd('1.00'), { sp: 'p_rail', dp: 'p_card' }),
        transfer(TICK, usd('2.00'), { sh: 'pop_m', sp: 'p_bank', dp: 'p_rail' }),
      ]
      const first = money(accounts)
      const second = money([transfer(3, usd('9.00'), { sp: 'p_rail', dp: 'p_card' }), ...accounts, transfer(8, usd('9.00'), { sp: 'p_rail', dp: 'p_card' })])
      expect(second).toEqual(first)
      // Nothing is kept between calls.
      expect(money(accounts)).toEqual(first)
    })
  })

  describe('settlement', () => {
    const settled = (books: LogEntry[], shown: ReadonlySet<string> = everything, tick = TICK) => tickFlows(graph, shown, tick, { ...NONE, books }).settlement

    it('draws each paid resolution of the tick from payer to creditor, with settled_amount', () => {
      const edges = settled([resolution(TICK, usd('64.00'), { payer: 'p_card', debtor: 'v_zeta', beneficiary: 'p_rail', creditor: 'v_rail' }, { residual_amount: usd('900.00') })])
      expect(edges).toEqual([{ layer: 'settlement', from: P('p_card'), to: P('p_rail'), amount: 64, currency: 'USD', count: 1 }])
    })

    it('reads final_status paid only', () => {
      const parties: Parties = { payer: 'p_card', beneficiary: 'p_rail' }
      const books = [
        resolution(TICK, usd('1.00'), parties),
        resolution(TICK, usd('100.00'), parties, { final_status: 'failed' }),
        resolution(TICK, usd('100.00'), parties, { final_status: 'partial' }),
        resolution(TICK, usd('100.00'), parties, { final_status: 'pending' }),
        resolution(TICK, usd('100.00'), parties, { final_status: undefined, mode: 'paid', status: 'paid' }),
      ]
      expect(brief(settled(books))).toEqual([[P('p_card'), P('p_rail'), 1, 'USD', 1]])
    })

    it('reads only the given tick, and only settlement_resolution_event lines of the Books list', () => {
      const parties: Parties = { payer: 'p_card', beneficiary: 'p_rail' }
      const books = [resolution(6, usd('100.00'), parties), resolution(TICK, usd('2.00'), parties), resolution(8, usd('100.00'), parties)]
      expect(brief(settled(books))).toEqual([[P('p_card'), P('p_rail'), 2, 'USD', 1]])
      const invoice = line('invoice_transaction_event', TICK, { ...books[1].data, tick_id: TICK })
      expect(settled([invoice])).toEqual([])
      expect(tickFlows(graph, everything, TICK, { ...NONE, accounts: [books[1]], pipeline: [books[1]], logs: [books[1]] }).settlement).toEqual([])
    })

    it('the payer end is payer_product_id when shown, otherwise debtor_agent_id', () => {
      const books = [resolution(TICK, usd('5.00'), { payer: 'p_card', debtor: 'v_zeta', beneficiary: 'p_rail', creditor: 'v_rail' })]
      expect(brief(settled(books))).toEqual([[P('p_card'), P('p_rail'), 5, 'USD', 1]])
      expect(brief(settled(books, without(P('p_card'))))).toEqual([[V('v_zeta'), P('p_rail'), 5, 'USD', 1]])
      // Neither is shown: no edge.
      expect(settled(books, without(P('p_card'), V('v_zeta')))).toEqual([])
      // No payer product named: the debtor agent, here a Pop.
      expect(brief(settled([resolution(TICK, usd('9.00'), { debtor: 'pop_m', beneficiary: 'mal_x', creditor: 'mal_x' })]))).toEqual([
        [POP('pop_m'), MAL('mal_x'), 9, 'USD', 1],
      ])
    })

    it('the creditor end is beneficiary_product_id when shown, otherwise creditor_agent_id', () => {
      const books = [resolution(TICK, usd('5.00'), { payer: 'p_card', debtor: 'v_zeta', beneficiary: 'p_rail', creditor: 'v_rail' })]
      expect(brief(settled(books, without(P('p_rail'))))).toEqual([[P('p_card'), V('v_rail'), 5, 'USD', 1]])
      expect(settled(books, without(P('p_rail'), V('v_rail')))).toEqual([])
      expect(brief(settled([resolution(TICK, usd('3.00'), { payer: 'p_card', creditor: 'pop_b' })]))).toEqual([[P('p_card'), POP('pop_b'), 3, 'USD', 1]])
      expect(brief(settled([resolution(TICK, usd('3.00'), { payer: 'p_card', creditor: 'mal_x' })]))).toEqual([[P('p_card'), MAL('mal_x'), 3, 'USD', 1]])
    })

    it('a product id that equals a Pop id or mal_id resolves to that Pop or to MAL', () => {
      const books = [resolution(TICK, usd('7.00'), { payer: 'pop_m', debtor: 'pop_m', beneficiary: 'mal_x', creditor: 'mal_x' })]
      expect(brief(settled(books))).toEqual([[POP('pop_m'), MAL('mal_x'), 7, 'USD', 1]])
    })

    it('an agent id is a vendor, a Pop or MAL, never a product', () => {
      expect(settled([resolution(TICK, usd('7.00'), { debtor: 'p_card', creditor: 'p_rail' })])).toEqual([])
      expect(settled([resolution(TICK, usd('7.00'), { payer: 'v_zeta', beneficiary: 'v_rail' })])).toEqual([])
      expect(settled([resolution(TICK, usd('7.00'), {})])).toEqual([])
    })

    it('sums edges with the same two ends; A to B and B to A are two edges', () => {
      const edges = settled([
        resolution(TICK, usd('0.10'), { payer: 'p_card', beneficiary: 'p_rail' }),
        resolution(TICK, usd('0.20'), { payer: 'p_card', beneficiary: 'p_rail' }),
        resolution(TICK, usd('4.00'), { payer: 'p_rail', beneficiary: 'p_card' }),
        // The same two ends, reached through the agent ids.
        resolution(TICK, usd('1.00'), { debtor: 'v_zeta', creditor: 'v_rail' }),
        resolution(TICK, usd('2.00'), { debtor: 'v_zeta', creditor: 'v_rail' }),
      ])
      expect(brief(edges)).toEqual([
        [P('p_card'), P('p_rail'), 0.3, 'USD', 2],
        [P('p_rail'), P('p_card'), 4, 'USD', 1],
        [V('v_zeta'), V('v_rail'), 3, 'USD', 2],
      ])
    })

    it('a resolution whose two ends are one node is not drawn; one paid at zero is', () => {
      expect(settled([resolution(TICK, usd('5.00'), { payer: 'p_card', beneficiary: 'p_card' })])).toEqual([])
      expect(settled([resolution(TICK, usd('5.00'), { debtor: 'v_zeta', creditor: 'v_zeta' })])).toEqual([])
      expect(brief(settled([resolution(TICK, usd('0.00'), { payer: 'p_card', beneficiary: 'p_rail' })]))).toEqual([[P('p_card'), P('p_rail'), 0, 'USD', 1]])
      expect(settled([resolution(TICK, null, { payer: 'p_card', beneficiary: 'p_rail' })])).toEqual([])
    })

    it('sums 200 settled amounts to the cent', () => {
      const books: LogEntry[] = []
      for (let i = 0; i < 200; i++) books.push(resolution(TICK, usd('0.07'), { payer: 'p_card', beneficiary: 'p_rail' }))
      const [edge] = settled(books)
      expect(edge.amount).toBe(14)
      expect(edge.count).toBe(200)
    })
  })

  describe('messages', () => {
    const messages = (pipeline: LogEntry[], shown: ReadonlySet<string> = everything, tick = TICK) => tickFlows(graph, shown, tick, { ...NONE, pipeline }).messages

    it('draws each accepted intent of the tick from product_id to destination_product_id, per intent_id', () => {
      const edges = messages([
        intent(TICK, 'p_shop', 'p_acq', 'Spend-Authorization', usd('10.00')),
        intent(TICK, 'p_shop', 'p_acq', 'Spend-Authorization', usd('2.50')),
        intent(TICK, 'p_shop', 'p_acq', 'Spend-Clearing', usd('7.00')),
        intent(TICK, 'p_acq', 'p_shop', 'Spend-Authorization', usd('1.00')),
      ])
      expect(edges).toEqual([
        { layer: 'messages', from: P('p_shop'), to: P('p_acq'), amount: 12.5, currency: 'USD', count: 2, intentId: 'Spend-Authorization' },
        { layer: 'messages', from: P('p_shop'), to: P('p_acq'), amount: 7, currency: 'USD', count: 1, intentId: 'Spend-Clearing' },
        { layer: 'messages', from: P('p_acq'), to: P('p_shop'), amount: 1, currency: 'USD', count: 1, intentId: 'Spend-Authorization' },
      ])
    })

    it('a rejected intent stays in Pipeline; executed and pending are drawn', () => {
      const edges = messages([
        intent(TICK, 'p_shop', 'p_acq', 'Spend', usd('1.00'), { status: 'executed' }),
        intent(TICK, 'p_shop', 'p_acq', 'Spend', usd('2.00'), { status: 'pending' }),
        intent(TICK, 'p_shop', 'p_acq', 'Spend', usd('400.00'), { status: 'rejected', reason_code: 'TRANSACT_CLOSED' }),
      ])
      expect(edges.map((edge) => [edge.intentId, edge.amount, edge.count])).toEqual([['Spend', 3, 2]])
      expect(messages([intent(TICK, 'p_shop', 'p_acq', 'Spend', usd('400.00'), { status: 'rejected' })])).toEqual([])
    })

    it('needs both products shown, and reads only the given tick', () => {
      const pipeline = [intent(6, 'p_shop', 'p_acq', 'Spend', usd('50.00')), intent(TICK, 'p_shop', 'p_acq', 'Spend', usd('5.00'))]
      expect(messages(pipeline).map((edge) => edge.amount)).toEqual([5])
      expect(messages(pipeline, without(P('p_shop')))).toEqual([])
      expect(messages(pipeline, without(P('p_acq')))).toEqual([])
      expect(tickFlows(graph, everything, TICK, { ...NONE, accounts: pipeline, books: pipeline, logs: pipeline }).messages).toEqual([])
    })

    it('an intent with no destination, to itself, or with no intent_id draws nothing', () => {
      const edges = messages([
        // A terminal intent: the engine writes an empty destination.
        intent(TICK, 'p_card', '', 'Onboard', usd('0.00')),
        intent(TICK, 'p_card', 'p_card', 'Load', usd('3.00')),
        intent(TICK, 'p_card', 'p_unknown', 'Load', usd('3.00')),
        intent(TICK, 'v_zeta', 'p_card', 'Load', usd('3.00')),
        line('transaction_intent_event', TICK, { product_id: 'p_shop', destination_product_id: 'p_acq', amount: usd('3.00'), status: 'executed' }),
      ])
      expect(edges).toEqual([])
    })

    it('an intent with no amount still counts', () => {
      const edges = messages([intent(TICK, 'p_shop', 'p_acq', 'Onboard', null), intent(TICK, 'p_shop', 'p_acq', 'Onboard', undefined), intent(TICK, 'p_shop', 'p_acq', 'Onboard', usd('4.00'))])
      expect(edges.map((edge) => [edge.intentId, edge.amount, edge.count])).toEqual([
        ['Onboard', 0, 2],
        ['Onboard', 4, 1],
      ])
    })

    it('a product id that equals a Pop id is that Pop', () => {
      const edges = messages([intent(TICK, 'pop_m', 'p_shop', 'Spend', usd('6.00'))])
      expect(edges.map((edge) => [edge.from, edge.to])).toEqual([[POP('pop_m'), P('p_shop')]])
    })

    it('sums 300 intents of one id between two products to the cent, with their count', () => {
      const pipeline: LogEntry[] = []
      for (let i = 0; i < 300; i++) pipeline.push(intent(TICK, 'p_shop', 'p_acq', 'Spend-Authorization', usd('0.01')))
      const [edge] = messages(pipeline)
      expect(edge.amount).toBe(3)
      expect(edge.count).toBe(300)
    })
  })

  describe('absorbed', () => {
    const absorbed = (logs: LogEntry[], shown: ReadonlySet<string> = everything, tick = TICK) => tickFlows(graph, shown, tick, { ...NONE, logs }).absorbed

    it('sums successful_total_amount of the Absorb outcomes of the tick, per shown Pop', () => {
      const result = absorbed([
        absorb(TICK, 'pop_m', usd('13.50'), { failed_total_amount: usd('700.00'), successful_txn_count: 113 }),
        absorb(TICK, 'pop_m', usd('0.10')),
        absorb(TICK, 'pop_m', usd('0.20')),
        absorb(TICK, 'pop_b', usd('4.00')),
        absorb(6, 'pop_m', usd('1000.00')),
      ])
      expect([...result]).toEqual([
        [POP('pop_m'), { amount: 13.8, currency: 'USD' }],
        [POP('pop_b'), { amount: 4, currency: 'USD' }],
      ])
    })

    it('reads intent_kind Absorb only, whatever else an outcome says', () => {
      const result = absorbed([
        absorb(TICK, 'pop_m', usd('2.00')),
        absorb(TICK, 'pop_m', usd('700.00'), { intent_kind: 'Spend' }),
        absorb(TICK, 'pop_m', usd('700.00'), { intent_kind: 'Load' }),
        absorb(TICK, 'pop_m', usd('700.00'), { intent_kind: undefined, action_type: 'Transact', reason_code: 'OK_MAL_ABSORBED' }),
        absorb(TICK, 'pop_m', usd('700.00'), { intent_kind: 'absorb' }),
        line('action_outcome', TICK, { intent_kind: 'Absorb', pop_id: 'pop_m', failed_total_amount: usd('700.00') }),
      ])
      expect([...result]).toEqual([[POP('pop_m'), { amount: 2, currency: 'USD' }]])
    })

    it('leaves out a Pop that is not shown or not in the snapshot, and reads the Logs list only', () => {
      const logs = [absorb(TICK, 'pop_m', usd('2.00')), absorb(TICK, 'pop_b', usd('3.00')), absorb(TICK, 'pop_gone', usd('5.00')), absorb(TICK, 'v_zeta', usd('5.00'))]
      expect([...absorbed(logs, without(POP('pop_b'))).keys()]).toEqual([POP('pop_m')])
      expect([...absorbed(logs, new Set([POP('pop_b')]))]).toEqual([[POP('pop_b'), { amount: 3, currency: 'USD' }]])
      expect(tickFlows(graph, everything, TICK, { ...NONE, accounts: logs, books: logs, pipeline: logs }).absorbed.size).toBe(0)
      // Another event name with the same fields is not an outcome.
      expect(absorbed([line('tick_committed', TICK, { intent_kind: 'Absorb', pop_id: 'pop_m', successful_total_amount: usd('1.00') })]).size).toBe(0)
    })

    it('sums 240 absorbed pieces to the cent', () => {
      const logs: LogEntry[] = []
      for (let i = 0; i < 240; i++) logs.push(absorb(TICK, 'pop_m', usd(i % 3 ? '0.10' : '0.70')))
      // 80 × 0.70 + 160 × 0.10
      expect(absorbed(logs).get(POP('pop_m'))).toEqual({ amount: 72, currency: 'USD' })
    })

    it('an outcome with no amount adds nothing', () => {
      expect(absorbed([absorb(TICK, 'pop_m', null), line('action_outcome', TICK, { intent_kind: 'Absorb', pop_id: 'pop_m' })]).size).toBe(0)
      expect(absorbed([absorb(TICK, 'pop_m', usd('0.00'))]).get(POP('pop_m'))).toEqual({ amount: 0, currency: 'USD' })
    })
  })

  it('reads each layer from its own list, in one pass', () => {
    const flows = tickFlows(graph, everything, TICK, {
      accounts: [transfer(TICK, usd('1.00'), { sp: 'p_rail', dp: 'p_card' })],
      books: [resolution(TICK, usd('2.00'), { payer: 'p_card', beneficiary: 'p_rail' })],
      pipeline: [intent(TICK, 'p_shop', 'p_acq', 'Spend', usd('3.00'))],
      logs: [absorb(TICK, 'pop_m', usd('4.00'))],
    })
    expect(brief(flows.money)).toEqual([[P('p_rail'), P('p_card'), 1, 'USD', 1]])
    expect(brief(flows.settlement)).toEqual([[P('p_card'), P('p_rail'), 2, 'USD', 1]])
    expect(brief(flows.messages)).toEqual([[P('p_shop'), P('p_acq'), 3, 'USD', 1]])
    expect([...flows.absorbed]).toEqual([[POP('pop_m'), { amount: 4, currency: 'USD' }]])
  })

  it('ids that are Object.prototype keys and name nothing draw nothing', () => {
    const flows = tickFlows(graph, everything, TICK, {
      accounts: [transfer(TICK, usd('1.00'), { sp: 'constructor', dp: 'toString', sh: '__proto__', dh: 'valueOf' })],
      books: [resolution(TICK, usd('2.00'), { payer: 'constructor', debtor: '__proto__', beneficiary: 'toString', creditor: 'hasOwnProperty' })],
      pipeline: [intent(TICK, 'constructor', '__proto__', 'toString', usd('3.00'))],
      logs: [absorb(TICK, '__proto__', usd('4.00')), absorb(TICK, 'constructor', usd('4.00'))],
    })
    expect(flows.money).toEqual([])
    expect(flows.settlement).toEqual([])
    expect(flows.messages).toEqual([])
    expect(flows.absorbed.size).toBe(0)
  })
})

// ---------------------------------------------------------------- held

describe('listHoldsTick: the line cap drops the oldest lines first', () => {
  const lines = (...ticks: number[]): LogEntry[] => ticks.map((tick) => line('value_transfer_event', tick, {}))

  it('an empty list and a list below its cap hold the tick whole', () => {
    expect(listHoldsTick([], 5, 7)).toBe(true)
    expect(listHoldsTick(lines(7), 5, 7)).toBe(true)
    expect(listHoldsTick(lines(7, 7, 7, 7), 5, 7)).toBe(true)
    expect(listHoldsTick(lines(6, 7, 7, 7), 5, 7)).toBe(true)
  })

  it('at the cap with an older line still held, nothing of the tick was dropped', () => {
    expect(listHoldsTick(lines(6, 7, 7, 7, 7), 5, 7)).toBe(true)
    expect(listHoldsTick(lines(3, 6, 6, 7, 7), 5, 7)).toBe(true)
  })

  it('at the cap with the oldest line of the tick itself, the tick is not known to be whole', () => {
    expect(listHoldsTick(lines(7, 7, 7, 7, 7), 5, 7)).toBe(false)
    // The oldest held line is of a later tick: the tick is gone.
    expect(listHoldsTick(lines(8, 8, 8, 8, 8), 5, 7)).toBe(false)
    // The same list one line short of the cap is whole.
    expect(listHoldsTick(lines(7, 7, 7, 7), 5, 7)).toBe(true)
  })

  it('judges by the oldest line, which is the first', () => {
    expect(listHoldsTick(lines(6, 7, 7), 3, 7)).toBe(true)
    expect(listHoldsTick(lines(7, 7, 6), 3, 7)).toBe(false)
  })
})

// ---------------------------------------------------------------- layout

describe('layoutNodes: a computed layout', () => {
  const graph = buildGraph(worldSnapshot())
  const shownAt = (hops: number): ShownNode[] => (neighborhood(graph, { kind: 'vendor', id: 'v_zeta' }, hops) as Neighborhood).nodes
  const rowsOf = (node: ShownNode): number => stocksOf(node, worldSnapshot()).length

  it('puts one column per hop distance', () => {
    const nodes = shownAt(4)
    const { boxes } = layoutNodes(nodes, rowsOf)
    expect(boxes.size).toBe(nodes.length)
    const columns = new Map<number, Set<number>>()
    for (const node of nodes) {
      const box = boxes.get(node.key)!
      if (!columns.has(node.distance)) columns.set(node.distance, new Set())
      columns.get(node.distance)!.add(box.x)
      expect(box.x).toBe(node.distance * (NODE_WIDTH + COLUMN_GAP))
      expect(box.width).toBe(NODE_WIDTH)
    }
    for (const xs of columns.values()) expect(xs.size).toBe(1)
    expect(new Set([...columns.values()].map((xs) => [...xs][0])).size).toBe(columns.size)
  })

  it('no two boxes overlap, and a column keeps the order of the nodes', () => {
    const nodes = shownAt(8)
    const { boxes, width, height } = layoutNodes(nodes, rowsOf)
    const list = nodes.map((node) => ({ node, box: boxes.get(node.key)! }))
    for (let i = 0; i < list.length; i++) {
      for (let j = i + 1; j < list.length; j++) {
        const a = list[i].box
        const b = list[j].box
        const apart = a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y
        expect(apart).toBe(true)
        if (list[i].node.distance === list[j].node.distance) expect(a.y + a.height).toBeLessThan(b.y)
      }
    }
    for (const { box } of list) {
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.y).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(width)
      expect(box.y + box.height).toBeLessThanOrEqual(height)
    }
  })

  it('a box grows with the number of stock rows', () => {
    const nodes = shownAt(1)
    const flat = layoutNodes(nodes, () => 0).boxes
    const tall = layoutNodes(nodes, (node) => (node.key === P('p_card') ? 5 : 0)).boxes
    const taller = layoutNodes(nodes, (node) => (node.key === P('p_card') ? 6 : 0)).boxes
    expect(tall.get(P('p_card'))!.height).toBeGreaterThan(flat.get(P('p_card'))!.height)
    expect(taller.get(P('p_card'))!.height).toBeGreaterThan(tall.get(P('p_card'))!.height)
    // Each row adds the same height.
    expect(taller.get(P('p_card'))!.height - tall.get(P('p_card'))!.height).toBe((tall.get(P('p_card'))!.height - flat.get(P('p_card'))!.height) / 5)
    expect(tall.get(V('v_zeta'))!.height).toBe(flat.get(V('v_zeta'))!.height)
    // The node below a taller one moves down by as much.
    expect(tall.get(P('p_extra'))!.y - flat.get(P('p_extra'))!.y).toBe(tall.get(P('p_card'))!.height - flat.get(P('p_card'))!.height)
    // The bank has four rows in this world, the rail none.
    const real = layoutNodes(nodes, rowsOf).boxes
    expect(real.get(P('p_bank'))!.height).toBeGreaterThan(real.get(P('p_rail'))!.height)
  })

  it('is the same for the same input', () => {
    const first = layoutNodes(shownAt(3), rowsOf)
    const second = layoutNodes(shownAt(3), rowsOf)
    expect([...second.boxes]).toEqual([...first.boxes])
    expect([second.width, second.height]).toEqual([first.width, first.height])
  })

  it('an empty list has no box', () => {
    const { boxes, height } = layoutNodes([], () => 0)
    expect(boxes.size).toBe(0)
    expect(height).toBe(0)
  })
})
