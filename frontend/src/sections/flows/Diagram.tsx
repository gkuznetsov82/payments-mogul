import { memo, useState } from 'react'
import type { Box, FlowGraph, FlowNode, Neighborhood, ShownNode, Stock } from '../../flows'
import { fmtAmount } from '../../format'
import { useSession } from '../../session/context'
import { KIND_LABEL, nodeName } from './scene'
import type { MarkSpec, Scene } from './scene'

interface DiagramProps {
  graph: FlowGraph
  hood: Neighborhood
  /** Where each shown node lies, in diagram units. */
  boxes: Map<string, Box>
  scene: Scene
  /** The stocks each node lists; none with the Transfers layer off. */
  stocks: Map<string, Stock[]>
  dp: number
  tick: number
}

/**
 * The drawing of the Flows canvas, in diagram units: the lines, the node
 * boxes and the label boxes. It is drawn again only when the neighborhood,
 * the layout or the figures change: a pan or a zoom moves the layer it lies
 * in and leaves it as it is.
 */
export const Diagram = memo(function Diagram({ graph, hood, boxes, scene, stocks, dp, tick }: DiagramProps) {
  const session = useSession()
  // The label box under the pointer or holding keyboard focus: its line and
  // its two nodes are marked, so a label that had to move away from its line
  // still reads as that line's. Not session state: it is where the pointer is.
  const [marked, setMarked] = useState<string | null>(null)
  const focus = hood.focus
  const { drawn } = scene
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
    <>
      {/* Lines are drawn wherever their boxes are: the drawing is not cut at
          the edge of the element. */}
      <svg className="flow-edges" width={1} height={1} aria-hidden="true">
        {drawn.map(({ id, pair, path, rank }) => (
          <path
            key={id}
            d={path}
            className={`flow-edge flow-edge-${rank}`}
            data-edge={rank}
            data-pair={`${pair.a}|${pair.b}`}
            data-marked={id === marked || undefined}
          />
        ))}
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
            style={{ left: box.x, top: box.y, width: box.width, height: box.height }}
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
            style={{ left: labelBox.x, top: labelBox.y, width: labelBox.width, height: labelBox.height }}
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
                <span key={item.key} role="img" className="flow-item tone-muted" data-flow={item.layer} aria-label={item.figure} title={item.figure}>
                  {lines}
                </span>
              )
            })}
          </div>
        ) : null,
      )}
    </>
  )
})

interface MarksProps {
  /** The marks of the tick that has just committed. */
  marks: readonly MarkSpec[]
  /** That tick: a mark of the next tick is another element, so it starts again. */
  tick: number
  /** How long a mark travels, in ms. */
  duration: number
}

/**
 * The traveling marks (spec 60 §Motion): one per Transfers edge and per
 * Payments edge of the tick that has just committed, each moving once along
 * the line of its pair from the sending node to the receiving node. Drawing
 * only: a mark carries no figure and changes none.
 */
export const Marks = memo(function Marks({ marks, tick, duration }: MarksProps) {
  return (
    <>
      {marks.map((mark) => (
        <span
          key={`${tick}:${mark.key}`}
          className={`flow-mark flow-mark-${mark.layer}`}
          data-mark={mark.layer}
          data-from={mark.from}
          data-to={mark.to}
          aria-hidden="true"
          // The path is a custom property: the stylesheet moves the mark along it.
          style={{ '--flow-mark-path': `path('${mark.path}')`, animationDuration: `${duration}ms` } as React.CSSProperties}
        />
      ))}
    </>
  )
})
