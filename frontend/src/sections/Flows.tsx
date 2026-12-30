import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  COLUMN_GAP,
  FLOW_LAYERS,
  HOPS_MAX,
  HOPS_MIN,
  buildGraph,
  layoutNodes,
  listHoldsTick,
  neighborhood,
  nodeKey,
  popLink,
  resolveFocus,
  stocksOf,
  tickFlows,
} from '../flows'
import type { Box, FlowEdge, FlowGraph, FlowNode, Neighborhood, ShownNode, Stock, TickFlows } from '../flows'
import { fmtAmount, fmtCount } from '../format'
import { useSession, useSessionState } from '../session/context'
import { commandsEnabled } from '../session/session'
import type { FlowLayer, LogEntry, LogId, Snapshot } from '../types'

const KIND_LABEL: Record<FlowNode['kind'], string> = { vendor: 'vendor', product: 'product', pop: 'pop', mal: 'MAL' }

/** Which held list carries the events of each layer (spec 52 §Neighborhood flows). */
const LAYER_LIST: Record<FlowLayer, LogId> = { money: 'accounts', settlement: 'books', messages: 'pipeline', population: 'logs' }

type FlowKind = 'money' | 'settlement' | 'messages'

/** The word a flow line carries, and what one summed event of it is called. */
const FLOW_WORD: Record<FlowKind, { line: string; name: string; one: string; many: string }> = {
  money: { line: 'money', name: 'Money', one: 'transfer', many: 'transfers' },
  settlement: { line: 'settlement', name: 'Settlement', one: 'payment', many: 'payments' },
  messages: { line: 'message', name: 'Message', one: 'intent', many: 'intents' },
}

/** A layer that is off, or whose tick is not held, reads no line. */
const NO_LINES: readonly LogEntry[] = []

const PAD = 12
const LABEL_WIDTH = 230
const LABEL_ROW = 18
/** Border and padding of a label box, above and below its rows. */
const LABEL_FRAME = 4
/** Clear space kept between two label boxes. */
const LABEL_GAP = 2

/** One entry of an edge label: a flow of the tick (a button) or a Population figure (text). */
interface EdgeItem {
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

interface Pair {
  /** `a` is the nearer ring, or the upper node of one ring. */
  a: string
  b: string
  items: EdgeItem[]
}

interface DrawnPair {
  id: string
  pair: Pair
  path: string
  rank: FlowKind | 'structure'
  /** Where the label of the pair sits; null when the pair lists nothing. */
  labelBox: Box | null
}

interface Scene {
  drawn: DrawnPair[]
  width: number
  height: number
}

function pairId(x: string, y: string): string {
  return x < y ? `${x}\u0000${y}` : `${y}\u0000${x}`
}

/** A node in words: its label, and its id when the label is not the id. */
function nodeName(node: FlowNode): string {
  return node.label === node.id ? node.id : `${node.label} (${node.id})`
}

/**
 * A free place for a label box in one gap: at `centre` when nothing is there,
 * else the nearest free slot below or above it, a row at a time. Never above
 * the canvas.
 */
function placeLabel(placed: readonly Box[], x: number, centre: number, height: number): Box {
  const free = (y: number): boolean =>
    !placed.some(
      (p) => x < p.x + p.width && p.x < x + LABEL_WIDTH && y < p.y + p.height + LABEL_GAP && p.y < y + height + LABEL_GAP,
    )
  const start = Math.max(0, centre - height / 2)
  for (let step = 0; ; step++) {
    const below = start + step * LABEL_ROW
    if (free(below)) return { x, y: below, width: LABEL_WIDTH, height }
    const above = start - step * LABEL_ROW
    if (step > 0 && above >= 0 && free(above)) return { x, y: above, width: LABEL_WIDTH, height }
  }
}

/**
 * What is drawn between the nodes: one line per joined pair, and beside it
 * one label box that lists every flow of the tick between the two and, with
 * Population on, the figures of that structural edge. Pure: the same inputs
 * give the same picture.
 */
function buildScene(input: {
  graph: FlowGraph
  hood: Neighborhood
  flows: TickFlows
  boxes: Map<string, Box>
  size: { width: number; height: number }
  snapshot: Snapshot
  population: boolean
  tick: number
  dp: number
}): Scene {
  const { graph, hood, flows, boxes, snapshot, tick, dp } = input
  const box = (key: string): Box => boxes.get(key) as Box
  const node = (key: string): FlowNode => graph.nodes.get(key) as FlowNode
  const before = (x: string, y: string): boolean => {
    const bx = box(x)
    const by = box(y)
    return bx.x < by.x || (bx.x === by.x && bx.y <= by.y)
  }

  const pairs = new Map<string, Pair>()
  const pairOf = (x: string, y: string): Pair => {
    const id = pairId(x, y)
    let pair = pairs.get(id)
    if (!pair) {
      pair = before(x, y) ? { a: x, b: y, items: [] } : { a: y, b: x, items: [] }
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
      const sameColumn = box(pair.a).x === box(pair.b).x
      const arrow = edge.from === pair.a ? (sameColumn ? '↓' : '→') : sameColumn ? '↑' : '←'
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
          // A money edge keeps the product filter when the focus is a product
          // end of it: the product of that side on every transfer it sums. An
          // end the focus is only as a holder is not one, since the product
          // filter of Accounts / Movements would leave those transfers out.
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

  // Curves and label boxes. A line leaves the right side of `a`. Its label
  // sits in the gap to the right of `a`'s column, which no node box enters, at
  // the height of the line's middle or in the nearest free slot.
  const placed: Box[] = []
  const drawn: DrawnPair[] = [...pairs.values()].map((pair) => {
    const a = box(pair.a)
    const b = box(pair.b)
    const ay = a.y + a.height / 2
    const by = b.y + b.height / 2
    const sameColumn = a.x === b.x
    const ax = a.x + a.width
    const bx = sameColumn ? b.x + b.width : b.x
    const bend = sameColumn ? COLUMN_GAP * 0.5 : (bx - ax) / 2
    const path = sameColumn
      ? `M ${ax} ${ay} C ${ax + bend} ${ay}, ${bx + bend} ${by}, ${bx} ${by}`
      : `M ${ax} ${ay} C ${ax + bend} ${ay}, ${bx - bend} ${by}, ${bx} ${by}`
    const has = (layer: FlowLayer): boolean => pair.items.some((item) => item.layer === layer)
    const rank = has('money') ? 'money' : has('settlement') ? 'settlement' : has('messages') ? 'messages' : 'structure'
    let labelBox: Box | null = null
    const rows = pair.items.reduce((sum, item) => sum + item.lines.length, 0)
    if (rows) {
      labelBox = placeLabel(placed, ax + (COLUMN_GAP - LABEL_WIDTH) / 2, (ay + by) / 2, rows * LABEL_ROW + LABEL_FRAME)
      placed.push(labelBox)
    }
    return { id: pairId(pair.a, pair.b), pair, path, rank, labelBox }
  })
  return {
    drawn,
    width: Math.max(input.size.width, ...placed.map((p) => p.x + p.width)) + PAD * 2,
    height: Math.max(input.size.height, ...placed.map((p) => p.y + p.height)) + PAD * 2,
  }
}

/** Scrolls the least that shows `el` whole. Nothing where there is no layout to scroll. */
function bringIntoView(el: Element | null | undefined): void {
  if (el && typeof el.scrollIntoView === 'function') el.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}

/**
 * Flows (spec 60 §Neighborhood flows, ADR-0011). The operator focuses one
 * node and sees the neighborhood within the hop count: structure and stocks
 * from the latest snapshot, flows from the held events of that snapshot's
 * tick. Nothing is interpolated between ticks, and nothing here is a command:
 * focus, hop count and layers are client state.
 */
export function Flows() {
  const session = useSession()
  const state = useSessionState()
  const snapshot = state.snapshot
  const dp = state.amountScaleDp
  const { hops, layers } = state.flows
  // The label box under the pointer or holding keyboard focus: its line and
  // its two nodes are marked, so a label that had to move away from its line
  // still reads as that line's. Not session state: it is where the pointer is.
  const [marked, setMarked] = useState<string | null>(null)

  const graph = useMemo(() => buildGraph(snapshot), [snapshot])
  const focusRef = resolveFocus(snapshot, state.flows.focus)
  const focusKey = focusRef ? nodeKey(focusRef.kind, focusRef.id) : null
  const hood = useMemo(() => {
    const focus = focusKey === null ? undefined : graph.nodes.get(focusKey)
    return focus ? neighborhood(graph, focus, hops) : null
  }, [graph, focusKey, hops])

  const canvas = useRef<HTMLDivElement>(null)
  // A refocus redraws with the new focus in the first column, wherever the
  // diagram was scrolled to: the focus node is brought into view. Only a
  // change of focus does this; a new tick, another hop count or a layer
  // toggle leaves the scroll where the operator put it.
  const focusShown = useRef(focusKey)
  useLayoutEffect(() => {
    const was = focusShown.current
    focusShown.current = focusKey
    if (was !== null && focusKey !== null && was !== focusKey) bringIntoView(canvas.current?.querySelector('[data-focus]'))
  }, [focusKey])
  // Whether the last press in the diagram was a pointer's, not a key's. A
  // control the keyboard reaches is scrolled into view (a browser leaves a
  // focused control that is partly visible where it is); a click never
  // shifts the diagram.
  const pointerPress = useRef(false)
  const pointerDown = () => {
    pointerPress.current = true
  }

  // The frame: the latest snapshot and the events of its tick (spec 60 §Tick
  // and missing history). Before the first commit there is no committed tick,
  // so there are no flows.
  const tick = typeof snapshot?.tick_id === 'number' ? snapshot.tick_id : 0
  const committed = tick > 0
  // A layer's flows are held when the fill or the stream delivered that tick
  // in full and the line cap has not cut into it.
  const tickHeld = committed && state.flowsHeldFrom !== null && tick >= state.flowsHeldFrom
  const lines = (layer: FlowLayer): readonly LogEntry[] => state.logs[LAYER_LIST[layer]]
  const held = (layer: FlowLayer): boolean => tickHeld && listHoldsTick(lines(layer), state.lineCap, tick)
  // Only a layer that is on and held is read, so a line written to the list of
  // another layer does not sum the tick again.
  const read = (layer: FlowLayer): readonly LogEntry[] => (layers[layer] && held(layer) ? lines(layer) : NO_LINES)
  const accounts = read('money')
  const books = read('settlement')
  const pipeline = read('messages')
  const logs = read('population')
  const flows = useMemo(
    () => (hood ? tickFlows(graph, hood.shown, tick, { accounts, books, pipeline, logs }) : null),
    [graph, hood, tick, accounts, books, pipeline, logs],
  )

  const stocks = useMemo(() => {
    const out = new Map<string, Stock[]>()
    if (hood && layers.money) for (const node of hood.nodes) out.set(node.key, stocksOf(node, snapshot))
    return out
  }, [hood, layers.money, snapshot])

  const layout = useMemo(
    () => (hood ? layoutNodes(hood.nodes, (node) => stocks.get(node.key)?.length ?? 0) : null),
    [hood, stocks],
  )

  const population = layers.population
  const scene = useMemo(
    () =>
      snapshot && hood && flows && layout
        ? buildScene({ graph, hood, flows, boxes: layout.boxes, size: layout, snapshot, population, tick, dp })
        : null,
    [graph, hood, flows, layout, snapshot, population, tick, dp],
  )

  if (!snapshot) {
    return (
      <p className="tone-muted m-0" data-testid="flows-empty">
        No world is loaded: no snapshot has been received.
      </p>
    )
  }
  if (!hood || !layout || !scene) {
    return (
      <p className="tone-muted m-0" data-testid="flows-empty">
        The snapshot carries no vendor, so there is no node to focus.
      </p>
    )
  }

  const notHeld = committed ? FLOW_LAYERS.filter((layer) => layers[layer.id] && !held(layer.id)) : []
  const focus = hood.focus
  const boxes = layout.boxes
  const { drawn, width, height } = scene
  const markedPair = marked === null ? undefined : drawn.find((entry) => entry.id === marked)?.pair
  const unmark = (id: string) => setMarked((current) => (current === id ? null : current))

  const openStock = (stock: Stock) => {
    const target = stock.target
    if (target.kind === 'product') session.openAccountsBalances(target.productId)
    // A Pop's cash in hand or bank claim: the Balances row the World / Pops
    // link opens (spec 60 §Container kinds).
    else if (target.kind === 'balances') session.openBalancesRow(target.target)
    else if (target.kind === 'pop') session.openParty(target.popId)
    else session.openParty(target.malId)
  }

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <div role="group" aria-label="Hops" className="flex items-center gap-1">
          <span className="tone-muted">Hops</span>
          {/* aria-disabled, not disabled: a button that disables itself under
              the keyboard would drop focus to the page at 0 and at 8. */}
          <button
            type="button"
            className="btn"
            aria-label="Decrease hops"
            aria-disabled={hops <= HOPS_MIN}
            onClick={() => hops > HOPS_MIN && session.setFlowHops(hops - 1)}
          >
            −
          </button>
          <output className="w-6 text-center font-bold" aria-label="Hop count" data-testid="flows-hops">
            {hops}
          </output>
          <button
            type="button"
            className="btn"
            aria-label="Increase hops"
            aria-disabled={hops >= HOPS_MAX}
            onClick={() => hops < HOPS_MAX && session.setFlowHops(hops + 1)}
          >
            +
          </button>
        </div>
        <div role="group" aria-label="Layers" className="flex items-center gap-1">
          <span className="tone-muted">Layers</span>
          {FLOW_LAYERS.map((layer) => (
            <button
              key={layer.id}
              type="button"
              className="btn"
              aria-pressed={layers[layer.id]}
              onClick={() => session.setFlowLayer(layer.id, !layers[layer.id])}
            >
              {layer.label}
            </button>
          ))}
        </div>
        <span data-testid="flows-focus">
          <span className="tone-muted">Focus </span>
          {KIND_LABEL[focus.kind]} · {nodeName(focus)}
        </span>
        <span className="tone-muted" data-testid="flows-frame">
          {committed ? `Stocks: latest snapshot. Flows: tick ${fmtCount(tick)}.` : 'Stocks: latest snapshot. No tick has committed yet, so there are no flows.'}
        </span>
      </div>
      <p className="tone-muted m-0 text-xs" data-testid="flows-shown">
        {fmtCount(hood.nodes.length)} of {fmtCount(graph.nodes.size)} nodes within {fmtCount(hops)} {hops === 1 ? 'hop' : 'hops'}.{' '}
        {hood.complete && (
          <span data-testid="flows-complete">
            The neighborhood is complete: the focus reaches no node beyond {fmtCount(hood.reach)}{' '}
            {hood.reach === 1 ? 'hop' : 'hops'}, so a higher count adds nothing.
          </span>
        )}{' '}
        Click a node to focus it; a stock or a flow opens its list.
      </p>
      {notHeld.length > 0 && (
        <p className="tone-warning m-0 text-xs" role="status" data-testid="flows-not-held">
          The flows of tick {fmtCount(tick)} are not held in this window ({notHeld.map((layer) => layer.label).join(', ')}), so
          they are not drawn. Stocks still show the latest snapshot.
        </p>
      )}
      {!commandsEnabled(state) && (
        <p className="tone-warning m-0 text-xs" data-testid="flows-no-stream">
          No live stream: this is the last frame held.
          {committed && ` Flow figures are those of tick ${fmtCount(tick)}, the last tick held.`}
        </p>
      )}
      <section
        role="region"
        aria-label="Neighborhood diagram"
        tabIndex={0}
        className="panel min-h-32 flex-1 overflow-auto text-xs"
        onPointerDownCapture={pointerDown}
        onMouseDownCapture={pointerDown}
        onKeyDownCapture={() => {
          pointerPress.current = false
        }}
        onBlur={(event) => {
          // Focus left the diagram: the next focus in it is not this press's.
          if (!event.currentTarget.contains(event.relatedTarget)) pointerPress.current = false
        }}
      >
        <div
          ref={canvas}
          className="relative"
          style={{ width, height }}
          data-testid="flows-canvas"
          onFocus={(event) => {
            // `:focus-visible` is the browser's own word on keyboard focus; the
            // press flag covers an environment that matches it on every focus.
            const control: Element = event.target
            if (!pointerPress.current && control.matches(':focus-visible')) bringIntoView(control)
          }}
        >
          <svg className="absolute left-0 top-0" width={width} height={height} aria-hidden="true">
            <g transform={`translate(${PAD} ${PAD})`}>
              {drawn.map(({ id, path, rank }) => (
                <path key={id} d={path} className={`flow-edge flow-edge-${rank}`} data-edge={rank} data-marked={id === marked || undefined} />
              ))}
            </g>
          </svg>
          {hood.nodes.map((node: ShownNode) => {
            const box = boxes.get(node.key) as Box
            const isFocus = node.key === focus.key
            const name = `${KIND_LABEL[node.kind]} ${nodeName(node)}`
            return (
              <div
                key={node.key}
                role="group"
                aria-label={name}
                className="flow-node"
                data-node={node.key}
                data-kind={node.kind}
                data-distance={node.distance}
                data-focus={isFocus || undefined}
                data-end={(markedPair !== undefined && (node.key === markedPair.a || node.key === markedPair.b)) || undefined}
                style={{ left: box.x + PAD, top: box.y + PAD, width: box.width, height: box.height }}
              >
                {/* The names are spelled out: the visible parts sit in spans
                    that a spoken name would run together. */}
                <button
                  type="button"
                  className="flow-node-head"
                  aria-pressed={isFocus}
                  aria-label={name}
                  title={name}
                  onClick={() => session.setFlowFocus({ kind: node.kind, id: node.id })}
                >
                  <span className="tone-muted">{KIND_LABEL[node.kind]}</span> <span className="font-bold">{node.label}</span>
                  <br />
                  <span className="tone-muted">{node.id}</span>
                </button>
                {(stocks.get(node.key) ?? []).map((stock) => {
                  const amount = fmtAmount(stock.value, dp, stock.currency)
                  const stockName = `Stock of ${name}: ${stock.label} ${amount}`
                  return (
                    <button
                      key={stock.key}
                      type="button"
                      className="flow-stock link"
                      data-stock={stock.key}
                      aria-label={stockName}
                      title={stockName}
                      onClick={() => openStock(stock)}
                    >
                      <span className="flow-stock-label">{stock.label}</span>
                      <span className="flow-stock-amount">{amount}</span>
                    </button>
                  )
                })}
              </div>
            )
          })}
          {drawn.map(({ id, pair, labelBox }) =>
            labelBox ? (
              <div
                key={id}
                role="group"
                aria-label={`Between ${nodeName(graph.nodes.get(pair.a) as FlowNode)} and ${nodeName(graph.nodes.get(pair.b) as FlowNode)}`}
                className="flow-label"
                data-edge-label={`${pair.a}|${pair.b}`}
                onMouseEnter={() => setMarked(id)}
                onMouseLeave={() => unmark(id)}
                onFocus={() => setMarked(id)}
                onBlur={() => unmark(id)}
                style={{ left: labelBox.x + PAD, top: labelBox.y + PAD, width: labelBox.width, height: labelBox.height }}
              >
                {pair.items.map((item) => {
                  const flow = item.flow
                  const lines = item.lines.map((line, index) => (
                    <span key={index} className="flow-line">
                      {line}
                    </span>
                  ))
                  return flow ? (
                    <button
                      key={item.key}
                      type="button"
                      className={`flow-item link flow-item-${item.layer}`}
                      data-flow={item.layer}
                      aria-label={flow.name}
                      title={flow.name}
                      onClick={() => session.openFlow(flow.kind, tick, { product: flow.product, intentId: flow.intentId })}
                    >
                      {lines}
                    </button>
                  ) : (
                    // A figure, not a control: named in full like the flows
                    // beside it, so that a line the box cuts can still be read.
                    <span
                      key={item.key}
                      role="img"
                      className="flow-item tone-muted"
                      data-flow={item.layer}
                      aria-label={item.figure}
                      title={item.figure}
                    >
                      {lines}
                    </span>
                  )
                })}
              </div>
            ) : null,
          )}
        </div>
      </section>
    </div>
  )
}
