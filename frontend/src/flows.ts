// The neighborhood diagram (spec 60 §Neighborhood flows, spec 52
// §Neighborhood flows, ADR-0011). Pure functions: the structural graph and
// the stocks come from the latest snapshot, the flows from the held events of
// that snapshot's tick. Nothing here is accumulated across ticks, and no
// vendor, product or Pop id is written here: every id comes from the
// snapshot or from an event payload. Field and event names are contract
// tokens of spec 52.
//
// Handoff 103 (spec 60 §Flows navigation, layout and layer names) added what
// the `Focus` control lists, the arithmetic of the canvas (zoom bounds, zoom
// at a point, Fit), the gap bounds and the layered layout. The graph, the
// hop sets, the stocks and the flow sums are those of handoff 95.

import { KIND_WORDS, describeContainer, popCashTarget, popClaimTarget, stockLabel } from './containers'
import type { BalancesTarget } from './containers'
import { amountNumber } from './format'
import type {
  FlowGaps,
  FlowPoint,
  FlowView,
  ContainerRow,
  FlowLayer,
  FlowNodeKind,
  FlowNodeRef,
  LogEntry,
  Money,
  Payload,
  PopSnap,
  ProductSnap,
  Snapshot,
} from './types'

export const HOPS_MIN = 0
export const HOPS_MAX = 8
export const HOPS_DEFAULT = 1

/**
 * The layers, in toggle order. The ids are those of handoff 95; the operator
 * reads `money` as Transfers and `settlement` as Payments (handoff 103,
 * ADR-0011 decision 14). `draws` is the layer's sentence of the legend.
 */
export const FLOW_LAYERS: readonly { id: FlowLayer; label: string; draws: string }[] = [
  { id: 'money', label: 'Transfers', draws: 'container balances that moved this tick.' },
  { id: 'settlement', label: 'Payments', draws: 'invoices paid this tick.' },
  {
    id: 'population',
    label: 'Population',
    draws: 'onboarded and active counts on a Pop–instrument edge, and the absorbed amount on a Pop–MAL edge.',
  },
  { id: 'messages', label: 'Messages', draws: 'intents that were not rejected, from one product to another.' },
]

/** The last sentence of the legend (spec 60 §Layer names). */
export const FLOW_LEGEND_NOTE = 'A paid invoice and the balance transfers that paid it are shown separately.'

/** The label of a layer as the operator reads it. */
export function layerLabel(id: FlowLayer): string {
  return FLOW_LAYERS.find((layer) => layer.id === id)?.label ?? id
}

/** Transfers and Payments are on; Population and Messages are off (ADR-0011 decision 8). */
export function defaultLayers(): Record<FlowLayer, boolean> {
  return { money: true, settlement: true, population: false, messages: false }
}

/** An integer from `HOPS_MIN` through `HOPS_MAX`: a fraction is cut off, a
 *  value outside the range takes the nearer bound, and a value that is not a
 *  number takes the default. */
export function clampHops(value: number): number {
  if (typeof value !== 'number' || Number.isNaN(value)) return HOPS_DEFAULT
  return Math.min(HOPS_MAX, Math.max(HOPS_MIN, Math.trunc(value)))
}

// ---------------------------------------------------------------- the graph

export interface FlowNode extends FlowNodeRef {
  /** Unique across kinds: a vendor and a product may carry the same id. */
  key: string
  label: string
  /** A product's owning vendor: the first in snapshot order that lists it. */
  vendorId?: string
}

export interface FlowGraph {
  /** Nodes by key, in snapshot order: vendors each followed by their products, then Pops, then `MAL`. */
  nodes: Map<string, FlowNode>
  /** Undirected structural edges. A pair joined by several rules has one edge. */
  adjacency: Map<string, Set<string>>
  /** Per vendor key, the keys of the products that vendor owns: its hop-0 set. */
  owned: Map<string, Set<string>>
}

export function nodeKey(kind: FlowNodeKind, id: string): string {
  return `${kind}:${id}`
}

function text(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null
}

function own<T>(record: Record<string, T> | undefined | null, key: string): T | undefined {
  return record && Object.prototype.hasOwnProperty.call(record, key) ? record[key] : undefined
}

function list<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : []
}

/**
 * The node a product id names (spec 60 §Layers): a product id that equals a
 * Pop id is that Pop, one that equals `mal_id` is `MAL`, else the product.
 */
export function productNodeKey(graph: FlowGraph, id: unknown): string | null {
  const value = text(id)
  if (value === null) return null
  for (const kind of ['pop', 'mal', 'product'] as const) {
    const key = nodeKey(kind, value)
    if (graph.nodes.has(key)) return key
  }
  return null
}

/** The node a holder id names: a Pop or a product. */
export function holderNodeKey(graph: FlowGraph, id: unknown): string | null {
  const value = text(id)
  if (value === null) return null
  for (const kind of ['pop', 'product'] as const) {
    const key = nodeKey(kind, value)
    if (graph.nodes.has(key)) return key
  }
  return null
}

/** The node an agent id names: a vendor, a Pop or `MAL`. */
export function agentNodeKey(graph: FlowGraph, id: unknown): string | null {
  const value = text(id)
  if (value === null) return null
  for (const kind of ['vendor', 'pop', 'mal'] as const) {
    const key = nodeKey(kind, value)
    if (graph.nodes.has(key)) return key
  }
  return null
}

/** The structural graph of spec 60 §Focus and hops, from the snapshot alone. */
export function buildGraph(snapshot: Snapshot | null): FlowGraph {
  const nodes = new Map<string, FlowNode>()
  const adjacency = new Map<string, Set<string>>()
  const owned = new Map<string, Set<string>>()
  const graph: FlowGraph = { nodes, adjacency, owned }
  if (!snapshot) return graph

  const add = (kind: FlowNodeKind, id: string, label: unknown, vendorId?: string): string => {
    const key = nodeKey(kind, id)
    if (!nodes.has(key)) {
      nodes.set(key, { key, kind, id, label: text(label) ?? id, vendorId })
      adjacency.set(key, new Set())
    }
    return key
  }
  const join = (a: string | null, b: string | null): void => {
    if (a === null || b === null || a === b) return
    adjacency.get(a)?.add(b)
    adjacency.get(b)?.add(a)
  }

  const vendors = snapshot.vendors ?? {}
  // A vendor and each product it owns.
  for (const vendorId of Object.keys(vendors)) {
    const vendor = vendors[vendorId]
    const vendorKey = add('vendor', vendorId, vendor?.vendor_label)
    const ownedHere = new Set<string>()
    owned.set(vendorKey, ownedHere)
    const products = vendor?.products ?? {}
    for (const productId of Object.keys(products)) {
      const productKey = add('product', productId, products[productId]?.product_label, vendorId)
      ownedHere.add(productKey)
      join(vendorKey, productKey)
    }
  }
  const pops = snapshot.pops ?? {}
  for (const popId of Object.keys(pops)) add('pop', popId, pops[popId]?.pop_label)
  const malId = text(snapshot.mal?.mal_id)
  const malKey = malId !== null ? add('mal', malId, snapshot.mal?.mal_label) : null

  // A product and each product it binds.
  for (const vendorId of Object.keys(vendors)) {
    const products = vendors[vendorId]?.products ?? {}
    for (const productId of Object.keys(products)) {
      const from = nodeKey('product', productId)
      for (const bound of list<{ product_id?: unknown }>(products[productId]?.bound_products)) {
        join(from, productNodeKey(graph, bound?.product_id))
      }
    }
  }
  for (const popId of Object.keys(pops)) {
    const pop: PopSnap = pops[popId] ?? {}
    const popKey = nodeKey('pop', popId)
    // A Pop and each instrument it holds, each channel it uses, its custodian.
    for (const link of list<Payload>(pop.product_links)) join(popKey, productNodeKey(graph, link?.product_id))
    for (const link of list<Payload>(pop.channel_links)) join(popKey, productNodeKey(graph, link?.product_id))
    join(popKey, productNodeKey(graph, pop.custodian_product_id))
    // `MAL` and every Pop.
    join(popKey, malKey)
  }
  // A container's holder and its product, when the holder is a Pop or a
  // product and the two ids differ.
  for (const row of list<ContainerRow>(snapshot.containers)) {
    const holder = text(row?.holder_id)
    const product = text(row?.product_id)
    if (holder === null || product === null || holder === product) continue
    join(holderNodeKey(graph, holder), productNodeKey(graph, product))
  }
  return graph
}

/** The first vendor in snapshot order (spec 60: the first focus). */
export function firstVendor(snapshot: Snapshot | null): FlowNodeRef | null {
  const ids = Object.keys(snapshot?.vendors ?? {})
  return ids.length ? { kind: 'vendor', id: ids[0] } : null
}

/** Whether the snapshot carries the node a stored focus names. */
export function focusInSnapshot(snapshot: Snapshot | null, focus: FlowNodeRef | null): boolean {
  if (!snapshot || !focus) return false
  if (focus.kind === 'vendor') return own(snapshot.vendors, focus.id) !== undefined
  if (focus.kind === 'pop') return own(snapshot.pops, focus.id) !== undefined
  if (focus.kind === 'mal') return text(snapshot.mal?.mal_id) === focus.id
  return Object.values(snapshot.vendors ?? {}).some((vendor) => own(vendor?.products, focus.id) !== undefined)
}

/** The focus in force: the stored one while the snapshot carries it, else the
 *  first vendor. Null only when there is no snapshot or no vendor. */
export function resolveFocus(snapshot: Snapshot | null, stored: FlowNodeRef | null): FlowNodeRef | null {
  return focusInSnapshot(snapshot, stored) ? stored : firstVendor(snapshot)
}

export interface ShownNode extends FlowNode {
  /** Shortest structural distance from the hop-0 set. */
  distance: number
}

export interface Neighborhood {
  focus: FlowNode
  /** Shown nodes, nearest ring first; within a ring in snapshot order. */
  nodes: ShownNode[]
  shown: Set<string>
  /** Structural edges whose two ends are both shown, each once. */
  edges: { a: string; b: string }[]
  /** Distance of the farthest node the focus reaches at all. */
  reach: number
  /** True when a higher hop count would add no node. */
  complete: boolean
}

/**
 * The neighborhood at `hops` (spec 60 §Focus and hops). Hop 0 is the focus;
 * for a vendor it also holds every product that vendor owns. Hop `N` shows
 * every node at most `N` structural edges from that set.
 */
export function neighborhood(graph: FlowGraph, focusRef: FlowNodeRef, hops: number): Neighborhood | null {
  const focus = graph.nodes.get(nodeKey(focusRef.kind, focusRef.id))
  if (!focus) return null
  const distance = new Map<string, number>([[focus.key, 0]])
  // A vendor's hop-0 set holds every product it owns, and no other product.
  if (focus.kind === 'vendor') for (const key of graph.owned.get(focus.key) ?? []) distance.set(key, 0)
  let ring = [...distance.keys()]
  let reach = 0
  while (ring.length) {
    const next: string[] = []
    for (const key of ring) {
      const at = distance.get(key) as number
      for (const neighbor of graph.adjacency.get(key) ?? []) {
        if (distance.has(neighbor)) continue
        distance.set(neighbor, at + 1)
        reach = at + 1
        next.push(neighbor)
      }
    }
    ring = next
  }
  const limit = clampHops(hops)
  // Position of each node in snapshot order, looked up, not searched for: the
  // sort and the edge list stay linear in what is shown.
  const position = new Map<string, number>()
  const nodes: ShownNode[] = []
  for (const node of graph.nodes.values()) {
    position.set(node.key, position.size)
    const at = distance.get(node.key)
    if (at !== undefined && at <= limit) nodes.push({ ...node, distance: at })
  }
  const place = (key: string): number => position.get(key) as number
  nodes.sort((a, b) => a.distance - b.distance || place(a.key) - place(b.key))
  const shown = new Set(nodes.map((node) => node.key))
  const edges: { a: string; b: string }[] = []
  for (const node of nodes) {
    for (const neighbor of graph.adjacency.get(node.key) ?? []) {
      // Each undirected edge once: from the end that comes first.
      if (shown.has(neighbor) && place(node.key) < place(neighbor)) edges.push({ a: node.key, b: neighbor })
    }
  }
  return { focus, nodes, shown, edges, reach, complete: limit >= reach }
}

// ---------------------------------------------------------------- stocks

export type StockTarget =
  /** Accounts / Balances for that product. */
  | { kind: 'product'; productId: string }
  /** World / Pops for that Pop. */
  | { kind: 'pop'; popId: string }
  /** World / Agents with `MAL` selected. */
  | { kind: 'mal'; malId: string }
  /** Accounts / Balances on one row: a Pop's cash in hand, or its claim at its
   *  custodian (spec 60 §Container kinds, handoff 96). */
  | { kind: 'balances'; target: BalancesTarget }

/** A Pop's claim total at its custodian. The kind word of one claim row is
 *  `Claim`; the stock is the snapshot field `bank_claim`, named as World / Pops
 *  names it. */
const BANK_CLAIM = 'Bank claim'

export interface Stock {
  key: string
  /** What the figure is: the kind words of spec 60 §Container kinds. */
  label: string
  /** The snapshot value as carried: a money object or a bare number. */
  value: Money | number
  /** Currency of a bare number, when its row carries one. */
  currency: string | null
  target: StockTarget
}

function present(value: unknown): value is Money | number {
  return value !== null && value !== undefined && value !== ''
}

/**
 * The stocks the Money layer lists on a node (spec 52 §Neighborhood flows),
 * each exactly the latest snapshot field. A field the snapshot does not carry
 * makes no stock. A vendor has none of its own.
 *
 * A stock is labelled with the kind words Accounts / Balances uses (spec 60
 * §Container kinds). A Pop's cash in hand opens the Balances row the World /
 * Pops link opens, and its bank claim the custodian's Balances row for that
 * Pop; where the snapshot carries no such row, or the Pop names no custodian,
 * the stock opens World / Pops like the Pop's other stocks.
 */
export function stocksOf(node: FlowNodeRef, snapshot: Snapshot | null): Stock[] {
  if (!snapshot) return []
  const out: Stock[] = []
  if (node.kind === 'pop') {
    const pop = own(snapshot.pops, node.id)
    if (!pop) return out
    const target: StockTarget = { kind: 'pop', popId: node.id }
    const row = (balances: BalancesTarget | null): StockTarget => (balances ? { kind: 'balances', target: balances } : target)
    if (present(pop.cash_in_hand)) {
      const cash = row(popCashTarget(snapshot, node.id))
      out.push({ key: 'cash_in_hand', label: KIND_WORDS.cash_in_hand, value: pop.cash_in_hand, currency: null, target: cash })
    }
    if (present(pop.bank_claim)) {
      const claim = row(popClaimTarget(snapshot, node.id))
      out.push({ key: 'bank_claim', label: BANK_CLAIM, value: pop.bank_claim, currency: null, target: claim })
    }
    list<Payload>(pop.product_links).forEach((link, index) => {
      const product = text(link?.product_id) ?? '?'
      if (present(link?.instrument_balance)) {
        out.push({ key: `link${index}:balance`, label: `${product} balance`, value: link.instrument_balance, currency: null, target })
      }
      if (present(link?.held_amount)) {
        out.push({ key: `link${index}:held`, label: `${product} held`, value: link.held_amount, currency: null, target })
      }
    })
    return out
  }
  if (node.kind === 'mal') {
    const balance = snapshot.mal?.container_balance
    if (text(snapshot.mal?.mal_id) === node.id && present(balance)) {
      out.push({ key: 'container_balance', label: KIND_WORDS.mal_sink, value: balance, currency: null, target: { kind: 'mal', malId: node.id } })
    }
    return out
  }
  if (node.kind === 'product') {
    const target: StockTarget = { kind: 'product', productId: node.id }
    // A product id that equals a Pop id is that Pop, and one that equals
    // `mal_id` is `MAL` (spec 60 §Layers): a container row of such an id is
    // not a stock of the product that shares it.
    const namesParty = own(snapshot.pops, node.id) !== undefined || text(snapshot.mal?.mal_id) === node.id
    const rows: { stock: Stock; ref: string }[] = []
    list<ContainerRow>(namesParty ? [] : snapshot.containers).forEach((row, index) => {
      if (row?.product_id !== node.id || !present(row.current_balance)) return
      rows.push({
        stock: {
          key: `container${index}`,
          label: stockLabel(describeContainer(row, snapshot)),
          value: row.current_balance,
          currency: text(row.currency),
          target,
        },
        ref: text(row.container_ref) ?? '(container)',
      })
    })
    // Two rows of one node that read the same (two plain cash rows) both name
    // their container, so the operator can tell them apart.
    const times = new Map<string, number>()
    for (const { stock } of rows) times.set(stock.label, (times.get(stock.label) ?? 0) + 1)
    for (const { stock, ref } of rows) {
      out.push((times.get(stock.label) as number) > 1 ? { ...stock, label: `${stock.label} · ${ref}` } : stock)
    }
    // One entry per snapshot product entry of that id. Two vendors listing the
    // same product id share one node, so a second entry names its vendor.
    let entries = 0
    const vendors = snapshot.vendors ?? {}
    for (const vendorId of Object.keys(vendors)) {
      const product: ProductSnap | undefined = own(vendors[vendorId]?.products, node.id)
      if (!product || !present(product.held_amount)) continue
      entries += 1
      out.push({
        key: entries === 1 ? 'held_amount' : `held_amount:${vendorId}`,
        label: entries === 1 ? 'held' : `held · ${vendorId}`,
        value: product.held_amount as Money | number,
        currency: null,
        target,
      })
    }
  }
  return out
}

// ---------------------------------------------------------------- flows of the committed tick

export interface FlowEdge {
  layer: 'money' | 'settlement' | 'messages'
  /** Node keys. The flow runs from `from` to `to`. */
  from: string
  to: string
  amount: number
  currency: string | null
  /** How many events the figure sums. */
  count: number
  /** Messages layer: the `intent_id` of the summed intents. */
  intentId?: string
  /** Money layer: whether the `from` end, and the `to` end, is the node the
   *  transfer's own product id of that side names, on every transfer the
   *  figure sums. False once one summed transfer reaches that end through a
   *  holder id only: a list filtered to that product would then miss it. */
  fromByProduct?: boolean
  toByProduct?: boolean
}

export interface TickFlows {
  money: FlowEdge[]
  settlement: FlowEdge[]
  messages: FlowEdge[]
  /** Population layer: absorbed amount of the tick per Pop node key. */
  absorbed: Map<string, { amount: number; currency: string | null }>
}

export interface TickEvents {
  /** Held lines of each list; only those of `tick` are read. */
  accounts: readonly LogEntry[]
  books: readonly LogEntry[]
  pipeline: readonly LogEntry[]
  logs: readonly LogEntry[]
}

function currencyOf(value: unknown): string | null {
  return value && typeof value === 'object' ? text((value as Money).currency) : null
}

const PLAIN_DECIMAL = /^([+-]?)(\d+)(?:\.(\d+))?$/

/**
 * A sum of event amounts that is the decimal sum, not a running float: one
 * tick may carry hundreds of amounts such as `"0.10"`, and adding those as
 * floats leaves a figure that is not the sum of what the events say. Plain
 * decimals are added as integers at the finest scale seen; a value written
 * any other way (an exponent) is added as a float.
 */
class AmountSum {
  private units = 0n
  private scale = 0
  private rest = 0

  /** Adds the numeric part of a money object or a bare number. False, and
   *  nothing added, when it has none. */
  add(value: unknown): boolean {
    const n = amountNumber(value)
    if (n === null) return false
    const raw = value !== null && typeof value === 'object' ? (value as Money).amount : value
    const match = PLAIN_DECIMAL.exec(typeof raw === 'string' ? raw.trim() : String(raw))
    if (!match) {
      this.rest += n
      return true
    }
    const fraction = match[3] ?? ''
    if (fraction.length > this.scale) {
      this.units *= 10n ** BigInt(fraction.length - this.scale)
      this.scale = fraction.length
    }
    const units = BigInt(match[2] + fraction) * 10n ** BigInt(this.scale - fraction.length)
    this.units += match[1] === '-' ? -units : units
    return true
  }

  value(): number {
    if (this.units === 0n) return this.rest
    const digits = (this.units < 0n ? -this.units : this.units).toString().padStart(this.scale + 1, '0')
    const whole = digits.slice(0, digits.length - this.scale)
    const decimal = Number(`${this.units < 0n ? '-' : ''}${whole}.${digits.slice(digits.length - this.scale) || '0'}`)
    return decimal + this.rest
  }
}

type EdgeSums = Map<string, { edge: FlowEdge; sum: AmountSum }>

/** Adds one event to the edge of its two ends, currency and intent id, and
 *  returns that edge. An amount with no numeric part adds nothing to the
 *  figure; the event still counts. */
function sumInto(edges: EdgeSums, edge: Omit<FlowEdge, 'count' | 'amount'>, amount: unknown): FlowEdge {
  const key = [edge.from, edge.to, edge.currency ?? '', edge.intentId ?? ''].join('\u0000')
  let held = edges.get(key)
  if (!held) {
    held = { edge: { ...edge, amount: 0, count: 0 }, sum: new AmountSum() }
    edges.set(key, held)
  }
  held.sum.add(amount)
  held.edge.count += 1
  return held.edge
}

function summed(edges: EdgeSums): FlowEdge[] {
  return [...edges.values()].map(({ edge, sum }) => ({ ...edge, amount: sum.value() }))
}

/**
 * The flows of one tick between shown nodes (spec 60 §Layers). Sums only:
 * every figure is a sum of held event amounts of that tick.
 *
 * - Money: every `value_transfer_event` whose status is not `failed`. An end
 *   is its holder when that holder is a shown Pop or product, else its
 *   product. Both ends must be shown. The edge records whether each end is
 *   the transfer's own product on every transfer it sums.
 * - Settlement: every `settlement_resolution_event` with `final_status`
 *   `paid`, from the payer product when shown, else the debtor agent, to the
 *   beneficiary product when shown, else the creditor agent.
 * - Messages: every `transaction_intent_event` that was not rejected, from
 *   `product_id` to `destination_product_id`, summed per `intent_id`.
 * - Absorbed: `action_outcome` with `intent_kind` `Absorb`, per Pop.
 *
 * A flow whose two ends are the same node joins nothing and makes no edge.
 */
export function tickFlows(graph: FlowGraph, shown: ReadonlySet<string>, tick: number, events: TickEvents): TickFlows {
  const ofTick = (entries: readonly LogEntry[], name: string): Payload[] => {
    const out: Payload[] = []
    for (const entry of entries) {
      if (entry.event === name && entry.data && entry.data.tick_id === tick) out.push(entry.data)
    }
    return out
  }
  const shownKey = (key: string | null): string | null => (key !== null && shown.has(key) ? key : null)

  const money: EdgeSums = new Map()
  for (const data of ofTick(events.accounts, 'value_transfer_event')) {
    if (data.status === 'failed') continue
    if (amountNumber(data.amount) === null) continue
    const fromProduct = productNodeKey(graph, data.source_product_id)
    const toProduct = productNodeKey(graph, data.destination_product_id)
    const from = shownKey(holderNodeKey(graph, data.source_holder_id)) ?? shownKey(fromProduct)
    const to = shownKey(holderNodeKey(graph, data.destination_holder_id)) ?? shownKey(toProduct)
    if (from === null || to === null || from === to) continue
    const edge = sumInto(
      money,
      { layer: 'money', from, to, currency: currencyOf(data.amount), fromByProduct: true, toByProduct: true },
      data.amount,
    )
    // An end reached through a holder id is not that transfer's product.
    if (from !== fromProduct) edge.fromByProduct = false
    if (to !== toProduct) edge.toByProduct = false
  }

  const settlement: EdgeSums = new Map()
  for (const data of ofTick(events.books, 'settlement_resolution_event')) {
    if (data.final_status !== 'paid') continue
    if (amountNumber(data.settled_amount) === null) continue
    const from = shownKey(productNodeKey(graph, data.payer_product_id)) ?? shownKey(agentNodeKey(graph, data.debtor_agent_id))
    const to = shownKey(productNodeKey(graph, data.beneficiary_product_id)) ?? shownKey(agentNodeKey(graph, data.creditor_agent_id))
    if (from === null || to === null || from === to) continue
    sumInto(settlement, { layer: 'settlement', from, to, currency: currencyOf(data.settled_amount) }, data.settled_amount)
  }

  const messages: EdgeSums = new Map()
  for (const data of ofTick(events.pipeline, 'transaction_intent_event')) {
    // The engine's accepted states are `executed` and `pending`; a rejected
    // intent stays in Pipeline.
    if (data.status === 'rejected') continue
    const from = shownKey(productNodeKey(graph, data.product_id))
    const to = shownKey(productNodeKey(graph, data.destination_product_id))
    const intentId = text(data.intent_id)
    if (from === null || to === null || from === to || intentId === null) continue
    sumInto(messages, { layer: 'messages', from, to, currency: currencyOf(data.amount), intentId }, data.amount)
  }

  const absorbedSums = new Map<string, { sum: AmountSum; currency: string | null }>()
  for (const data of ofTick(events.logs, 'action_outcome')) {
    if (data.intent_kind !== 'Absorb') continue
    const pop = text(data.pop_id)
    if (pop === null || amountNumber(data.successful_total_amount) === null) continue
    const key = nodeKey('pop', pop)
    if (!shown.has(key)) continue
    let held = absorbedSums.get(key)
    if (!held) {
      held = { sum: new AmountSum(), currency: currencyOf(data.successful_total_amount) }
      absorbedSums.set(key, held)
    }
    held.sum.add(data.successful_total_amount)
  }
  const absorbed = new Map<string, { amount: number; currency: string | null }>()
  for (const [key, held] of absorbedSums) absorbed.set(key, { amount: held.sum.value(), currency: held.currency })
  return { money: summed(money), settlement: summed(settlement), messages: summed(messages), absorbed }
}

/**
 * Whether one list still holds every line of `tick`. The line cap drops the
 * oldest lines first, so the tick is whole while an older line is still held
 * or the list is below its cap.
 */
export function listHoldsTick(entries: readonly LogEntry[], lineCap: number, tick: number): boolean {
  return entries.length < lineCap || (entries.length > 0 && entries[0].tick < tick)
}

/** Population layer: the link of a Pop to one instrument, for its counts. */
export function popLink(snapshot: Snapshot | null, popId: string, productId: string): Payload | null {
  const pop = own(snapshot?.pops, popId)
  return list<Payload>(pop?.product_links).find((link) => link?.product_id === productId) ?? null
}

// ---------------------------------------------------------------- focus list

export const FOCUS_HEADINGS: Record<FlowNodeKind, string> = { vendor: 'Vendors', product: 'Products', pop: 'Pops', mal: 'MAL' }

export interface FocusGroup {
  kind: FlowNodeKind
  heading: string
  /** Nodes of that kind, in snapshot order. */
  options: FlowNode[]
}

/**
 * What the `Focus` control lists (spec 60 §Flows navigation, Focus): every
 * vendor, product, Pop and `MAL` of the snapshot, under those four headings,
 * in snapshot order within each. They are the nodes of the graph. A product
 * id that is a Pop or `MAL` is that party (spec 60 §Layers), so it is listed
 * once, as that party: also when a vendor lists a product under that id.
 */
export function focusGroups(graph: FlowGraph): FocusGroup[] {
  const kinds: FlowNodeKind[] = ['vendor', 'product', 'pop', 'mal']
  const groups = kinds.map((kind) => ({ kind, heading: FOCUS_HEADINGS[kind], options: [] as FlowNode[] }))
  for (const node of graph.nodes.values()) {
    if (node.kind === 'product' && productNodeKey(graph, node.id) !== node.key) continue
    groups[kinds.indexOf(node.kind)].options.push(node)
  }
  return groups.filter((group) => group.options.length > 0)
}

/** The entries whose label or id contains `typed`, ignoring case. An empty
 *  filter keeps every entry; a group left with none is dropped. */
export function filterFocusGroups(groups: readonly FocusGroup[], typed: string): FocusGroup[] {
  const needle = typed.toLowerCase()
  if (needle === '') return groups.map((group) => ({ ...group, options: [...group.options] }))
  return groups
    .map((group) => ({
      ...group,
      options: group.options.filter((node) => node.label.toLowerCase().includes(needle) || node.id.toLowerCase().includes(needle)),
    }))
    .filter((group) => group.options.length > 0)
}

// ---------------------------------------------------------------- canvas

export const ZOOM_MIN = 0.1
export const ZOOM_MAX = 2.5
/** One press of `Zoom in` or `Zoom out`. */
export const ZOOM_STEP = 1.25
/** How long a mark travels along an edge (spec 60 §Motion). */
export const MOTION_MS = 600

export const GAP_MIN = 16
export const GAP_MAX = 320
export const NODE_GAP_DEFAULT = 48
export const LAYER_GAP_DEFAULT = 160

export function defaultGaps(): FlowGaps {
  return { node: NODE_GAP_DEFAULT, layer: LAYER_GAP_DEFAULT }
}

/** An integer from `GAP_MIN` through `GAP_MAX`: a fraction is cut off and a
 *  value outside the range takes the nearer bound. Null when it is no number. */
export function clampGap(value: unknown): number | null {
  if (typeof value !== 'number' || Number.isNaN(value)) return null
  return Math.min(GAP_MAX, Math.max(GAP_MIN, Math.trunc(value)))
}

/** A zoom from `ZOOM_MIN` through `ZOOM_MAX`: a value outside the range takes
 *  the nearer bound, and a value that is no number is `1`. */
export function clampZoom(zoom: number): number {
  if (typeof zoom !== 'number' || Number.isNaN(zoom)) return 1
  return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, zoom))
}

export function defaultView(): FlowView {
  return { x: 0, y: 0, zoom: 1 }
}

/**
 * The view at another zoom, with the diagram point under `at` (a point of
 * the viewport, in screen pixels) left where it is. The zoom is kept within
 * its bounds, so a wheel at a bound moves nothing.
 */
export function zoomAt(view: FlowView, zoom: number, at: FlowPoint): FlowView {
  // A view is always within the bounds (`Session.setFlowView`); one that is
  // not is read as the nearest view that is, so the ratio is a number.
  const from = clampZoom(view.zoom)
  const next = clampZoom(zoom)
  const ratio = next / from
  return { zoom: next, x: at.x - (at.x - view.x) * ratio, y: at.y - (at.y - view.y) * ratio }
}

/** The viewport `fitView` reads when it is given one with no size. */
export const FIT_FALLBACK = { width: 1200, height: 700 }
/** Screen pixels `fitView` leaves free around the diagram. */
export const FIT_PAD = 24

/**
 * `Fit`: the view that shows all of `bounds` inside a viewport of `size`,
 * centred, with `pad` screen pixels around it, never zoomed in past 1 and
 * never outside the zoom bounds. A viewport with no size (nothing is laid
 * out yet) is read as `FIT_FALLBACK`. An empty diagram is centred at zoom 1.
 */
export function fitView(bounds: Box, size: { width: number; height: number }, pad = FIT_PAD): FlowView {
  const width = size.width > 0 ? size.width : FIT_FALLBACK.width
  const height = size.height > 0 ? size.height : FIT_FALLBACK.height
  const roomX = Math.max(1, width - pad * 2)
  const roomY = Math.max(1, height - pad * 2)
  const zoom = clampZoom(Math.min(1, roomX / Math.max(1, bounds.width), roomY / Math.max(1, bounds.height)))
  return {
    zoom,
    x: (width - bounds.width * zoom) / 2 - bounds.x * zoom,
    y: (height - bounds.height * zoom) / 2 - bounds.y * zoom,
  }
}

// ---------------------------------------------------------------- layout

export const NODE_WIDTH = 360
export const NODE_HEADER = 44
export const STOCK_ROW = 20
/** Width of the lane between two layers that holds the edge labels. */
export const LABEL_LANE = 230

export interface Box {
  x: number
  y: number
  width: number
  height: number
}

/** The height of a node box that lists `rows` stocks. */
export function nodeHeight(rows: number): number {
  return NODE_HEADER + (rows > 0 ? rows : 0) * STOCK_ROW + 8
}

/** The left edge of the layer at `distance`: a layer is one node wide, and
 *  between two layers lie half the layer gap, the label lane, and the other
 *  half of the layer gap. */
export function layerX(distance: number, layerGap: number): number {
  return distance * (NODE_WIDTH + LABEL_LANE + layerGap)
}

export function boxesOverlap(a: Box, b: Box, margin = 0): boolean {
  return a.x < b.x + b.width + margin && b.x < a.x + a.width + margin && a.y < b.y + b.height + margin && b.y < a.y + a.height + margin
}

/** The smallest box that holds every given box; an empty box at the origin when there is none. */
export function boundsOf(boxes: Iterable<Box>): Box {
  let left = Infinity
  let top = Infinity
  let right = -Infinity
  let bottom = -Infinity
  for (const box of boxes) {
    left = Math.min(left, box.x)
    top = Math.min(top, box.y)
    right = Math.max(right, box.x + box.width)
    bottom = Math.max(bottom, box.y + box.height)
  }
  if (left === Infinity) return { x: 0, y: 0, width: 0, height: 0 }
  return { x: left, y: top, width: right - left, height: bottom - top }
}

/** How many pairs of edges between two neighbouring layers cross, for the
 *  given order of each layer. */
function crossings(order: readonly string[][], edges: readonly { a: string; b: string }[], layerOf: Map<string, number>): number {
  const index = new Map<string, number>()
  for (const layer of order) layer.forEach((key, at) => index.set(key, at))
  const between = new Map<number, [number, number][]>()
  for (const edge of edges) {
    const la = layerOf.get(edge.a) as number
    const lb = layerOf.get(edge.b) as number
    if (Math.abs(la - lb) !== 1) continue
    const [near, far] = la < lb ? [edge.a, edge.b] : [edge.b, edge.a]
    const list = between.get(Math.min(la, lb)) ?? []
    list.push([index.get(near) as number, index.get(far) as number])
    between.set(Math.min(la, lb), list)
  }
  let count = 0
  for (const list of between.values()) {
    for (let i = 0; i < list.length; i++) {
      for (let j = i + 1; j < list.length; j++) {
        if ((list[i][0] - list[j][0]) * (list[i][1] - list[j][1]) < 0) count += 1
      }
    }
  }
  return count
}

/**
 * The order of the nodes within each layer, chosen to reduce the crossings of
 * the structural edges (spec 60 §Spacing and layout). Layer 0 keeps snapshot
 * order. Each further layer is ordered by the mean position of its
 * neighbours in the layer before it, then the layers are swept back and
 * forth, and the order with the fewest crossings is kept; snapshot order is
 * kept where it crosses less than every order tried, so the result never
 * crosses more than snapshot order does. Ties keep snapshot order, so the
 * same neighborhood always gets the same order: a new tick moves nothing.
 */
function orderLayers(nodes: readonly ShownNode[], edges: readonly { a: string; b: string }[]): string[][] {
  const layerOf = new Map<string, number>()
  const order: string[][] = []
  const rank = new Map<string, number>()
  for (const node of nodes) {
    layerOf.set(node.key, node.distance)
    rank.set(node.key, rank.size)
    ;(order[node.distance] ??= []).push(node.key)
  }
  for (let at = 0; at < order.length; at++) order[at] ??= []
  const neighbours = new Map<string, string[]>()
  for (const edge of edges) {
    if (!layerOf.has(edge.a) || !layerOf.has(edge.b)) continue
    ;(neighbours.get(edge.a) ?? neighbours.set(edge.a, []).get(edge.a)!).push(edge.b)
    ;(neighbours.get(edge.b) ?? neighbours.set(edge.b, []).get(edge.b)!).push(edge.a)
  }
  // Order layer `at` by the mean index of each node's neighbours in layer `by`.
  const sweep = (current: string[][], at: number, by: number): string[] => {
    const index = new Map(current[by].map((key, position) => [key, position] as const))
    const own = new Map(current[at].map((key, position) => [key, position] as const))
    const mean = (key: string): number => {
      const places = (neighbours.get(key) ?? []).map((other) => index.get(other)).filter((place): place is number => place !== undefined)
      // A node with no neighbour in that layer stays where it is.
      return places.length ? places.reduce((sum, place) => sum + place, 0) / places.length : (own.get(key) as number)
    }
    const means = new Map(current[at].map((key) => [key, mean(key)] as const))
    return [...current[at]].sort(
      (a, b) => (means.get(a) as number) - (means.get(b) as number) || (rank.get(a) as number) - (rank.get(b) as number),
    )
  }
  const current = order.map((layer) => [...layer])
  for (let at = 1; at < current.length; at++) current[at] = sweep(current, at, at - 1)
  let best = current.map((layer) => [...layer])
  let fewest = crossings(best, edges, layerOf)
  for (let round = 0; round < 4 && fewest > 0; round++) {
    // Back towards the focus (layer 0 stays), then forth again.
    for (let at = current.length - 2; at >= 1; at--) current[at] = sweep(current, at, at + 1)
    for (let at = 1; at < current.length; at++) current[at] = sweep(current, at, at - 1)
    const count = crossings(current, edges, layerOf)
    if (count < fewest) {
      fewest = count
      best = current.map((layer) => [...layer])
    }
  }
  return crossings(order, edges, layerOf) < fewest ? order : best
}

/**
 * Tops of stacked boxes, each as near its wished top as the order allows:
 * the tops that minimise the squared distance to `wished` while box `i + 1`
 * starts at least `gap` below the bottom of box `i` (pool adjacent violators).
 */
function stackNear(wished: readonly number[], heights: readonly number[], gap: number): number[] {
  // With the stacking offsets taken out, the tops must only not decrease.
  const offsets: number[] = []
  let offset = 0
  for (let at = 0; at < wished.length; at++) {
    offsets.push(offset)
    offset += heights[at] + gap
  }
  const blocks: { sum: number; count: number }[] = []
  for (let at = 0; at < wished.length; at++) {
    blocks.push({ sum: wished[at] - offsets[at], count: 1 })
    while (blocks.length > 1) {
      const last = blocks[blocks.length - 1]
      const before = blocks[blocks.length - 2]
      if (before.sum / before.count <= last.sum / last.count) break
      before.sum += last.sum
      before.count += last.count
      blocks.pop()
    }
  }
  const tops: number[] = []
  for (const block of blocks) for (let n = 0; n < block.count; n++) tops.push(block.sum / block.count + offsets[tops.length])
  return tops
}

export interface LayoutInput {
  /** Shown nodes, as `neighborhood` gives them. */
  nodes: readonly ShownNode[]
  /** Structural edges between shown nodes. */
  edges: readonly { a: string; b: string }[]
  /** How many stock rows a node lists. */
  rows: (node: ShownNode) => number
  gaps: FlowGaps
  /** Where the operator dropped a node: its top-left corner, by node key. */
  dragged?: Readonly<Record<string, FlowPoint>>
}

/**
 * The layered layout, left to right (spec 60 §Spacing and layout). The hop-0
 * set is the left layer and each further hop the next layer to the right.
 * Within a layer the nodes are ordered to reduce edge crossings and stacked
 * `gaps.node` apart, each as near the middle of its neighbours in the layer
 * before as the stack allows. No two boxes the layout places overlap.
 *
 * A node the operator dragged sits exactly where it was dropped, and its
 * place in its layer stays empty, so dropping a node moves no other node
 * unless it is dropped on one. A laid-out node that would lie on a dropped
 * node moves `gaps.node` below it, and the nodes under it in its layer make
 * room. A dropped position of a node that is not shown is not read. Two
 * dropped nodes lie where the operator put them, also on each other.
 *
 * It is computed from the structure, the row counts and the gaps only: the
 * flows of a tick do not enter it, so a new tick moves no node.
 */
export function layoutLayered(input: LayoutInput): { boxes: Map<string, Box>; bounds: Box } {
  const { nodes, gaps } = input
  const byKey = new Map(nodes.map((node) => [node.key, node] as const))
  const height = (key: string): number => nodeHeight(input.rows(byKey.get(key) as ShownNode))
  const order = orderLayers(nodes, input.edges)
  const neighbours = new Map<string, string[]>()
  for (const edge of input.edges) {
    if (!byKey.has(edge.a) || !byKey.has(edge.b)) continue
    ;(neighbours.get(edge.a) ?? neighbours.set(edge.a, []).get(edge.a)!).push(edge.b)
    ;(neighbours.get(edge.b) ?? neighbours.set(edge.b, []).get(edge.b)!).push(edge.a)
  }

  // Where the layout alone puts every node.
  const placed = new Map<string, Box>()
  order.forEach((layer, distance) => {
    const heights = layer.map(height)
    let tops: number[]
    if (distance === 0) {
      tops = stackNear(layer.map(() => 0), heights, gaps.node)
    } else {
      let below = 0
      const wished = layer.map((key, at) => {
        const centres = (neighbours.get(key) ?? [])
          .map((other) => placed.get(other))
          // Only the layers to the left are placed so far.
          .filter((box): box is Box => box !== undefined)
          .map((box) => box.y + box.height / 2)
        // A node with no neighbour to the left follows the one above it.
        const wish = centres.length ? centres.reduce((sum, centre) => sum + centre, 0) / centres.length - heights[at] / 2 : below
        below = wish + heights[at] + gaps.node
        return wish
      })
      tops = stackNear(wished, heights, gaps.node)
    }
    layer.forEach((key, at) => {
      placed.set(key, { x: layerX(distance, gaps.layer), y: Math.round(tops[at]), width: NODE_WIDTH, height: heights[at] })
    })
  })

  // Dropped nodes sit where they were dropped. Every other node that would
  // lie on one moves below it, and the nodes under it in its layer make room.
  const dragged = input.dragged ?? {}
  const pinned: Box[] = []
  for (const node of nodes) {
    const at = Object.prototype.hasOwnProperty.call(dragged, node.key) ? dragged[node.key] : undefined
    if (at) pinned.push({ x: at.x, y: at.y, width: NODE_WIDTH, height: height(node.key) })
  }
  const boxes = new Map<string, Box>()
  if (pinned.length) {
    for (const layer of order) {
      let floor = -Infinity
      for (const key of layer) {
        if (Object.prototype.hasOwnProperty.call(dragged, key)) continue
        const box = { ...(placed.get(key) as Box) }
        box.y = Math.max(box.y, floor)
        // Below every dropped node it would touch, however many lie in the way.
        for (let moved = true; moved; ) {
          moved = false
          for (const pin of pinned) {
            if (boxesOverlap(box, pin)) {
              box.y = pin.y + pin.height + gaps.node
              moved = true
            }
          }
        }
        floor = box.y + box.height + gaps.node
        placed.set(key, box)
      }
    }
  }
  // In the order the nodes are shown.
  for (const node of nodes) {
    const at = Object.prototype.hasOwnProperty.call(dragged, node.key) ? dragged[node.key] : undefined
    const box = placed.get(node.key) as Box
    boxes.set(node.key, at ? { ...box, x: at.x, y: at.y } : box)
  }
  return { boxes, bounds: boundsOf(boxes.values()) }
}
