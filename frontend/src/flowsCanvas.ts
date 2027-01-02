// The Flows canvas (spec 60 §Flows navigation, layout and layer names;
// handoff 103): where a line runs between two node boxes, where its label
// sits, how the view pans and zooms, and what the minimap shows. Pure
// functions over boxes and points in diagram units: no world id, no DOM.

import { FIT_FALLBACK, FIT_PAD, boundsOf, clampZoom, fitView } from './flows'
import type { Box } from './flows'
import type { FlowPoint, FlowView } from './types'

export interface Size {
  width: number
  height: number
}

// ---------------------------------------------------------------- lines

/** One cubic curve: the line of a joined pair. */
export interface Curve {
  from: FlowPoint
  c1: FlowPoint
  c2: FlowPoint
  to: FlowPoint
}

/** Whether two boxes stand in one column: their horizontal extents overlap. */
export function sameColumn(a: Box, b: Box): boolean {
  return a.x < b.x + b.width && b.x < a.x + a.width
}

/** Whether `a` is the first end of the pair: the left box, or the upper one
 *  of a column. */
export function comesFirst(a: Box, b: Box): boolean {
  if (sameColumn(a, b)) return a.y < b.y || (a.y === b.y && a.x <= b.x)
  return a.x < b.x
}

/** The least a line between two columns bends, so that it leaves and enters
 *  its boxes level even when they stand close. */
const MIN_BEND = 24

/**
 * The line from `a` to `b`, computed from the boxes wherever they are (a
 * dropped node can be anywhere). `a` is the first end (`comesFirst`). Between
 * two columns the line leaves the right side of `a` and enters the left side
 * of `b`: the facing sides. Within one column it leaves and enters on the
 * right and bulges `bulge` to the right, so it crosses neither box.
 */
export function edgeCurve(a: Box, b: Box, bulge: number): Curve {
  const ay = a.y + a.height / 2
  const by = b.y + b.height / 2
  if (sameColumn(a, b)) {
    const from = { x: a.x + a.width, y: ay }
    const to = { x: b.x + b.width, y: by }
    // Both control points at one x: the line is widest at its middle.
    const reach = Math.max(from.x, to.x) + bulge
    return { from, c1: { x: reach, y: ay }, c2: { x: reach, y: by }, to }
  }
  const from = { x: a.x + a.width, y: ay }
  const to = { x: b.x, y: by }
  const bend = Math.max(MIN_BEND, (to.x - from.x) / 2)
  return { from, c1: { x: from.x + bend, y: ay }, c2: { x: to.x - bend, y: by }, to }
}

/** The same line, run from its other end. */
export function reverseCurve(curve: Curve): Curve {
  return { from: curve.to, c1: curve.c2, c2: curve.c1, to: curve.from }
}

function fixed(value: number): string {
  // Whole numbers stay whole; a fraction keeps two places.
  return String(Math.round(value * 100) / 100)
}

/** The SVG path of a curve: `M x y C x y, x y, x y`. */
export function curvePath(curve: Curve): string {
  return routePath([curve])
}

/** The point of the curve at `t`, from `0` (its start) to `1` (its end). */
export function curvePoint(curve: Curve, t: number): FlowPoint {
  const u = 1 - t
  const at = (start: number, lead: number, trail: number, end: number) =>
    u * u * u * start + 3 * u * u * t * lead + 3 * u * t * t * trail + t * t * t * end
  return {
    x: at(curve.from.x, curve.c1.x, curve.c2.x, curve.to.x),
    y: at(curve.from.y, curve.c1.y, curve.c2.y, curve.to.y),
  }
}

// ---------------------------------------------------------------- routes

/** The line of a joined pair as it is drawn: one curve, or several joined
 *  end to end where the line goes around a node box that stands in its way. */
export type Route = Curve[]

/** Clear space kept between a line and a node box it goes around. */
export const ROUTE_CLEAR = 8
/** How far before a box the line is level with its way past it, and how far after. */
const ROUTE_LEAD = 12
/** A line stands clear of a box when it keeps this far from it. */
const ROUTE_NEAR = 2
/** How far apart the points of a line that are looked at lie, and the most
 *  that are looked at on one curve. */
const ROUTE_STEP = 4
const ROUTE_POINTS = 512
/** How many times the way around is widened before the line is left as it is. */
const ROUTE_ROUNDS = 6

/** Points along a curve, close enough that no box is stepped over. */
function pointsAlong(curve: Curve): FlowPoint[] {
  const far = (p: FlowPoint, q: FlowPoint) => Math.hypot(q.x - p.x, q.y - p.y)
  // The curve is no longer than the way through its control points.
  const reach = far(curve.from, curve.c1) + far(curve.c1, curve.c2) + far(curve.c2, curve.to)
  const steps = Math.min(ROUTE_POINTS, Math.max(8, Math.ceil(reach / ROUTE_STEP)))
  const points: FlowPoint[] = []
  for (let at = 0; at <= steps; at++) points.push(curvePoint(curve, at / steps))
  return points
}

/** The boxes a line runs behind, or closer to than `ROUTE_NEAR`. */
function inTheWay(route: readonly Curve[], boxes: readonly Box[]): Box[] {
  const points = route.flatMap(pointsAlong)
  return boxes.filter((box) =>
    points.some(
      (point) =>
        point.x > box.x - ROUTE_NEAR &&
        point.x < box.x + box.width + ROUTE_NEAR &&
        point.y > box.y - ROUTE_NEAR &&
        point.y < box.y + box.height + ROUTE_NEAR,
    ),
  )
}

/** A straight stretch, as a curve. */
function straight(from: FlowPoint, to: FlowPoint): Curve {
  const third = { x: (to.x - from.x) / 3, y: (to.y - from.y) / 3 }
  return { from, c1: { x: from.x + third.x, y: from.y + third.y }, c2: { x: to.x - third.x, y: to.y - third.y }, to }
}

/** A curve between two points that leaves and arrives level. */
function level(from: FlowPoint, to: FlowPoint): Curve {
  const bend = Math.max(MIN_BEND, (to.x - from.x) / 2)
  return { from, c1: { x: from.x + bend, y: from.y }, c2: { x: to.x - bend, y: to.y }, to }
}

/**
 * The line from `a` to `b` (`edgeCurve`), led around the boxes of `others`
 * that stand in its way. A line between two layers that are not neighbours
 * would run behind the node boxes of the layer between, where it cannot be
 * followed; it passes over or under them instead, whichever is the shorter
 * way, level while it is beside them. Where that way is not free either, the
 * line goes around what stands there as well; when no way is found it is
 * left as it was. A line that nothing stands in, and a line within one
 * column, is the one curve of `edgeCurve`.
 */
export function edgeRoute(a: Box, b: Box, bulge: number, others: readonly Box[], clear = ROUTE_CLEAR): Route {
  const direct = edgeCurve(a, b, bulge)
  if (sameColumn(a, b)) return [direct]
  const blocking = (route: Route): Box[] => inTheWay(route, others)
  let inWay = blocking([direct])
  if (inWay.length === 0) return [direct]
  let best: Route = [direct]
  let fewest = inWay.length
  for (let round = 0; round < ROUTE_ROUNDS; round++) {
    const span = boundsOf(inWay)
    const enter = { x: span.x - ROUTE_LEAD, y: 0 }
    const leave = { x: span.x + span.width + ROUTE_LEAD, y: 0 }
    // What stands in the way reaches over an end of the line: there is no way around.
    if (enter.x - direct.from.x < MIN_BEND || direct.to.x - leave.x < MIN_BEND) break
    const detour = (y: number): number => Math.abs(direct.from.y - y) + Math.abs(direct.to.y - y)
    const over = span.y - clear
    const under = span.y + span.height + clear
    const more = new Set(inWay)
    for (const y of detour(over) <= detour(under) ? [over, under] : [under, over]) {
      const route = [level(direct.from, { x: enter.x, y }), straight({ x: enter.x, y }, { x: leave.x, y }), level({ x: leave.x, y }, direct.to)]
      const still = blocking(route)
      if (still.length === 0) return route
      if (still.length < fewest) {
        fewest = still.length
        best = route
      }
      for (const box of still) more.add(box)
    }
    // Neither way is free: around what stands in those ways too.
    if (more.size === inWay.length) break
    inWay = [...more]
  }
  return best
}

/** The same line, run from its other end. */
export function reverseRoute(route: Route): Route {
  return route.map(reverseCurve).reverse()
}

/** The SVG path of a route: `M x y C x y, x y, x y`, with one `C` per curve.
 *  A traveling mark runs along it from its start to its end. */
export function routePath(route: Route): string {
  const p = (point: FlowPoint) => `${fixed(point.x)} ${fixed(point.y)}`
  return `M ${p(route[0].from)} ${route.map((curve) => `C ${p(curve.c1)}, ${p(curve.c2)}, ${p(curve.to)}`).join(' ')}`
}

/** The smallest box that holds the line of a route. */
export function routeBounds(route: Route): Box {
  const points: Box[] = []
  for (const curve of route) {
    for (let at = 0; at <= 16; at++) {
      const point = curvePoint(curve, at / 16)
      points.push({ x: point.x, y: point.y, width: 0, height: 0 })
    }
  }
  return boundsOf(points)
}

/** The middle of a route: where its label sits. Of a line led around a box,
 *  the middle of the stretch that passes it. */
export function routeMiddle(route: Route): FlowPoint {
  return curvePoint(route[(route.length - 1) >> 1], 0.5)
}

// ---------------------------------------------------------------- labels

/** Clear space kept between two label boxes. */
export const LABEL_GAP = 2
/** Clear space kept between a label box and a node box. */
export const LABEL_CLEAR = 4
/** How many places are tried before the label goes under everything. */
const PLACE_LIMIT = 800

function grown(box: Box, by: number): Box {
  return { x: box.x - by, y: box.y - by, width: box.width + by * 2, height: box.height + by * 2 }
}

/**
 * Where a label box sits: centred on `centre` (the middle of its line) when
 * nothing is there, else moved the least that keeps it off every node box
 * and off every label already placed.
 *
 * The places tried are the wished one and, for a place that lies on an
 * obstacle, the four places just clear of that obstacle (below, above, right
 * and left of it); the nearest place not yet tried is tried next. Every place
 * is a pair of the wished coordinate or an obstacle edge, so there are
 * finitely many, and after `PLACE_LIMIT` tries the label goes under every
 * obstacle, where nothing lies: it always terminates.
 */
export function placeLabel(centre: FlowPoint, size: Size, nodes: readonly Box[], labels: readonly Box[]): Box {
  const obstacles = [...nodes.map((box) => grown(box, LABEL_CLEAR)), ...labels.map((box) => grown(box, LABEL_GAP))]
  const { width, height } = size
  const wish = { x: Math.round(centre.x - width / 2), y: Math.round(centre.y - height / 2) }
  const blocker = (x: number, y: number): Box | undefined =>
    obstacles.find((o) => x < o.x + o.width && o.x < x + width && y < o.y + o.height && o.y < y + height)
  const far = (at: FlowPoint): number => Math.hypot(at.x - wish.x, at.y - wish.y)

  const open: FlowPoint[] = [wish]
  const seen = new Set<string>([`${wish.x},${wish.y}`])
  for (let tries = 0; tries < PLACE_LIMIT && open.length > 0; tries++) {
    // The nearest place not yet tried; the earlier of two equally near.
    let nearest = 0
    for (let at = 1; at < open.length; at++) if (far(open[at]) < far(open[nearest])) nearest = at
    const [place] = open.splice(nearest, 1)
    const hit = blocker(place.x, place.y)
    if (!hit) return { x: place.x, y: place.y, width, height }
    const clear = [
      { x: place.x, y: hit.y + hit.height },
      { x: place.x, y: hit.y - height },
      { x: hit.x + hit.width, y: place.y },
      { x: hit.x - width, y: place.y },
    ]
    for (const next of clear) {
      const key = `${next.x},${next.y}`
      if (seen.has(key)) continue
      seen.add(key)
      open.push(next)
    }
  }
  const under = boundsOf(obstacles)
  return { x: wish.x, y: under.y + under.height, width, height }
}

// ---------------------------------------------------------------- view

/** The part of the diagram a viewport of `size` shows, in diagram units. */
export function visibleBox(view: FlowView, size: Size): Box {
  // `0 - x`, not `-x`: a view at the origin shows from 0, not from -0.
  return { x: (0 - view.x) / view.zoom, y: (0 - view.y) / view.zoom, width: size.width / view.zoom, height: size.height / view.zoom }
}

/** The view at the same zoom with the diagram point `at` in the middle of the viewport. */
export function centreView(view: FlowView, at: FlowPoint, size: Size): FlowView {
  return { zoom: view.zoom, x: size.width / 2 - at.x * view.zoom, y: size.height / 2 - at.y * view.zoom }
}

/** How far one axis moves so that `[low, high]` lies within `[margin, extent - margin]`. */
function shift(low: number, high: number, extent: number, margin: number): number {
  // The start of the box wins where the box is longer than the room.
  if (low < margin) return margin - low
  if (high > extent - margin) return -Math.min(high - (extent - margin), low - margin)
  return 0
}

/**
 * The view panned the least that shows `box` (diagram units) whole, with
 * `margin` screen pixels around it. The same view object when the box is
 * already shown: nothing moves.
 *
 * `corner` is the bottom-right part of the viewport that something lies
 * over (the canvas controls and the minimap). A box that would lie under it
 * is moved out of it, to the left or upwards, whichever is the shorter way,
 * when the box has room there; a box too large for either way stays.
 */
export function panIntoView(view: FlowView, box: Box, size: Size, margin = 12, corner?: Size): FlowView {
  const width = box.width * view.zoom
  const height = box.height * view.zoom
  const left = box.x * view.zoom + view.x
  const top = box.y * view.zoom + view.y
  let dx = shift(left, left + width, size.width, margin)
  let dy = shift(top, top + height, size.height, margin)
  if (corner) {
    // How far the box reaches into the corner, each way.
    const overX = left + dx + width - (size.width - corner.width)
    const overY = top + dy + height - (size.height - corner.height)
    if (overX > 0 && overY > 0) {
      const roomLeft = left + dx - overX >= margin
      const roomUp = top + dy - overY >= margin
      if (roomLeft && (!roomUp || overX <= overY)) dx -= overX
      else if (roomUp) dy -= overY
    }
  }
  return dx === 0 && dy === 0 ? view : { zoom: view.zoom, x: view.x + dx, y: view.y + dy }
}

/**
 * The zoom after one wheel event: a power of two of the wheel travel, so
 * that equal travel zooms by an equal ratio in and out. A pinch (the browser
 * reports it as a wheel with Ctrl) travels less and zooms more. Kept within
 * the zoom bounds.
 */
export function wheelZoom(zoom: number, deltaY: number, deltaMode = 0, pinch = false): number {
  // Lines and pages, where a device reports those, in pixels.
  const pixels = deltaY * (deltaMode === 1 ? 16 : deltaMode === 2 ? 400 : 1)
  if (!Number.isFinite(pixels)) return clampZoom(zoom)
  return clampZoom(zoom * Math.pow(2, -pixels * (pinch ? 0.01 : 0.002)))
}

/** A viewport with no size (nothing is laid out yet) is read as `FIT_FALLBACK`. */
export function sizeOr(size: Size): Size {
  return { width: size.width > 0 ? size.width : FIT_FALLBACK.width, height: size.height > 0 ? size.height : FIT_FALLBACK.height }
}

/** The least room the diagram is fitted into beside or above a reserved corner. */
const FIT_MIN_ROOM = 160

/**
 * `Fit`: the view that shows all of `bounds`, clear of the bottom-right
 * corner of the viewport, where the canvas controls and the minimap lie
 * (`corner` is their size with its margin). The diagram is fitted to the
 * whole viewport when that leaves the corner free; otherwise into the room
 * left of the corner or the room above it, whichever shows it larger.
 */
export function fitClear(bounds: Box, size: Size, corner: Size, pad = FIT_PAD): FlowView {
  const { width, height } = sizeOr(size)
  const whole = fitView(bounds, { width, height }, pad)
  const right = bounds.x * whole.zoom + whole.x + bounds.width * whole.zoom
  const bottom = bounds.y * whole.zoom + whole.y + bounds.height * whole.zoom
  if (right <= width - corner.width || bottom <= height - corner.height) return whole
  const beside = width - corner.width >= FIT_MIN_ROOM ? fitView(bounds, { width: width - corner.width, height }, pad) : null
  const above = height - corner.height >= FIT_MIN_ROOM ? fitView(bounds, { width, height: height - corner.height }, pad) : null
  if (beside && above) return above.zoom > beside.zoom ? above : beside
  return beside ?? above ?? whole
}

// ---------------------------------------------------------------- minimap

export const MINIMAP: Size = { width: 220, height: 132 }
const MINIMAP_PAD = 6

/** How the minimap draws the diagram: a diagram point `p` is at
 *  `p * scale + (x, y)` in minimap pixels. */
export interface MinimapFrame {
  scale: number
  x: number
  y: number
}

/**
 * The frame that shows all of `content` (the drawn nodes together with the
 * part of the diagram now visible) inside the minimap, centred.
 */
export function minimapFrame(content: Box, size: Size = MINIMAP): MinimapFrame {
  const roomX = size.width - MINIMAP_PAD * 2
  const roomY = size.height - MINIMAP_PAD * 2
  const scale = Math.min(roomX / Math.max(1, content.width), roomY / Math.max(1, content.height))
  return {
    scale,
    x: (size.width - content.width * scale) / 2 - content.x * scale,
    y: (size.height - content.height * scale) / 2 - content.y * scale,
  }
}

/** A box of the diagram as the minimap draws it. */
export function minimapBox(frame: MinimapFrame, box: Box): Box {
  return { x: box.x * frame.scale + frame.x, y: box.y * frame.scale + frame.y, width: box.width * frame.scale, height: box.height * frame.scale }
}

/** The diagram point under a point of the minimap. */
export function minimapPoint(frame: MinimapFrame, at: FlowPoint): FlowPoint {
  return { x: (at.x - frame.x) / frame.scale, y: (at.y - frame.y) / frame.scale }
}
