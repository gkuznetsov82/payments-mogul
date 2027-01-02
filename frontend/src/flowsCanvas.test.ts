// The Flows canvas helpers (spec 60 §Flows navigation, layout and layer
// names; handoff 103 criteria 3–5 and 7): where a line runs, where its label
// sits, how the view pans, zooms and fits, and what the minimap shows. Pure
// functions: every box and point below is made up here.

import { describe, expect, it } from 'vitest'
import { FIT_FALLBACK, ZOOM_MAX, ZOOM_MIN, boxesOverlap } from './flows'
import type { Box } from './flows'
import type { Route } from './flowsCanvas'
import {
  LABEL_CLEAR,
  LABEL_GAP,
  MINIMAP,
  ROUTE_CLEAR,
  centreView,
  comesFirst,
  curvePath,
  curvePoint,
  edgeCurve,
  edgeRoute,
  fitClear,
  minimapBox,
  minimapFrame,
  minimapPoint,
  panIntoView,
  placeLabel,
  reverseCurve,
  reverseRoute,
  routeBounds,
  routeMiddle,
  routePath,
  sameColumn,
  sizeOr,
  visibleBox,
  wheelZoom,
} from './flowsCanvas'

const box = (x: number, y: number, width = 360, height = 100): Box => ({ x, y, width, height })

describe('flowsCanvas: the line of a pair', () => {
  it('tells a column from two columns, and which end comes first', () => {
    const left = box(0, 200)
    const right = box(750, 0)
    const below = box(0, 400)
    // Shifted sideways, still over each other: one column.
    const askew = box(300, 500)
    expect(sameColumn(left, right)).toBe(false)
    expect(sameColumn(left, below)).toBe(true)
    expect(sameColumn(left, askew)).toBe(true)
    expect(sameColumn(left, box(360, 0))).toBe(false)
    // The left box first, wherever it stands up or down.
    expect(comesFirst(left, right)).toBe(true)
    expect(comesFirst(right, left)).toBe(false)
    // In one column the upper box first.
    expect(comesFirst(left, below)).toBe(true)
    expect(comesFirst(below, left)).toBe(false)
    expect(comesFirst(askew, left)).toBe(false)
  })

  it('between two columns leaves the right side of the left box and enters the left side of the right box', () => {
    const a = box(0, 200, 360, 100)
    const b = box(750, 0, 360, 60)
    const curve = edgeCurve(a, b, 260)
    expect(curve.from).toEqual({ x: 360, y: 250 })
    expect(curve.to).toEqual({ x: 750, y: 30 })
    // It leaves and enters level: each control point is at the height of its end.
    expect(curve.c1.y).toBe(250)
    expect(curve.c2.y).toBe(30)
    expect(curve.c1.x).toBeGreaterThan(curve.from.x)
    expect(curve.c2.x).toBeLessThan(curve.to.x)
    // Its middle is the middle of the gap between the two boxes.
    expect(curvePoint(curve, 0.5)).toEqual({ x: 555, y: 140 })
    expect(curvePoint(curve, 0)).toEqual(curve.from)
    expect(curvePoint(curve, 1)).toEqual(curve.to)
  })

  it('follows a box wherever it was dropped, also when the two stand close', () => {
    const a = box(0, 0)
    // Dropped ten pixels to the right of `a`.
    const near = box(370, 300)
    const curve = edgeCurve(a, near, 260)
    expect(curve.from).toEqual({ x: 360, y: 50 })
    expect(curve.to).toEqual({ x: 370, y: 350 })
    // Still level at both ends: the bend does not shrink to nothing.
    expect(curve.c1.x - curve.from.x).toBeGreaterThanOrEqual(24)
    expect(curve.to.x - curve.c2.x).toBeGreaterThanOrEqual(24)
    // Dropped to the left of its neighbour, the dropped box is the first end.
    const moved = box(-900, 40)
    expect(comesFirst(moved, a)).toBe(true)
    const back = edgeCurve(moved, a, 260)
    expect(back.from).toEqual({ x: -540, y: 90 })
    expect(back.to).toEqual({ x: 0, y: 50 })
  })

  it('within one column leaves and enters on the right and bulges to the right, clear of both boxes', () => {
    const a = box(0, 0, 360, 52)
    const b = box(0, 100, 360, 132)
    const curve = edgeCurve(a, b, 260)
    expect(curve.from).toEqual({ x: 360, y: 26 })
    expect(curve.to).toEqual({ x: 360, y: 166 })
    expect(curve.c1).toEqual({ x: 620, y: 26 })
    expect(curve.c2).toEqual({ x: 620, y: 166 })
    // Every point of it lies at or right of the boxes' right side.
    for (let t = 0; t <= 1; t += 0.05) expect(curvePoint(curve, t).x).toBeGreaterThanOrEqual(360)
    // Its middle is three quarters of the bulge out.
    expect(curvePoint(curve, 0.5)).toEqual({ x: 360 + 195, y: 96 })
    // Two boxes of one column that do not line up: out from the one further right.
    const askew = edgeCurve(box(0, 0), box(100, 300), 90)
    expect(askew.from.x).toBe(360)
    expect(askew.to.x).toBe(460)
    expect(askew.c1.x).toBe(550)
    expect(askew.c2.x).toBe(550)
  })

  it('writes the path a mark travels, and the same line run from its other end', () => {
    const curve = edgeCurve(box(0, 200, 360, 100), box(750, 0, 360, 60), 260)
    expect(curvePath(curve)).toBe('M 360 250 C 555 250, 555 30, 750 30')
    const back = reverseCurve(curve)
    expect(curvePath(back)).toBe('M 750 30 C 555 30, 555 250, 360 250')
    // The same points, passed the other way round.
    for (const t of [0, 0.1, 0.25, 0.5, 0.8, 1]) {
      const there = curvePoint(curve, t)
      const again = curvePoint(back, 1 - t)
      expect(again.x).toBeCloseTo(there.x, 9)
      expect(again.y).toBeCloseTo(there.y, 9)
    }
    expect(reverseCurve(back)).toEqual(curve)
    // A fraction keeps two places.
    expect(curvePath({ from: { x: 0.125, y: 1 / 3 }, c1: { x: 1, y: 1 }, c2: { x: 2, y: 2 }, to: { x: 3, y: 2.5 } })).toBe('M 0.13 0.33 C 1 1, 2 2, 3 2.5')
  })
})

describe('flowsCanvas: a line is led around a box in its way', () => {
  /** Whether the route comes inside the box. */
  const behind = (route: Route, other: Box): boolean => {
    for (const curve of route) {
      for (let at = 0; at <= 200; at++) {
        const point = curvePoint(curve, at / 200)
        if (point.x > other.x && point.x < other.x + other.width && point.y > other.y && point.y < other.y + other.height) return true
      }
    }
    return false
  }
  // Two layers apart: the left layer at x 0, the layer between at 750, the right layer at 1500.
  const a = box(0, 200)
  const b = box(1500, 200)
  const between = box(750, 180, 360, 140)

  it('leaves a line with nothing in its way as the one curve it was', () => {
    const direct = edgeCurve(a, b, 260)
    expect(edgeRoute(a, b, 260, [])).toEqual([direct])
    // Boxes beside the line, above and below it, are not in its way.
    expect(edgeRoute(a, b, 260, [box(750, -200), box(750, 400), box(0, 400), box(1500, -100)])).toEqual([direct])
    // A line within one column bulges beside it, and is not led anywhere.
    const below = box(0, 600)
    expect(edgeRoute(a, below, 260, [box(0, 400)])).toEqual([edgeCurve(a, below, 260)])
  })

  it('passes over or under the box, whichever is the shorter way, level while beside it', () => {
    expect(behind([edgeCurve(a, b, 260)], between)).toBe(true)
    const route = edgeRoute(a, b, 260, [between])
    expect(route).toHaveLength(3)
    expect(behind(route, between)).toBe(false)
    // The ends are those of the straight line: the facing sides.
    expect(route[0].from).toEqual({ x: 360, y: 250 })
    expect(route[2].to).toEqual({ x: 1500, y: 250 })
    // Joined end to end.
    expect(route[1].from).toEqual(route[0].to)
    expect(route[2].from).toEqual(route[1].to)
    // The line's ends are at 250 and the box reaches from 180 to 320: over it is the shorter way.
    const y = between.y - ROUTE_CLEAR
    expect(route[1].from).toEqual({ x: 750 - 12, y })
    expect(route[1].to).toEqual({ x: 750 + 360 + 12, y })
    for (let t = 0; t <= 1; t += 0.1) expect(curvePoint(route[1], t).y).toBeCloseTo(y, 9)
    // It arrives at the way past level, and leaves it level.
    expect(route[0].c2.y).toBe(y)
    expect(route[2].c1.y).toBe(y)
    // A box that reaches further up: under it.
    const high = box(750, -300, 360, 560)
    const under = edgeRoute(a, b, 260, [high])
    expect(under[1].from.y).toBe(high.y + high.height + ROUTE_CLEAR)
    expect(behind(under, high)).toBe(false)
  })

  it('goes around what stands in the shorter way as well', () => {
    // Over the box in its way lies another, 16 above it: the way between them is free.
    const upper = box(750, 64, 360, 100)
    const narrow = edgeRoute(a, b, 260, [between, upper])
    expect(narrow[1].from.y).toBe(between.y - ROUTE_CLEAR)
    expect(behind(narrow, between) || behind(narrow, upper)).toBe(false)
    // A box that closes that way: under the first box instead.
    const lid = box(750, 120, 360, 58)
    const other = edgeRoute(a, b, 260, [between, lid])
    expect(other[1].from.y).toBe(between.y + between.height + ROUTE_CLEAR)
    expect(behind(other, between) || behind(other, lid)).toBe(false)
    // Both ways closed: around the whole stack.
    const floor = box(750, 322, 360, 100)
    const stack = [between, lid, floor]
    const around = edgeRoute(a, b, 260, stack)
    expect(around).toHaveLength(3)
    for (const other of stack) expect(behind(around, other)).toBe(false)
    expect([lid.y - ROUTE_CLEAR, floor.y + floor.height + ROUTE_CLEAR]).toContain(around[1].from.y)
    // Boxes in two layers between the ends: level beside both.
    const c = box(2250, 200)
    const first = box(750, 150, 360, 200)
    const second = box(1500, 150, 360, 200)
    const long = edgeRoute(a, c, 260, [first, second])
    expect(long[1].from.x).toBe(750 - 12)
    expect(long[1].to.x).toBe(1500 + 360 + 12)
    expect(behind(long, first) || behind(long, second)).toBe(false)
  })

  it('always ends: a box with no room beside it leaves the line as it was', () => {
    const direct = [edgeCurve(a, b, 260)]
    // It reaches to the left end of the line, so there is no way in front of it.
    expect(edgeRoute(a, b, 260, [box(370, 180, 800, 140)])).toEqual(direct)
    // It reaches to the right end.
    expect(edgeRoute(a, b, 260, [box(900, 180, 590, 140)])).toEqual(direct)
    // A wall of boxes however the line turns: some route comes back, with the ends it had.
    const wall: Box[] = []
    for (let row = -40; row <= 40; row++) wall.push(box(750, row * 110, 360, 100))
    const route = edgeRoute(a, b, 260, wall)
    expect(route[0].from).toEqual(direct[0].from)
    expect(route[route.length - 1].to).toEqual(direct[0].to)
  })

  it('writes the whole line as one path, runs it from its other end, and finds its middle and its extent', () => {
    const route = edgeRoute(a, b, 260, [between])
    const y = between.y - ROUTE_CLEAR
    expect(routePath(route)).toBe(`M 360 250 C 549 250, 549 ${y}, 738 ${y} C 866 ${y}, 994 ${y}, 1122 ${y} C 1311 ${y}, 1311 250, 1500 250`)
    const back = reverseRoute(route)
    expect(routePath(back)).toBe(`M 1500 250 C 1311 250, 1311 ${y}, 1122 ${y} C 994 ${y}, 866 ${y}, 738 ${y} C 549 ${y}, 549 250, 360 250`)
    expect(reverseRoute(back)).toEqual(route)
    // The middle of a line led around a box is the middle of its level stretch.
    expect(routeMiddle(route)).toEqual({ x: 930, y })
    expect(routeMiddle(back)).toEqual({ x: 930, y })
    // Of a line that is one curve, the middle of that curve.
    const one = [edgeCurve(box(0, 200, 360, 100), box(750, 0, 360, 60), 260)]
    expect(routeMiddle(one)).toEqual(curvePoint(one[0], 0.5))
    expect(routePath(one)).toBe(curvePath(one[0]))
    // The extent holds the whole line.
    expect(routeBounds(route)).toEqual({ x: 360, y, width: 1140, height: 250 - y })
    // A line within one column reaches beside it.
    const bulge = routeBounds([edgeCurve(box(0, 0, 360, 60), box(0, 132, 360, 60), 260)])
    expect(bulge.x).toBe(360)
    expect(bulge.width).toBeCloseTo(195, 9)
  })
})

describe('flowsCanvas: the place of a label', () => {
  const SIZE = { width: 230, height: 40 }
  const clear = (label: Box, nodes: Box[], labels: Box[]) => {
    for (const node of nodes) expect(boxesOverlap(label, node)).toBe(false)
    for (const other of labels) expect(boxesOverlap(label, other)).toBe(false)
  }

  it('sits centred on the middle of its line when nothing is there', () => {
    const nodes = [box(0, 0), box(750, 0)]
    expect(placeLabel({ x: 555, y: 50 }, SIZE, nodes, [])).toEqual({ x: 440, y: 30, width: 230, height: 40 })
    // A lane as narrow as the smallest layer gap allows still holds it.
    const tight = [box(0, 0), box(360 + 230 + 16, 0)]
    const label = placeLabel({ x: 360 + 123, y: 50 }, SIZE, tight, [])
    expect(label).toEqual({ x: 368, y: 30, width: 230, height: 40 })
    clear(label, tight, [])
  })

  it('moves the least that keeps it off a node box, with clear space between', () => {
    // The middle of the line falls on a node: just under it is nearest.
    const node = box(400, 0, 360, 100)
    const label = placeLabel({ x: 580, y: 80 }, SIZE, [node], [])
    expect(label.x).toBe(465)
    expect(label.y).toBe(100 + LABEL_CLEAR)
    clear(label, [node], [])
    // Nearer its top: just over it.
    const over = placeLabel({ x: 580, y: 20 }, SIZE, [node], [])
    expect(over.x).toBe(465)
    expect(over.y).toBe(-LABEL_CLEAR - 40)
    // A tall node, the wish near its left side: out to the left is nearest.
    const tall = box(400, 0, 360, 900)
    const beside = placeLabel({ x: 410, y: 450 }, SIZE, [tall], [])
    expect(beside.y).toBe(430)
    expect(beside.x).toBe(400 - LABEL_CLEAR - 230)
    clear(beside, [tall], [])
  })

  it('stacks labels that wish for the same place, none on another', () => {
    const nodes = [box(0, 0, 360, 400), box(750, 0, 360, 400)]
    const labels: Box[] = []
    for (let i = 0; i < 12; i++) {
      const label = placeLabel({ x: 555, y: 200 }, SIZE, nodes, labels)
      clear(label, nodes, labels)
      // In the lane, as near the wish as the ones before allow.
      expect(label.x).toBe(440)
      labels.push(label)
    }
    expect(labels[0].y).toBe(180)
    // The second goes just under the first, the third just over it.
    expect(labels[1].y).toBe(180 + 40 + LABEL_GAP)
    expect(labels[2].y).toBe(180 - 40 - LABEL_GAP)
    const tops = labels.map((label) => label.y).sort((a, b) => a - b)
    tops.slice(1).forEach((top, i) => expect(top - tops[i]).toBe(40 + LABEL_GAP))
  })

  it('always ends, and ends clear, however crowded the diagram is', () => {
    // A wall of nodes with no room between them, and labels on top of it.
    const nodes: Box[] = []
    for (let column = 0; column < 12; column++) for (let row = 0; row < 12; row++) nodes.push(box(column * 362, row * 102, 360, 100))
    const labels: Box[] = []
    const started = Date.now()
    for (let i = 0; i < 40; i++) {
      const label = placeLabel({ x: 2000 + (i % 5) * 37, y: 600 + (i % 7) * 11 }, SIZE, nodes, labels)
      clear(label, nodes, labels)
      expect(Number.isFinite(label.x) && Number.isFinite(label.y)).toBe(true)
      labels.push(label)
    }
    expect(Date.now() - started).toBeLessThan(5000)
    // The same input gives the same place: a new tick with the same flows moves no label.
    const again: Box[] = []
    for (let i = 0; i < 40; i++) again.push(placeLabel({ x: 2000 + (i % 5) * 37, y: 600 + (i % 7) * 11 }, SIZE, nodes, again))
    expect(again).toEqual(labels)
  })
})

describe('flowsCanvas: the view', () => {
  const SIZE = { width: 1000, height: 600 }

  it('says which part of the diagram the viewport shows, and centres the view on a point', () => {
    expect(visibleBox({ x: 0, y: 0, zoom: 1 }, SIZE)).toEqual({ x: 0, y: 0, width: 1000, height: 600 })
    expect(visibleBox({ x: -200, y: 100, zoom: 0.5 }, SIZE)).toEqual({ x: 400, y: -200, width: 2000, height: 1200 })
    const view = centreView({ x: 7, y: 9, zoom: 2 }, { x: 300, y: 100 }, SIZE)
    expect(view).toEqual({ zoom: 2, x: -100, y: 100 })
    const shown = visibleBox(view, SIZE)
    expect(shown.x + shown.width / 2).toBe(300)
    expect(shown.y + shown.height / 2).toBe(100)
  })

  it('pans the least that shows a box whole, and not at all when it is shown', () => {
    const view = { x: 0, y: 0, zoom: 1 }
    const inside = box(100, 100, 200, 44)
    // The same object: nothing moved, nothing to redraw.
    expect(panIntoView(view, inside, SIZE)).toBe(view)
    // Off to the right and below: its far corner comes to the margin.
    expect(panIntoView(view, box(1200, 700, 200, 44), SIZE, 12)).toEqual({ zoom: 1, x: -(1400 - 988), y: -(744 - 588) })
    // Off to the left and above: its near corner comes to the margin.
    expect(panIntoView(view, box(-500, -300, 200, 44), SIZE, 12)).toEqual({ zoom: 1, x: 512, y: 312 })
    // One axis only.
    expect(panIntoView(view, box(100, 700, 200, 44), SIZE, 12)).toEqual({ zoom: 1, x: 0, y: -(744 - 588) })
    // At a zoom the box is measured on screen.
    const zoomed = { x: 50, y: 20, zoom: 2 }
    const next = panIntoView(zoomed, box(600, 100, 100, 20), SIZE, 12)
    expect(next.zoom).toBe(2)
    expect(600 * 2 + next.x + 200).toBe(988)
    expect(next.y).toBe(20)
    // A box wider than the room shows its start.
    const wide = panIntoView(view, box(2000, 100, 3000, 44), SIZE, 12)
    expect(2000 + wide.x).toBe(12)
  })

  it('moves a box out from under the corner of the viewport, the shorter way', () => {
    const view = { x: 0, y: 0, zoom: 1 }
    // The corner starts at x 760 and y 416 of a 1000 by 600 viewport.
    const corner = { width: 240, height: 184 }
    const at = (next: { x: number; y: number }, b: Box) => ({ right: b.x + next.x + b.width, bottom: b.y + next.y + b.height })
    // In view and under the corner: 128 up is less than 190 to the left.
    expect(panIntoView(view, box(800, 500, 150, 44), SIZE, 12, corner)).toEqual({ zoom: 1, x: 0, y: -128 })
    // 40 to the left is less than 164 up.
    expect(panIntoView(view, box(700, 430, 100, 150), SIZE, 12, corner)).toEqual({ zoom: 1, x: -40, y: 0 })
    // Beside the corner or above it: nothing moves.
    expect(panIntoView(view, box(100, 500, 200, 44), SIZE, 12, corner)).toBe(view)
    expect(panIntoView(view, box(800, 100, 150, 44), SIZE, 12, corner)).toBe(view)
    // Off to the right and below: into view, and then out of the corner.
    const far = box(1200, 700, 200, 44)
    const shown = panIntoView(view, far, SIZE, 12, corner)
    expect(at(shown, far).right <= 760 || at(shown, far).bottom <= 416).toBe(true)
    expect(at(shown, far).right).toBeLessThanOrEqual(988)
    expect(at(shown, far).bottom).toBeLessThanOrEqual(588)
    // The shorter way has no room (the box would leave the viewport): the other way.
    expect(panIntoView(view, box(20, 500, 800, 44), SIZE, 12, corner)).toEqual({ zoom: 1, x: 0, y: -128 })
    // No room either way: the box stays where the viewport shows it.
    expect(panIntoView(view, box(20, 20, 960, 560), SIZE, 12, corner)).toBe(view)
    // Without a corner the box may lie there.
    expect(panIntoView(view, box(800, 500, 150, 44), SIZE, 12)).toBe(view)
    // At a zoom the box and the corner are measured on screen.
    const zoomed = panIntoView({ x: 0, y: 0, zoom: 2 }, box(400, 250, 75, 22), SIZE, 12, corner)
    expect(zoomed).toEqual({ zoom: 2, x: 0, y: -128 })
  })

  it('zooms by the wheel in equal ratios, in and out, within 0.1–2.5', () => {
    const inward = wheelZoom(1, -100)
    const outward = wheelZoom(1, 100)
    expect(inward).toBeGreaterThan(1)
    expect(outward).toBeLessThan(1)
    expect(inward * outward).toBeCloseTo(1, 12)
    // No travel, no change.
    expect(wheelZoom(0.7, 0)).toBe(0.7)
    // Twice the travel is the ratio twice.
    expect(wheelZoom(1, -200)).toBeCloseTo(inward * inward, 12)
    // A pinch zooms more for the same travel; lines and pages count as pixels do.
    expect(wheelZoom(1, -10, 0, true)).toBeGreaterThan(wheelZoom(1, -10))
    expect(wheelZoom(1, -3, 1)).toBeCloseTo(wheelZoom(1, -48), 12)
    expect(wheelZoom(1, -1, 2)).toBeCloseTo(wheelZoom(1, -400), 12)
    // The bounds hold whatever the travel.
    expect(wheelZoom(2.4, -100000)).toBe(ZOOM_MAX)
    expect(wheelZoom(0.11, 100000)).toBe(ZOOM_MIN)
    expect(wheelZoom(ZOOM_MAX, -50)).toBe(ZOOM_MAX)
    expect(wheelZoom(ZOOM_MIN, 50)).toBe(ZOOM_MIN)
    for (const delta of [Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
      const zoom = wheelZoom(1.5, delta)
      expect(zoom).toBeGreaterThanOrEqual(ZOOM_MIN)
      expect(zoom).toBeLessThanOrEqual(ZOOM_MAX)
    }
  })

  it('reads a viewport with no size as the fallback size', () => {
    expect(sizeOr({ width: 0, height: 0 })).toEqual(FIT_FALLBACK)
    expect(sizeOr({ width: 800, height: 0 })).toEqual({ width: 800, height: FIT_FALLBACK.height })
    expect(sizeOr({ width: 800, height: 450 })).toEqual({ width: 800, height: 450 })
  })
})

describe('flowsCanvas: Fit', () => {
  const SIZE = { width: 1000, height: 600 }
  const CORNER = { width: 240, height: 180 }
  /** The bounds on screen at a view. */
  const onScreen = (bounds: Box, view: { x: number; y: number; zoom: number }) => ({
    left: bounds.x * view.zoom + view.x,
    top: bounds.y * view.zoom + view.y,
    right: (bounds.x + bounds.width) * view.zoom + view.x,
    bottom: (bounds.y + bounds.height) * view.zoom + view.y,
  })
  const expectShownClear = (bounds: Box, size = SIZE) => {
    const view = fitClear(bounds, size, CORNER)
    const at = onScreen(bounds, view)
    expect(at.left).toBeGreaterThanOrEqual(0)
    expect(at.top).toBeGreaterThanOrEqual(0)
    expect(at.right).toBeLessThanOrEqual(size.width + 1e-9)
    expect(at.bottom).toBeLessThanOrEqual(size.height + 1e-9)
    // Not under the corner where the controls and the minimap lie.
    expect(at.right <= size.width - CORNER.width + 1e-9 || at.bottom <= size.height - CORNER.height + 1e-9).toBe(true)
    expect(view.zoom).toBeLessThanOrEqual(1)
    expect(view.zoom).toBeGreaterThanOrEqual(ZOOM_MIN)
    return view
  }

  it('centres a small diagram in the whole viewport, and never zooms in past 1', () => {
    const bounds = box(-40, 300, 360, 100)
    const view = expectShownClear(bounds)
    expect(view.zoom).toBe(1)
    const at = onScreen(bounds, view)
    expect((at.left + at.right) / 2).toBe(500)
    expect((at.top + at.bottom) / 2).toBe(300)
  })

  it('keeps a wide diagram whole and uses the whole width when the corner stays free', () => {
    // Wide and low: fitted to the width, it ends above the corner.
    const bounds = box(0, 0, 3000, 400)
    const view = expectShownClear(bounds)
    expect(view.zoom).toBeCloseTo((1000 - 48) / 3000, 9)
  })

  it('moves a diagram that would lie under the corner beside it or above it, whichever shows it larger', () => {
    // Tall: fitted to the height it would fill the corner; there is more room beside it.
    const tall = box(0, 0, 900, 2000)
    const beside = expectShownClear(tall)
    expect(onScreen(tall, beside).right).toBeLessThanOrEqual(1000 - 240)
    // As wide as it is tall, and large: the room above the corner shows less
    // of the height, the room beside it less of the width; the larger view wins.
    const square = box(0, 0, 2000, 2000)
    const view = expectShownClear(square)
    const besideZoom = Math.min((760 - 48) / 2000, (600 - 48) / 2000)
    const aboveZoom = Math.min((1000 - 48) / 2000, (420 - 48) / 2000)
    expect(view.zoom).toBeCloseTo(Math.max(besideZoom, aboveZoom), 9)
    // Wide, and tall enough to reach the corner.
    expectShownClear(box(-500, -200, 2600, 1500))
  })

  it('fits into the fallback size where the viewport has none, and stays within the zoom range for a huge diagram', () => {
    const bounds = box(0, 0, 1860, 900)
    const none = fitClear(bounds, { width: 0, height: 0 }, CORNER)
    const at = onScreen(bounds, none)
    expect(at.left).toBeGreaterThanOrEqual(0)
    expect(at.right).toBeLessThanOrEqual(FIT_FALLBACK.width)
    expect(at.bottom).toBeLessThanOrEqual(FIT_FALLBACK.height)
    expect(fitClear(box(0, 0, 500000, 500000), SIZE, CORNER).zoom).toBe(ZOOM_MIN)
    // A viewport smaller than the corner is fitted as a whole.
    const small = fitClear(box(0, 0, 400, 300), { width: 200, height: 150 }, CORNER)
    expect(small.zoom).toBeGreaterThanOrEqual(ZOOM_MIN)
    expect(Number.isFinite(small.x) && Number.isFinite(small.y)).toBe(true)
  })
})

describe('flowsCanvas: the minimap', () => {
  it('shows all of its content, centred, to one scale', () => {
    const content = box(-200, 100, 2200, 660)
    const frame = minimapFrame(content)
    const drawn = minimapBox(frame, content)
    // Fitted to the width here, with the pad on both sides.
    expect(drawn.x).toBeCloseTo(6, 9)
    expect(drawn.x + drawn.width).toBeCloseTo(MINIMAP.width - 6, 9)
    expect(drawn.y).toBeGreaterThanOrEqual(6)
    expect(drawn.y + drawn.height).toBeLessThanOrEqual(MINIMAP.height - 6)
    expect(drawn.y + drawn.height / 2).toBeCloseTo(MINIMAP.height / 2, 9)
    // A box of the diagram keeps its shape.
    const node = minimapBox(frame, box(550, 300, 360, 90))
    expect(node.width / node.height).toBeCloseTo(4, 9)
    // Tall content is fitted to the height.
    const tall = minimapFrame(box(0, 0, 100, 5000))
    const column = minimapBox(tall, box(0, 0, 100, 5000))
    expect(column.y).toBeCloseTo(6, 9)
    expect(column.y + column.height).toBeCloseTo(MINIMAP.height - 6, 9)
    expect(column.x + column.width / 2).toBeCloseTo(MINIMAP.width / 2, 9)
  })

  it('a point of the minimap is the point of the diagram drawn there', () => {
    const frame = minimapFrame(box(-200, 100, 2200, 660))
    for (const at of [
      { x: 0, y: 0 },
      { x: 110, y: 66 },
      { x: 219.5, y: 3 },
    ]) {
      const point = minimapPoint(frame, at)
      const drawn = minimapBox(frame, { x: point.x, y: point.y, width: 0, height: 0 })
      expect(drawn.x).toBeCloseTo(at.x, 9)
      expect(drawn.y).toBeCloseTo(at.y, 9)
    }
    // Centring the view on that point puts the visible rectangle's middle on the pointer.
    const size = { width: 1000, height: 600 }
    const at = { x: 150, y: 40 }
    const view = centreView({ x: 0, y: 0, zoom: 1.5 }, minimapPoint(frame, at), size)
    const shown = minimapBox(frame, visibleBox(view, size))
    expect(shown.x + shown.width / 2).toBeCloseTo(at.x, 9)
    expect(shown.y + shown.height / 2).toBeCloseTo(at.y, 9)
  })

  it('draws an empty diagram without dividing by nothing', () => {
    const frame = minimapFrame(box(0, 0, 0, 0))
    expect(Number.isFinite(frame.scale)).toBe(true)
    expect(Number.isFinite(frame.x) && Number.isFinite(frame.y)).toBe(true)
  })
})
