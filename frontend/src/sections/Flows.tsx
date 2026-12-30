import { useMemo } from 'react'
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
import type { Box, FlowEdge, FlowNode, ShownNode, Stock } from '../flows'
import { fmtAmount, fmtCount } from '../format'
import { useSession, useSessionState } from '../session/context'
import { commandsEnabled } from '../session/session'
import type { FlowLayer, LogId } from '../types'

const KIND_LABEL: Record<FlowNode['kind'], string> = { vendor: 'vendor', product: 'product', pop: 'pop', mal: 'MAL' }

/** Which held list carries the events of each layer (spec 52 §Neighborhood flows). */
const LAYER_LIST: Record<FlowLayer, LogId> = { money: 'accounts', settlement: 'books', messages: 'pipeline', population: 'logs' }

const PAD = 12
const LABEL_WIDTH = 230
const LABEL_ROW = 18

/** One line of an edge label: a flow of the tick (a button) or a Population figure (text). */
interface EdgeItem {
  key: string
  layer: FlowLayer
  text: string
  /** Spoken name of a flow, with both ends spelled out. */
  name?: string
  onOpen?: () => void
}

interface Pair {
  /** `a` is the nearer ring, or the upper node of one ring. */
  a: string
  b: string
  structural: boolean
  items: EdgeItem[]
}

function pairId(x: string, y: string): string {
  return x < y ? `${x}\u0000${y}` : `${y}\u0000${x}`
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

  const graph = useMemo(() => buildGraph(snapshot), [snapshot])
  const focusRef = resolveFocus(snapshot, state.flows.focus)
  const focusKey = focusRef ? nodeKey(focusRef.kind, focusRef.id) : null
  const hood = useMemo(() => {
    const focus = focusKey === null ? undefined : graph.nodes.get(focusKey)
    return focus ? neighborhood(graph, focus, hops) : null
  }, [graph, focusKey, hops])

  const tick = typeof snapshot?.tick_id === 'number' ? snapshot.tick_id : 0
  const { accounts, books, pipeline, logs } = state.logs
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

  if (!snapshot || !hood || !flows || !layout) {
    return (
      <p className="tone-muted m-0" data-testid="flows-empty">
        No world is loaded: no snapshot has been received.
      </p>
    )
  }

  // Before the first commit there is no committed tick, so there are no flows.
  const committed = tick > 0
  // A layer's flows are held when the fill or the stream delivered that tick
  // in full and the line cap has not cut into it.
  const tickHeld = state.flowsHeldFrom !== null && tick >= state.flowsHeldFrom
  const held = (layer: FlowLayer): boolean =>
    committed && tickHeld && listHoldsTick(state.logs[LAYER_LIST[layer]], state.lineCap, tick)
  const notHeld = committed ? FLOW_LAYERS.filter((layer) => layers[layer.id] && !held(layer.id)) : []

  const label = (key: string): string => {
    const node = graph.nodes.get(key)
    return node ? `${node.label} (${node.id})` : key
  }
  const boxes = layout.boxes
  const before = (x: string, y: string): boolean => {
    const bx = boxes.get(x) as Box
    const by = boxes.get(y) as Box
    return bx.x < by.x || (bx.x === by.x && bx.y <= by.y)
  }

  // One line per joined pair of nodes: its structural edge, and the flows of
  // the tick between the two.
  const pairs = new Map<string, Pair>()
  const pairOf = (x: string, y: string, structural: boolean): Pair => {
    const id = pairId(x, y)
    let pair = pairs.get(id)
    if (!pair) {
      pair = before(x, y) ? { a: x, b: y, structural, items: [] } : { a: y, b: x, structural, items: [] }
      pairs.set(id, pair)
    }
    if (structural) pair.structural = true
    return pair
  }
  for (const edge of hood.edges) pairOf(edge.a, edge.b, true)

  const arrow = (pair: Pair, from: string): string => {
    const sameColumn = (boxes.get(pair.a) as Box).x === (boxes.get(pair.b) as Box).x
    if (from === pair.a) return sameColumn ? '↓' : '→'
    return sameColumn ? '↑' : '←'
  }
  const focus = hood.focus
  const addFlows = (layer: 'money' | 'settlement' | 'messages', edges: FlowEdge[], word: string) => {
    if (!layers[layer] || !held(layer)) return
    for (const edge of edges) {
      const pair = pairOf(edge.from, edge.to, false)
      const amount = fmtAmount(edge.amount, dp, edge.currency)
      const what = edge.intentId ? `${edge.intentId} ${amount}` : amount
      const times = edge.count > 1 && layer === 'messages' ? ` ×${fmtCount(edge.count)}` : ''
      // A money edge keeps the product filter when the focus is a product end of it.
      const product = layer === 'money' && focus.kind === 'product' && (edge.from === focus.key || edge.to === focus.key) ? focus.id : undefined
      pair.items.push({
        key: `${layer}:${edge.from}:${edge.to}:${edge.currency ?? ''}:${edge.intentId ?? ''}`,
        layer,
        text: `${arrow(pair, edge.from)} ${word} ${what}${times}`,
        name: `${word} flow of tick ${tick} from ${label(edge.from)} to ${label(edge.to)}: ${what}${times}`,
        onOpen: () => session.openFlow(layer, tick, { product, intentId: edge.intentId }),
      })
    }
  }
  if (layers.population) {
    for (const pair of pairs.values()) {
      const a = graph.nodes.get(pair.a) as FlowNode
      const b = graph.nodes.get(pair.b) as FlowNode
      const pop = a.kind === 'pop' ? a : b.kind === 'pop' ? b : null
      const other = pop === a ? b : a
      if (!pop) continue
      if (other.kind === 'product') {
        // The link of that Pop to that instrument: its counts, when carried.
        const link = popLink(snapshot, pop.id, other.id)
        const parts: string[] = []
        if (typeof link?.onboarded_count === 'number') parts.push(`onboarded ${fmtCount(link.onboarded_count)}`)
        if (typeof link?.active_count === 'number') parts.push(`active ${fmtCount(link.active_count)}`)
        if (parts.length) pair.items.push({ key: 'population', layer: 'population', text: parts.join(' · ') })
      } else if (other.kind === 'mal' && held('population')) {
        const absorbed = flows.absorbed.get(pop.key)
        if (absorbed) {
          pair.items.push({ key: 'absorbed', layer: 'population', text: `absorbed ${fmtAmount(absorbed.amount, dp, absorbed.currency)}` })
        }
      }
    }
  }
  addFlows('money', flows.money, 'money')
  addFlows('settlement', flows.settlement, 'settled')
  addFlows('messages', flows.messages, 'message')

  // Curves and label positions. A label that would cover an earlier one moves down.
  const placed: Box[] = []
  const drawn = [...pairs.values()].map((pair) => {
    const a = boxes.get(pair.a) as Box
    const b = boxes.get(pair.b) as Box
    const ay = a.y + a.height / 2
    const by = b.y + b.height / 2
    const sameColumn = a.x === b.x
    const ax = a.x + a.width
    const bx = sameColumn ? b.x + b.width : b.x
    const bend = sameColumn ? COLUMN_GAP * 0.5 : (bx - ax) / 2
    const path = sameColumn
      ? `M ${ax} ${ay} C ${ax + bend} ${ay}, ${bx + bend} ${by}, ${bx} ${by}`
      : `M ${ax} ${ay} C ${ax + bend} ${ay}, ${bx - bend} ${by}, ${bx} ${by}`
    const rank = pair.items.some((i) => i.layer === 'money')
      ? 'money'
      : pair.items.some((i) => i.layer === 'settlement')
        ? 'settlement'
        : pair.items.some((i) => i.layer === 'messages')
          ? 'messages'
          : 'structure'
    let labelBox: Box | null = null
    if (pair.items.length) {
      const height = pair.items.length * LABEL_ROW + 4
      // Between two columns the label sits mid-gap; for two nodes of one
      // column it sits in the gap to their right, clear of the node boxes.
      const x = sameColumn ? ax + (COLUMN_GAP - LABEL_WIDTH) / 2 : (ax + bx) / 2 - LABEL_WIDTH / 2
      let y = (ay + by) / 2 - height / 2
      while (placed.some((p) => x < p.x + p.width && p.x < x + LABEL_WIDTH && y < p.y + p.height + 2 && p.y < y + height + 2)) {
        y += LABEL_ROW
      }
      labelBox = { x, y, width: LABEL_WIDTH, height }
      placed.push(labelBox)
    }
    return { pair, path, rank, labelBox }
  })
  const height = Math.max(layout.height, ...placed.map((p) => p.y + p.height)) + PAD * 2
  const width = layout.width + PAD * 2

  const openStock = (stock: Stock) => {
    if (stock.target.kind === 'product') session.openAccountsBalances(stock.target.productId)
    else if (stock.target.kind === 'pop') session.openParty(stock.target.popId)
    else session.openParty(stock.target.malId)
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
          {KIND_LABEL[focus.kind]} · {focus.label} ({focus.id})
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
        </p>
      )}
      <section role="region" aria-label="Neighborhood diagram" tabIndex={0} className="panel min-h-32 flex-1 overflow-auto text-xs">
        <div className="relative" style={{ width, height }}>
          <svg className="absolute left-0 top-0" width={width} height={height} aria-hidden="true">
            <g transform={`translate(${PAD} ${PAD})`}>
              {drawn.map(({ pair, path, rank }) => (
                <path key={pairId(pair.a, pair.b)} d={path} className={`flow-edge flow-edge-${rank}`} data-edge={rank} />
              ))}
            </g>
          </svg>
          {hood.nodes.map((node: ShownNode) => {
            const box = boxes.get(node.key) as Box
            const isFocus = node.key === focus.key
            return (
              <div
                key={node.key}
                role="group"
                aria-label={`${KIND_LABEL[node.kind]} ${node.label}`}
                className="flow-node"
                data-node={node.key}
                data-kind={node.kind}
                data-distance={node.distance}
                data-focus={isFocus || undefined}
                style={{ left: box.x + PAD, top: box.y + PAD, width: box.width, height: box.height }}
              >
                <button
                  type="button"
                  className="flow-node-head"
                  aria-pressed={isFocus}
                  title={`${node.label} (${node.id})`}
                  onClick={() => session.setFlowFocus({ kind: node.kind, id: node.id })}
                >
                  <span className="tone-muted">{KIND_LABEL[node.kind]}</span> <span className="font-bold">{node.label}</span>
                  <br />
                  <span className="tone-muted">{node.id}</span>
                </button>
                {(stocks.get(node.key) ?? []).map((stock) => (
                  <button
                    key={stock.key}
                    type="button"
                    className="flow-stock link"
                    data-stock={stock.key}
                    title={stock.label}
                    onClick={() => openStock(stock)}
                  >
                    <span className="flow-stock-label">{stock.label}</span>
                    <span>{fmtAmount(stock.value, dp, stock.currency)}</span>
                  </button>
                ))}
              </div>
            )
          })}
          {drawn.map(({ pair, labelBox }) =>
            labelBox ? (
              <div
                key={pairId(pair.a, pair.b)}
                className="flow-label"
                data-edge-label={`${pair.a}|${pair.b}`}
                style={{ left: labelBox.x + PAD, top: labelBox.y + PAD, width: labelBox.width }}
              >
                {pair.items.map((item) =>
                  item.onOpen ? (
                    <button
                      key={item.key}
                      type="button"
                      className={`flow-item link flow-item-${item.layer}`}
                      data-flow={item.layer}
                      aria-label={item.name}
                      title={item.name}
                      onClick={item.onOpen}
                    >
                      {item.text}
                    </button>
                  ) : (
                    <span key={item.key} className="flow-item tone-muted" data-flow={item.layer}>
                      {item.text}
                    </span>
                  ),
                )}
              </div>
            ) : null,
          )}
        </div>
      </section>
    </div>
  )
}
