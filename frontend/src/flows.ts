// The neighborhood diagram (spec 60 §Neighborhood flows, spec 52
// §Neighborhood flows, ADR-0011). Pure functions: the structural graph and
// the stocks come from the latest snapshot, the flows from the held events of
// that snapshot's tick. Nothing here is accumulated across ticks, and no
// vendor, product or Pop id is written here: every id comes from the
// snapshot or from an event payload. Field and event names are contract
// tokens of spec 52.

import { KIND_WORDS, describeContainer, popCashTarget, popClaimTarget, stockLabel } from './containers'
import type { BalancesTarget } from './containers'
import { amountNumber } from './format'
import type {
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

export const FLOW_LAYERS: readonly { id: FlowLayer; label: string }[] = [
  { id: 'money', label: 'Money' },
  { id: 'settlement', label: 'Settlement' },
  { id: 'population', label: 'Population' },
  { id: 'messages', label: 'Messages' },
]

/** Money and Settlement are on; Population and Messages are off (ADR-0011 decision 8). */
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

// ---------------------------------------------------------------- layout

export const NODE_WIDTH = 360
export const NODE_HEADER = 44
export const STOCK_ROW = 20
export const COLUMN_GAP = 260
export const ROW_GAP = 24

export interface Box {
  x: number
  y: number
  width: number
  height: number
}

/**
 * A fixed layout: one column per hop distance, nodes stacked in order. It is
 * computed, not measured, so the picture is the same wherever it is drawn.
 */
export function layoutNodes(nodes: readonly ShownNode[], rows: (node: ShownNode) => number): {
  boxes: Map<string, Box>
  width: number
  height: number
} {
  const boxes = new Map<string, Box>()
  const bottoms = new Map<number, number>()
  let width = 0
  let height = 0
  for (const node of nodes) {
    const y = bottoms.get(node.distance) ?? 0
    const box: Box = {
      x: node.distance * (NODE_WIDTH + COLUMN_GAP),
      y,
      width: NODE_WIDTH,
      height: NODE_HEADER + rows(node) * STOCK_ROW + 8,
    }
    boxes.set(node.key, box)
    bottoms.set(node.distance, y + box.height + ROW_GAP)
    width = Math.max(width, box.x + box.width)
    height = Math.max(height, y + box.height)
  }
  // Room on the right for the curves and labels of edges inside the last column.
  return { boxes, width: width + COLUMN_GAP, height }
}
