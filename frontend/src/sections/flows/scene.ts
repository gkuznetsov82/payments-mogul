// What the Flows canvas draws between the nodes (spec 60 §Neighborhood flows
// and §Flows navigation, layout and layer names): one line per joined pair,
// the label box on it, and the marks that travel along it. Pure: the same
// inputs give the same picture. No world id is written here.

import { LABEL_LANE, boundsOf, popLink } from '../../flows'
import type { Box, FlowEdge, FlowGraph, FlowNode, Neighborhood, TickFlows } from '../../flows'
import { comesFirst, edgeRoute, placeLabel, reverseRoute, routeBounds, routeMiddle, routePath, sameColumn } from '../../flowsCanvas'
import type { Route } from '../../flowsCanvas'
import { fmtAmount, fmtCount } from '../../format'
import type { FlowLayer, Snapshot } from '../../types'

export const KIND_LABEL: Record<FlowNode['kind'], string> = { vendor: 'vendor', product: 'product', pop: 'pop', mal: 'MAL' }

export type FlowKind = 'money' | 'settlement' | 'messages'

/**
 * The word a flow line carries, the word its spoken name starts with, and
 * what one summed event of it is called. The layer ids are those of handoff
 * 95; the operator reads them as Transfers and Payments (handoff 103).
 */
const FLOW_WORD: Record<FlowKind, { line: string; name: string; one: string; many: string }> = {
  money: { line: 'transfer', name: 'Transfers', one: 'transfer', many: 'transfers' },
  settlement: { line: 'payment', name: 'Payments', one: 'payment', many: 'payments' },
  messages: { line: 'message', name: 'Message', one: 'intent', many: 'intents' },
}

export const LABEL_WIDTH = LABEL_LANE
export const LABEL_ROW = 18
/** Border and padding of a label box, above and below its rows. */
export const LABEL_FRAME = 4

/** One entry of an edge label: a flow of the tick (a button) or a Population figure (text). */
export interface EdgeItem {
  key: string
  layer: FlowLayer
  /** One line, or two: a message is its `intent_id`, then its amount, and a
   *  link is its onboarded count, then its active count, so that no figure is
   *  pushed out of the box. */
  lines: string[]
  /** A Population figure in full, with the two nodes it lies between: its
   *  title and its spoken name. */
  figure?: string
  /** A flow: its spoken name, with both ends spelled out, and the list it opens. */
  flow?: { name: string; kind: FlowKind; product?: string; intentId?: string }
}

export interface Pair {
  /** `a` is the left node, or the upper node of one column. */
  a: string
  b: string
  items: EdgeItem[]
}

export interface DrawnPair {
  id: string
  pair: Pair
  /** The line, from `a` to `b`. */
  path: string
  rank: FlowKind | 'structure'
  /** Where the label of the pair sits; null when the pair lists nothing. */
  labelBox: Box | null
}

/** A mark that travels once along the line of a pair (spec 60 §Motion). */
export interface MarkSpec {
  key: string
  layer: 'money' | 'settlement'
  /** Node keys: the sending end and the receiving end. */
  from: string
  to: string
  /** The line of the pair, run from the sending end to the receiving end. */
  path: string
}

export interface Scene {
  drawn: DrawnPair[]
  /** One per Transfers edge and per Payments edge, each direction apart. */
  marks: MarkSpec[]
  /** The smallest box that holds every node box, every label box and every line. */
  bounds: Box
}

export function pairId(x: string, y: string): string {
  return x < y ? `${x}\u0000${y}` : `${y}\u0000${x}`
}

/** A node in words: its label, and its id when the label is not the id. */
export function nodeName(node: FlowNode): string {
  return node.label === node.id ? node.id : `${node.label} (${node.id})`
}

/**
 * One line per joined pair, and on it one label box that lists every flow of
 * the tick between the two and, with Population on, the figures of that
 * structural edge. A line is computed from its two boxes wherever they are,
 * and is led around the box of any other node that stands in its way. Its
 * label sits at the middle of the line, moved the least that keeps it off
 * every node box and off every other label (spec 60 §Spacing and layout).
 */
export function buildScene(input: {
  graph: FlowGraph
  hood: Neighborhood
  flows: TickFlows
  boxes: Map<string, Box>
  snapshot: Snapshot
  population: boolean
  tick: number
  dp: number
  /** The layer gap: a line within one column bulges into the label lane. */
  layerGap: number
}): Scene {
  const { graph, hood, flows, boxes, snapshot, tick, dp } = input
  const box = (key: string): Box => boxes.get(key) as Box
  const node = (key: string): FlowNode => graph.nodes.get(key) as FlowNode

  const pairs = new Map<string, Pair>()
  const pairOf = (x: string, y: string): Pair => {
    const id = pairId(x, y)
    let pair = pairs.get(id)
    if (!pair) {
      pair = comesFirst(box(x), box(y)) ? { a: x, b: y, items: [] } : { a: y, b: x, items: [] }
      pairs.set(id, pair)
    }
    return pair
  }
  for (const edge of hood.edges) pairOf(edge.a, edge.b)

  // Population: the figures of a structural edge. The pairs so far are the
  // structural edges only.
  if (input.population) {
    for (const pair of pairs.values()) {
      const a = node(pair.a)
      const b = node(pair.b)
      const pop = a.kind === 'pop' ? a : b.kind === 'pop' ? b : null
      if (!pop) continue
      const other = pop === a ? b : a
      if (other.kind === 'product') {
        // The link of that Pop to that instrument: its counts, when carried.
        const link = popLink(snapshot, pop.id, other.id)
        // A line each: side by side, the second count is cut from five digits on.
        const lines: string[] = []
        if (typeof link?.onboarded_count === 'number') lines.push(`onboarded ${fmtCount(link.onboarded_count)}`)
        if (typeof link?.active_count === 'number') lines.push(`active ${fmtCount(link.active_count)}`)
        if (lines.length) {
          const figure = `Population of ${nodeName(pop)} on ${nodeName(other)}: ${lines.join(' · ')}`
          pair.items.push({ key: 'population', layer: 'population', lines, figure })
        }
      } else if (other.kind === 'mal') {
        const absorbed = flows.absorbed.get(pop.key)
        if (absorbed) {
          const amount = fmtAmount(absorbed.amount, dp, absorbed.currency)
          const figure = `Absorbed amount of tick ${tick} from ${nodeName(pop)} to ${nodeName(other)}: ${amount}`
          pair.items.push({ key: 'absorbed', layer: 'population', lines: [`absorbed ${amount}`], figure })
        }
      }
    }
  }

  const focus = hood.focus
  const addFlows = (kind: FlowKind, edges: readonly FlowEdge[]): void => {
    const word = FLOW_WORD[kind]
    for (const edge of edges) {
      const pair = pairOf(edge.from, edge.to)
      const column = sameColumn(box(pair.a), box(pair.b))
      const arrow = edge.from === pair.a ? (column ? '↓' : '→') : column ? '↑' : '←'
      const amount = fmtAmount(edge.amount, dp, edge.currency)
      const what = edge.intentId ? `${edge.intentId} ${amount}` : amount
      const times = edge.count > 1 && kind === 'messages' ? ` ×${fmtCount(edge.count)}` : ''
      const summed = `${fmtCount(edge.count)} ${edge.count === 1 ? word.one : word.many}`
      pair.items.push({
        key: `${kind}:${edge.from}:${edge.to}:${edge.currency ?? ''}:${edge.intentId ?? ''}`,
        layer: kind,
        lines: edge.intentId
          ? [`${arrow} ${word.line} ${edge.intentId}`, `\u00a0\u00a0${amount}${times}`]
          : [`${arrow} ${word.line} ${amount}`],
        flow: {
          name: `${word.name} flow of tick ${tick} from ${nodeName(node(edge.from))} to ${nodeName(node(edge.to))}: ${what} (${summed})`,
          kind,
          // A transfer edge keeps the product filter when the focus is a
          // product end of it: the product of that side on every transfer it
          // sums. An end the focus is only as a holder is not one, since the
          // product filter of Accounts / Movements would leave those out.
          product:
            kind === 'money' &&
            focus.kind === 'product' &&
            ((edge.from === focus.key && edge.fromByProduct) || (edge.to === focus.key && edge.toByProduct))
              ? focus.id
              : undefined,
          intentId: edge.intentId,
        },
      })
    }
  }
  addFlows('money', flows.money)
  addFlows('settlement', flows.settlement)
  addFlows('messages', flows.messages)

  // Lines and label boxes. A line within one column bulges to the right far
  // enough that its middle lies in the label lane beside the column.
  const bulge = ((LABEL_LANE + input.layerGap) * 2) / 3
  const nodeBoxes = hood.nodes.map((shown) => box(shown.key))
  const labels: Box[] = []
  const routes = new Map<string, { pair: Pair; route: Route }>()
  const drawn: DrawnPair[] = [...pairs.values()].map((pair) => {
    const id = pairId(pair.a, pair.b)
    // A line does not run behind the box of a node that is not one of its
    // ends: it is led around it.
    const others = hood.nodes.filter((shown) => shown.key !== pair.a && shown.key !== pair.b).map((shown) => box(shown.key))
    const route = edgeRoute(box(pair.a), box(pair.b), bulge, others)
    routes.set(id, { pair, route })
    const has = (layer: FlowLayer): boolean => pair.items.some((item) => item.layer === layer)
    const rank = has('money') ? 'money' : has('settlement') ? 'settlement' : has('messages') ? 'messages' : 'structure'
    let labelBox: Box | null = null
    const rows = pair.items.reduce((sum, item) => sum + item.lines.length, 0)
    if (rows) {
      labelBox = placeLabel(routeMiddle(route), { width: LABEL_WIDTH, height: rows * LABEL_ROW + LABEL_FRAME }, nodeBoxes, labels)
      labels.push(labelBox)
    }
    return { id, pair, path: routePath(route), rank, labelBox }
  })

  // One mark per Transfers edge and per Payments edge: two currencies between
  // the same two ends, the same way, travel as one.
  const marks: MarkSpec[] = []
  const marked = new Set<string>()
  for (const edge of [...flows.money, ...flows.settlement]) {
    const layer = edge.layer as 'money' | 'settlement'
    const key = `${layer}:${edge.from}:${edge.to}`
    const line = routes.get(pairId(edge.from, edge.to))
    if (marked.has(key) || !line) continue
    marked.add(key)
    const route = edge.from === line.pair.a ? line.route : reverseRoute(line.route)
    marks.push({ key, layer, from: edge.from, to: edge.to, path: routePath(route) })
  }

  // What `Fit` shows: the nodes, the labels, and the lines where they run
  // beside the nodes (a line within one layer, a line led around a box).
  const lines = [...routes.values()].map((line) => routeBounds(line.route))
  return { drawn, marks, bounds: boundsOf([...nodeBoxes, ...labels, ...lines]) }
}
