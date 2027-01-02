import { useEffect, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import { boundsOf } from '../../flows'
import type { Box } from '../../flows'
import { MINIMAP, centreView, minimapBox, minimapFrame, minimapPoint, visibleBox } from '../../flowsCanvas'
import type { MinimapFrame, Size } from '../../flowsCanvas'
import type { FlowView } from '../../types'

interface MinimapProps {
  /** The drawn node boxes, by node key, in diagram units. */
  boxes: Map<string, Box>
  focusKey: string
  view: FlowView
  /** The size of the canvas viewport, in screen pixels. */
  size: Size
  onPan: (view: FlowView) => void
}

/**
 * The minimap (spec 60 §Canvas): every drawn node box and the rectangle of
 * the diagram now visible. Pressing or dragging on it pans the canvas so that
 * the visible rectangle follows the pointer. Pointer only: the arrow keys on
 * the diagram are the keyboard way to pan.
 */
export function Minimap({ boxes, focusKey, view, size, onPan }: MinimapProps) {
  const visible = visibleBox(view, size)
  const live = minimapFrame(boundsOf([...boxes.values(), visible]))
  // While the pointer drags, the drawing keeps the frame it had at the press:
  // a frame that followed the pan would slide under the pointer.
  const [held, setHeld] = useState<MinimapFrame | null>(null)
  const frame = held ?? live
  const latest = useRef({ view, size, onPan })
  latest.current = { view, size, onPan }
  const stop = useRef<(() => void) | null>(null)
  useEffect(() => () => stop.current?.(), [])

  const press = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (event.button !== 0) return
    stop.current?.()
    const svg = event.currentTarget
    const origin = svg.getBoundingClientRect()
    const pointer = event.pointerId
    const grabbed = live
    const follow = (clientX: number, clientY: number) => {
      const at = minimapPoint(grabbed, { x: clientX - origin.left, y: clientY - origin.top })
      const now = latest.current
      now.onPan(centreView(now.view, at, now.size))
    }
    const move = (ev: PointerEvent) => {
      if (ev.pointerId === pointer) follow(ev.clientX, ev.clientY)
    }
    const end = (ev: PointerEvent) => {
      if (ev.pointerId === pointer) stop.current?.()
    }
    stop.current = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', end)
      window.removeEventListener('pointercancel', end)
      stop.current = null
      setHeld(null)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', end)
    window.addEventListener('pointercancel', end)
    setHeld(grabbed)
    // The press is not a press on the canvas under the minimap, and a drag
    // that leaves the minimap selects no text on the page.
    event.stopPropagation()
    event.preventDefault()
    follow(event.clientX, event.clientY)
  }

  const shown = minimapBox(frame, visible)
  return (
    <svg
      className="flow-minimap"
      role="img"
      aria-label="Minimap"
      data-testid="flows-minimap"
      width={MINIMAP.width}
      height={MINIMAP.height}
      viewBox={`0 0 ${MINIMAP.width} ${MINIMAP.height}`}
      onPointerDown={press}
      onMouseDown={(event) => event.preventDefault()}
    >
      {[...boxes].map(([key, box]) => {
        const at = minimapBox(frame, box)
        return (
          <rect
            key={key}
            className="flow-minimap-node"
            data-minimap-node={key}
            // Not `data-focus`: that marks the focus node of the diagram itself.
            data-minimap-focus={key === focusKey || undefined}
            x={at.x}
            y={at.y}
            // A node stays visible however far the diagram is zoomed out.
            width={Math.max(2, at.width)}
            height={Math.max(2, at.height)}
          />
        )
      })}
      <rect className="flow-minimap-view" data-minimap-view="" x={shown.x} y={shown.y} width={shown.width} height={shown.height} />
    </svg>
  )
}
