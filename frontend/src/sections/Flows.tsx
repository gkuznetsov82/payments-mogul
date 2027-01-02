import { useEffect, useMemo, useRef, useState } from 'react'
import { FLOW_LAYERS, MOTION_MS, buildGraph, layoutLayered, listHoldsTick, neighborhood, nodeKey, resolveFocus, stocksOf, tickFlows } from '../flows'
import type { Stock } from '../flows'
import { fmtCount } from '../format'
import { useSessionState } from '../session/context'
import { commandsEnabled } from '../session/session'
import type { FlowLayer, LogEntry, LogId } from '../types'
import { Canvas } from './flows/Canvas'
import { FlowControls } from './flows/Controls'
import { buildScene } from './flows/scene'

/** Which held list carries the events of each layer (spec 52 §Neighborhood flows). */
const LAYER_LIST: Record<FlowLayer, LogId> = { money: 'accounts', settlement: 'books', messages: 'pipeline', population: 'logs' }

/** A layer that is off, or whose tick is not held, reads no line. */
const NO_LINES: readonly LogEntry[] = []

/**
 * Flows (spec 60 §Neighborhood flows and §Flows navigation, layout and layer
 * names; ADR-0011). The operator focuses one node and sees the neighborhood
 * within the hop count on a canvas that pans, zooms and lets a node be
 * dragged: structure and stocks from the latest snapshot, flows from the held
 * events of that snapshot's tick. Nothing is interpolated between ticks, and
 * nothing here is a command: focus, hop count, layers, gaps, pan, zoom,
 * dropped positions and Motion are client state.
 */
export function Flows() {
  const state = useSessionState()
  const snapshot = state.snapshot
  const dp = state.amountScaleDp
  const { hops, layers, gaps, dragged, motion } = state.flows

  const graph = useMemo(() => buildGraph(snapshot), [snapshot])
  const focusRef = resolveFocus(snapshot, state.flows.focus)
  const focusKey = focusRef ? nodeKey(focusRef.kind, focusRef.id) : null
  const hood = useMemo(() => {
    const focus = focusKey === null ? undefined : graph.nodes.get(focusKey)
    return focus ? neighborhood(graph, focus, hops) : null
  }, [graph, focusKey, hops])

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

  // The layered layout (spec 60 §Spacing and layout): from the structure, the
  // row counts, the gaps and the dropped positions. The flows of a tick do not
  // enter it, so a new tick moves no node.
  const layout = useMemo(
    () =>
      hood
        ? layoutLayered({ nodes: hood.nodes, edges: hood.edges, rows: (node) => stocks.get(node.key)?.length ?? 0, gaps, dragged })
        : null,
    [hood, stocks, gaps, dragged],
  )

  const population = layers.population
  const layerGap = gaps.layer
  const scene = useMemo(
    () => (snapshot && hood && flows && layout ? buildScene({ graph, hood, flows, boxes: layout.boxes, snapshot, population, tick, dp, layerGap }) : null),
    [graph, hood, flows, layout, snapshot, population, tick, dp, layerGap],
  )

  // Motion (spec 60 §Motion): when a tick commits while the section is open,
  // its Transfers and Payments edges each show a mark for `MOTION_MS`, or
  // until the next tick commits. The first frame drawn, a refill of the same
  // tick and another world start no mark: only a tick above the one last
  // drawn in the same world does. The mark is drawing only: the stocks and
  // the amounts are the new snapshot's and the new tick's at once.
  const world = `${state.resetCount}:${state.worldGeneration ?? ''}`
  const loaded = snapshot !== null
  const drawnLast = useRef<{ world: string; tick: number } | null>(null)
  const motionNow = useRef(motion)
  motionNow.current = motion
  const [moving, setMoving] = useState<{ world: string; tick: number } | null>(null)
  useEffect(() => {
    if (!loaded) return
    const was = drawnLast.current
    drawnLast.current = { world, tick }
    if (was && was.world === world && tick > was.tick && motionNow.current) setMoving({ world, tick })
  }, [loaded, world, tick])
  useEffect(() => {
    if (!moving) return
    const timer = window.setTimeout(() => setMoving((current) => (current === moving ? null : current)), MOTION_MS)
    return () => window.clearTimeout(timer)
  }, [moving])
  // Turning Motion off removes the marks at once; turning it on again starts
  // none until the next tick commits.
  useEffect(() => {
    if (!motion) setMoving(null)
  }, [motion])
  const travelling = motion && moving !== null && moving.world === world && moving.tick === tick

  if (!snapshot) {
    return (
      <div className="flex flex-col gap-2">
        <FlowControls frame="" />
        <p className="tone-muted m-0" data-testid="flows-empty">
          No world is loaded: no snapshot has been received.
        </p>
      </div>
    )
  }
  const frame = committed
    ? `Stocks: latest snapshot. Flows: tick ${fmtCount(tick)}.`
    : 'Stocks: latest snapshot. No tick has committed yet, so there are no flows.'
  if (!hood || !layout || !scene) {
    return (
      <div className="flex flex-col gap-2">
        <FlowControls frame={frame} />
        <p className="tone-muted m-0" data-testid="flows-empty">
          The snapshot carries no vendor, so there is no node to focus.
        </p>
      </div>
    )
  }

  const notHeld = committed ? FLOW_LAYERS.filter((layer) => layers[layer.id] && !held(layer.id)) : []

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <FlowControls frame={frame} />
      <p className="tone-muted m-0 text-xs" data-testid="flows-shown">
        {fmtCount(hood.nodes.length)} of {fmtCount(graph.nodes.size)} nodes within {fmtCount(hops)} {hops === 1 ? 'hop' : 'hops'}.{' '}
        {hood.complete && (
          <span data-testid="flows-complete">
            The neighborhood is complete: the focus reaches no node beyond {fmtCount(hood.reach)}{' '}
            {hood.reach === 1 ? 'hop' : 'hops'}, so a higher count adds nothing.
          </span>
        )}{' '}
        Click a node to focus it; a stock or a flow opens its list. Drag the background to pan and a node to move it; the wheel zooms. On
        the focused diagram the arrow keys pan and + and − zoom.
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
      <Canvas graph={graph} hood={hood} boxes={layout.boxes} scene={scene} stocks={stocks} dp={dp} tick={tick} travelling={travelling} />
    </div>
  )
}
