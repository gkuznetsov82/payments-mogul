import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { CSSProperties, FocusEvent, KeyboardEvent, MouseEvent, PointerEvent as ReactPointerEvent, UIEvent } from 'react'
import { FIT_FALLBACK, MOTION_MS, NODE_HEADER, STOCK_ROW, ZOOM_MAX, ZOOM_MIN, ZOOM_STEP, zoomAt } from '../../flows'
import type { Box, FlowGraph, Neighborhood, Stock } from '../../flows'
import { MINIMAP, fitClear, panIntoView, sizeOr, wheelZoom } from '../../flowsCanvas'
import type { Size } from '../../flowsCanvas'
import { useSession, useSessionState } from '../../session/context'
import type { FlowView } from '../../types'
import { Diagram, Marks } from './Diagram'
import { Minimap } from './Minimap'
import { LABEL_FRAME, LABEL_ROW } from './scene'
import type { Scene } from './scene'

/** The corner of the viewport the canvas controls and the minimap lie in,
 *  with its margin: `Fit` keeps the diagram clear of it. */
const CORNER: Size = { width: MINIMAP.width + 20, height: MINIMAP.height + 52 }
/** One press of an arrow key pans this many screen pixels. */
const PAN_STEP = 48
/** A press on a node becomes a drag once the pointer has moved farther than
 *  this many screen pixels; up to there it is a click. */
const DRAG_START = 4
/** Screen pixels kept around a control the keyboard reached. */
const FOCUS_MARGIN = 12

interface CanvasProps {
  graph: FlowGraph
  hood: Neighborhood
  boxes: Map<string, Box>
  scene: Scene
  stocks: Map<string, Stock[]>
  dp: number
  tick: number
  /** A tick has just committed and Motion is on: its marks travel. */
  travelling: boolean
}

function px(value: string): number {
  const parsed = Number.parseFloat(value)
  return Number.isFinite(parsed) ? parsed : 0
}

/**
 * Where a control of the diagram lies, in diagram units: the head or one
 * stock row of a node box, or one entry of a label box. Read from the box the
 * layout gave its container and the fixed row heights, not measured: the
 * answer is the same at every zoom.
 */
function controlBox(control: Element): Box | null {
  const node = control.closest<HTMLElement>('[data-node]')
  if (node) {
    const x = px(node.style.left)
    const y = px(node.style.top)
    const width = px(node.style.width)
    if (!control.hasAttribute('data-stock')) return { x, y, width, height: Math.min(px(node.style.height), NODE_HEADER) }
    const row = [...node.querySelectorAll('[data-stock]')].indexOf(control)
    return { x, y: y + NODE_HEADER + row * STOCK_ROW, width, height: STOCK_ROW }
  }
  const label = control.closest<HTMLElement>('[data-edge-label]')
  if (label) {
    let rowsBefore = 0
    for (const item of label.children) {
      if (item === control) break
      rowsBefore += item.querySelectorAll('.flow-line').length
    }
    const rows = Math.max(1, control.querySelectorAll('.flow-line').length)
    return { x: px(label.style.left), y: px(label.style.top) + LABEL_FRAME / 2 + rowsBefore * LABEL_ROW, width: px(label.style.width), height: rows * LABEL_ROW }
  }
  return null
}

function isTextEntry(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable)
}

/**
 * The canvas of Flows (spec 60 §Canvas): a viewport, and in it one layer
 * drawn at the pan and the zoom of the session. Dragging the background
 * pans, the wheel zooms about the pointer, dragging a node moves that node,
 * and `Zoom in`, `Zoom out`, `Fit` and the minimap lie in its corner. Pan,
 * zoom and dropped positions are session state, so leaving Flows and
 * returning keeps them. Nothing here is a command.
 */
export function Canvas({ graph, hood, boxes, scene, stocks, dp, tick, travelling }: CanvasProps) {
  const session = useSession()
  const { view, fitPending } = useSessionState().flows
  const [viewport, setViewport] = useState<HTMLElement | null>(null)
  const layer = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState<Size>(FIT_FALLBACK)
  const boxesNow = useRef(boxes)
  boxesNow.current = boxes

  const measure = useCallback(
    (): Size => sizeOr({ width: viewport?.clientWidth ?? 0, height: viewport?.clientHeight ?? 0 }),
    [viewport],
  )

  // The size of the viewport, for the minimap and the zoom buttons.
  useLayoutEffect(() => {
    if (!viewport) return
    const read = () => {
      const next = sizeOr({ width: viewport.clientWidth, height: viewport.clientHeight })
      setSize((held) => (held.width === next.width && held.height === next.height ? held : next))
    }
    read()
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', read)
      return () => window.removeEventListener('resize', read)
    }
    const observer = new ResizeObserver(read)
    observer.observe(viewport)
    return () => observer.disconnect()
  }, [viewport])

  // `Fit` (spec 60 §Canvas): the session says when (a focus change, Open in
  // Flows, a hop change that added a node, a world reload, the Fit button);
  // the canvas answers once it can measure itself. A new tick, a layer toggle
  // and a gap change ask for nothing, so they keep the pan and the zoom.
  useLayoutEffect(() => {
    if (!fitPending || !viewport) return
    session.setFlowView(fitClear(scene.bounds, { width: viewport.clientWidth, height: viewport.clientHeight }, CORNER))
  }, [fitPending, viewport, scene, session])

  // The wheel zooms about the pointer. Attached by hand: the page must not
  // scroll under the canvas, and a listener React attaches cannot say so.
  useEffect(() => {
    if (!viewport) return
    const onWheel = (event: WheelEvent) => {
      event.preventDefault()
      const edge = viewport.getBoundingClientRect()
      const at = { x: event.clientX - edge.left - viewport.clientLeft, y: event.clientY - edge.top - viewport.clientTop }
      const now = session.getState().flows.view
      session.setFlowView(zoomAt(now, wheelZoom(now.zoom, event.deltaY, event.deltaMode, event.ctrlKey), at))
    }
    viewport.addEventListener('wheel', onWheel, { passive: false })
    return () => viewport.removeEventListener('wheel', onWheel)
  }, [viewport, session])

  // `Open in Flows` asks for keyboard focus on the node it opened: the head
  // of the focus node. No dependency list: the request is taken once.
  useEffect(() => {
    if (!session.consumeFocus('flows')) return
    layer.current?.querySelector<HTMLElement>('[data-focus] button.flow-node-head')?.focus({ preventScroll: true })
  })

  // ---- pointer: pan the background, drag a node

  /** Ends the gesture in progress: its listeners go, whatever ended it. */
  const stop = useRef<(() => void) | null>(null)
  useEffect(() => () => stop.current?.(), [])
  /** The click that follows a drop is not a click on the node. */
  const swallow = useRef(false)
  // Whether the last press in the diagram was a pointer's, not a key's. A
  // control the keyboard reaches is brought into view; a click never shifts
  // the diagram.
  const pointerPress = useRef(false)

  const press = (event: ReactPointerEvent<HTMLElement>) => {
    swallow.current = false
    if (event.button !== 0) return
    const target = event.target as Element
    // The canvas controls and the minimap take their own presses.
    if (target.closest('[data-canvas-overlay]')) return
    stop.current?.()
    const el = event.currentTarget
    const pointer = event.pointerId
    const last = { x: event.clientX, y: event.clientY }
    const capture = () => {
      try {
        el.setPointerCapture?.(pointer)
      } catch {
        // No capture where the pointer is not active: the window listeners do.
      }
    }

    let move: (dx: number, dy: number) => void
    let dropped = () => false
    const node = target.closest<HTMLElement>('[data-node]')
    if (node) {
      const key = node.dataset.node ?? ''
      const box = boxesNow.current.get(key)
      if (!box) return
      // The node's corner, in diagram units, unrounded while it moves.
      const at = { x: box.x, y: box.y }
      const travelled = { x: 0, y: 0 }
      let dragging = false
      dropped = () => dragging
      // No text of the node is selected by a press that may become a drag.
      el.dataset.gesture = 'press'
      move = (dx, dy) => {
        travelled.x += dx
        travelled.y += dy
        const zoom = session.getState().flows.view.zoom
        at.x += dx / zoom
        at.y += dy / zoom
        if (!dragging) {
          // Up to here the press is a click: on the head it sets the focus,
          // on a stock it opens its list.
          if (Math.hypot(travelled.x, travelled.y) <= DRAG_START) return
          dragging = true
          el.dataset.gesture = 'node'
          capture()
        }
        session.setFlowNodePosition(key, { x: Math.round(at.x), y: Math.round(at.y) })
      }
    } else if (target.closest('[data-edge-label]')) {
      // A label is not the background: its flows are buttons.
      return
    } else {
      el.dataset.gesture = 'pan'
      capture()
      move = (dx, dy) => {
        if (dx === 0 && dy === 0) return
        const now = session.getState().flows.view
        session.setFlowView({ zoom: now.zoom, x: now.x + dx, y: now.y + dy })
      }
    }

    const onMove = (ev: PointerEvent) => {
      if (ev.pointerId !== pointer) return
      const dx = ev.clientX - last.x
      const dy = ev.clientY - last.y
      last.x = ev.clientX
      last.y = ev.clientY
      move(dx, dy)
    }
    const onEnd = (ev: PointerEvent) => {
      if (ev.pointerId !== pointer) return
      if (dropped()) {
        swallow.current = true
        // The click of this release comes in the same turn; a later click
        // that no press of a pointer made (a key, a reader) is its own.
        window.setTimeout(() => {
          swallow.current = false
        }, 0)
      }
      stop.current?.()
    }
    stop.current = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onEnd)
      window.removeEventListener('pointercancel', onEnd)
      delete el.dataset.gesture
      try {
        el.releasePointerCapture?.(pointer)
      } catch {
        // Nothing was captured.
      }
      stop.current = null
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onEnd)
    window.addEventListener('pointercancel', onEnd)
  }

  const clickCapture = (event: MouseEvent) => {
    if (!swallow.current) return
    swallow.current = false
    event.preventDefault()
    event.stopPropagation()
  }

  // ---- zoom buttons and keys

  const zoomBy = (factor: number) => {
    const now = session.getState().flows.view
    const room = measure()
    session.setFlowView(zoomAt(now, now.zoom * factor, { x: room.width / 2, y: room.height / 2 }))
  }
  const panBy = (dx: number, dy: number) => {
    const now = session.getState().flows.view
    session.setFlowView({ zoom: now.zoom, x: now.x + dx, y: now.y + dy })
  }

  const keyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.ctrlKey || event.metaKey || event.altKey || isTextEntry(event.target)) return
    // An arrow shows what lies that way. Digits are not taken: `1`–`8`
    // switch sections.
    if (event.key === 'ArrowLeft' && !event.shiftKey) panBy(PAN_STEP, 0)
    else if (event.key === 'ArrowRight' && !event.shiftKey) panBy(-PAN_STEP, 0)
    else if (event.key === 'ArrowUp' && !event.shiftKey) panBy(0, PAN_STEP)
    else if (event.key === 'ArrowDown' && !event.shiftKey) panBy(0, -PAN_STEP)
    else if (event.key === '+' || event.key === '=') zoomBy(ZOOM_STEP)
    else if (event.key === '-' || event.key === '_') zoomBy(1 / ZOOM_STEP)
    else return
    event.preventDefault()
  }

  // ---- keyboard focus is brought into view by panning

  const focusIn = (event: FocusEvent<HTMLDivElement>) => {
    // `:focus-visible` is the browser's own word on keyboard focus; the
    // press flag covers an environment that matches it on every focus.
    const control: Element = event.target
    if (pointerPress.current || !control.matches(':focus-visible')) return
    // A browser scrolls a clipped box to the control it focuses. The canvas
    // does not scroll: the scroll is undone and the view pans instead.
    if (viewport) {
      viewport.scrollLeft = 0
      viewport.scrollTop = 0
    }
    const at = controlBox(control)
    const { view: now, fitPending: fitting } = session.getState().flows
    // A view that is about to be fitted shows every node: nothing to pan to,
    // and a pan now would be taken for the answer to that fit.
    if (!at || fitting) return
    // Into the viewport, and out from under the canvas controls and the
    // minimap: a control the keyboard holds is not hidden by them.
    const next = panIntoView(now, at, measure(), FOCUS_MARGIN, CORNER)
    if (next !== now) session.setFlowView(next)
  }

  /** Any other scroll of the clipped box (a find in the page, a selection
   *  dragged past its edge) is folded into the view, so nothing jumps and
   *  the box stays unscrolled. */
  const scrolled = (event: UIEvent<HTMLElement>) => {
    const el = event.currentTarget
    const dx = el.scrollLeft
    const dy = el.scrollTop
    if (dx === 0 && dy === 0) return
    el.scrollLeft = 0
    el.scrollTop = 0
    panBy(-dx, -dy)
  }

  const atMax = view.zoom >= ZOOM_MAX
  const atMin = view.zoom <= ZOOM_MIN
  const onPan = useCallback((next: FlowView) => session.setFlowView(next), [session])
  const layerStyle = {
    transform: `translate(${view.x}px, ${view.y}px) scale(${view.zoom})`,
    // A mark stays large enough to follow when the diagram is zoomed far out.
    '--flow-mark-scale': String(Math.round(Math.max(1, 0.75 / view.zoom) * 100) / 100),
  } as CSSProperties

  return (
    <section
      ref={setViewport}
      role="region"
      aria-label="Neighborhood diagram"
      tabIndex={0}
      className="panel flow-viewport min-h-80 flex-1 text-xs"
      onPointerDownCapture={() => {
        pointerPress.current = true
      }}
      onMouseDownCapture={() => {
        pointerPress.current = true
      }}
      onKeyDownCapture={() => {
        pointerPress.current = false
        swallow.current = false
      }}
      onBlur={(event) => {
        // Focus left the diagram: the next focus in it is not this press's.
        if (!event.currentTarget.contains(event.relatedTarget)) pointerPress.current = false
      }}
      onPointerDown={press}
      onClickCapture={clickCapture}
      onKeyDown={keyDown}
      onScroll={scrolled}
    >
      <div className="flow-overlay" data-canvas-overlay="">
        <div role="group" aria-label="Canvas" className="flow-tools">
          <output className="flow-zoom" aria-label="Zoom" data-testid="flows-zoom">
            {Math.round(view.zoom * 100)}%
          </output>
          {/* aria-disabled, not disabled: at the bound the button keeps the
              keyboard focus it was pressed with. */}
          <button type="button" className="btn flow-tool" aria-disabled={atMin} onClick={() => !atMin && zoomBy(1 / ZOOM_STEP)}>
            Zoom out
          </button>
          <button type="button" className="btn flow-tool" aria-disabled={atMax} onClick={() => !atMax && zoomBy(ZOOM_STEP)}>
            Zoom in
          </button>
          <button type="button" className="btn flow-tool" title="Show every drawn node." onClick={() => session.requestFlowFit()}>
            Fit
          </button>
        </div>
        <Minimap boxes={boxes} focusKey={hood.focus.key} view={view} size={size} onPan={onPan} />
      </div>
      <div ref={layer} className="flow-layer" style={layerStyle} data-testid="flows-canvas" onFocus={focusIn}>
        <Diagram graph={graph} hood={hood} boxes={boxes} scene={scene} stocks={stocks} dp={dp} tick={tick} />
        {travelling && <Marks marks={scene.marks} tick={tick} duration={MOTION_MS} />}
      </div>
    </section>
  )
}
