// Handoff 103, the session side of the Flows section (spec 60 §Flows
// navigation, layout and layer names; ADR-0011 decisions 11–16): the focus
// chosen from the whole snapshot, the view (pan, zoom, Fit), the gaps, the
// dropped positions of dragged nodes, the Motion choice, `Open in Flows`, and
// what a world reload keeps. All of it is client state: none of it is a
// command, and none of it sends a request. The rules are written out from
// the spec text. The ids below are fixture data of an invented world.
//
// The invented world (`makeSnapshot`): `v_issuer` owns `p_card`, `pop_a`
// holds `p_card`, `MAL_X` absorbs from `pop_a`; `v_scheme` owns `p_scheme`
// and is joined to nothing else. From the first vendor (`v_issuer`) hop 0 is
// the vendor and its card, hop 1 adds the Pop, hop 2 adds `MAL`, and a higher
// count adds nothing.

import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { nodeKey } from '../flows'
import { prefersReducedMotion } from './session'
import type { Session } from './session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, settle } from '../test/harness'
import type { MockServer } from '../test/harness'
import type { FlowNodeRef, FlowsUi, FocusTarget, SectionId, Snapshot } from '../types'

const DEFAULT_LAYERS = { money: true, settlement: true, population: false, messages: false }
const VENDOR: FlowNodeRef = { kind: 'vendor', id: 'v_scheme' }
const ISSUER: FlowNodeRef = { kind: 'vendor', id: 'v_issuer' }
const PRODUCT: FlowNodeRef = { kind: 'product', id: 'p_scheme' }
const CARD: FlowNodeRef = { kind: 'product', id: 'p_card' }
const POP: FlowNodeRef = { kind: 'pop', id: 'pop_a' }
const MAL: FlowNodeRef = { kind: 'mal', id: 'MAL_X' }
const NODES: FlowNodeRef[] = [VENDOR, PRODUCT, POP, MAL]
const key = (node: FlowNodeRef) => nodeKey(node.kind, node.id)

const FOCUS_TARGETS: FocusTarget[] = [
  'obligations',
  'pipeline',
  'books-movements',
  'books-ledgers',
  'accounts-movements',
  'accounts-balances',
  'world-agents',
  'world-pops',
  'flows',
]

/** The pending focus request, taken: at most one target answers. */
function takeFocus(session: Session): FocusTarget | null {
  const taken = FOCUS_TARGETS.filter((target) => session.consumeFocus(target))
  expect(taken.length).toBeLessThanOrEqual(1)
  return taken[0] ?? null
}

const notices = (session: Session): string[] =>
  session
    .getState()
    .logs.logs.filter((entry) => entry.event === null)
    .map((entry) => entry.text)

/** A listener that counts its calls. */
function counter(session: Session): { count: () => number; stop: () => void } {
  let n = 0
  const stop = session.subscribe(() => {
    n += 1
  })
  return { count: () => n, stop }
}

function world(): MockServer {
  return createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 0 }) })
}

/** Connected and settled, with a listener that is told at once only by the
 *  operator's own actions (the stream's notification is far away). */
async function live(server: MockServer = world()) {
  const { session, es } = await connect(server, { notifyDelayMs: 60_000 })
  await settle()
  return { server, session, es, calls: server.calls.length, streams: MockEventSource.instances.length }
}

/** The canvas has measured itself and answered the fit. */
function fitted(session: Session, view = { x: 12, y: -30, zoom: 0.8 }): FlowsUi {
  session.setFlowView(view)
  const flows = session.getState().flows
  expect(flows.fitPending).toBe(false)
  return flows
}

/** A snapshot of the next world: generation 1, tick 0, nothing emitted. */
function nextWorld(overrides: Partial<Snapshot> = {}): Snapshot {
  return makeSnapshot({ world_generation: 1, tick_id: 0, last_event_seq: 0, obligations: [], ...overrides })
}

const restarted = (snapshot: Snapshot) => ({ event: 'world_restarted', data: { world_generation: 1, snapshot }, seq: 1 })

beforeEach(() => MockEventSource.reset())

// ---------------------------------------------------------------- defaults

describe('Flows state: what handoff 103 added (spec 60 §Flows navigation, layout and layer names)', () => {
  it('starts with the gaps 48 and 160, Motion on, nothing dropped, and a view that is still to be fitted', async () => {
    const idle = newSession(world())
    const start = idle.getState().flows
    expect(start.gaps).toEqual({ node: 48, layer: 160 })
    expect(start.motion).toBe(true)
    expect(start.dragged).toEqual({})
    expect(start.view).toEqual({ x: 0, y: 0, zoom: 1 })
    // The first frame is fitted once the canvas can measure itself.
    expect(start.fitPending).toBe(true)

    const { session } = await live()
    expect(session.getState().flows).toEqual(start)
    session.stop()
  })

  it('two sessions do not share the gaps, the view or the dropped positions', async () => {
    const a = await live()
    const b = await live()
    a.session.setFlowGap('node', 100)
    a.session.setFlowView({ x: 5, y: 6, zoom: 2 })
    a.session.setFlowNodePosition(key(CARD), { x: 1, y: 2 })
    a.session.setFlowMotion(false)
    const untouched = b.session.getState().flows
    expect(untouched.gaps).toEqual({ node: 48, layer: 160 })
    expect(untouched.view).toEqual({ x: 0, y: 0, zoom: 1 })
    expect(untouched.dragged).toEqual({})
    expect(untouched.motion).toBe(true)
    a.session.stop()
    b.session.stop()
  })
})

// ---------------------------------------------------------------- the focus

describe('setFlowFocus: choosing a focus fits the view (spec 60 §Focus and §Canvas, criteria 1 and 2)', () => {
  for (const node of NODES) {
    it(`a ${node.kind} that is not on screen becomes the focus, and the view is to be fitted`, async () => {
      const { session, server, calls } = await live()
      session.setFlowHops(0)
      const before = fitted(session)
      const told = counter(session)
      session.setFlowFocus(node)
      const flows = session.getState().flows
      expect(flows.focus).toEqual(node)
      expect(flows.fitPending).toBe(true)
      expect(told.count()).toBe(1)
      // Redrawn at the current hop count; everything else is the operator's.
      expect(flows.hops).toBe(0)
      expect(flows.view).toBe(before.view)
      expect(flows.gaps).toBe(before.gaps)
      expect(flows.layers).toBe(before.layers)
      expect(flows.motion).toBe(before.motion)
      await settle()
      expect(server.calls).toHaveLength(calls)
      told.stop()
      session.stop()
    })
  }

  it('choosing the node that is already the focus fits the view again, once', async () => {
    const { session } = await live()
    session.setFlowFocus(POP)
    const stored = session.getState().flows.focus
    fitted(session)
    const told = counter(session)
    session.setFlowFocus({ kind: 'pop', id: 'pop_a' })
    expect(told.count()).toBe(1)
    expect(session.getState().flows.fitPending).toBe(true)
    // The focus itself did not change.
    expect(session.getState().flows.focus).toBe(stored)
    // While that fit is pending, choosing it again changes nothing.
    const state = session.getState()
    session.setFlowFocus(POP)
    expect(told.count()).toBe(1)
    expect(session.getState()).toBe(state)
    told.stop()
    session.stop()
  })

  it('choosing the first vendor the page opened on stores it as the focus', async () => {
    const { session, es } = await live()
    expect(session.getState().flows.focus).toBeNull()
    fitted(session)
    session.setFlowFocus(ISSUER)
    expect(session.getState().flows.focus).toEqual(ISSUER)
    expect(session.getState().flows.fitPending).toBe(true)
    // It is the operator's choice now: a reload whose first vendor is another
    // one keeps it.
    const snap = nextWorld()
    snap.vendors = { v_scheme: snap.vendors?.v_scheme ?? {}, v_issuer: snap.vendors?.v_issuer ?? {} }
    es.emit(restarted(snap))
    await settle()
    expect(Object.keys(session.getState().snapshot?.vendors ?? {})[0]).toBe('v_scheme')
    expect(session.getState().flows.focus).toEqual(ISSUER)
    session.stop()
  })

  it('a node the snapshot does not carry changes nothing and asks for no fit', async () => {
    const { session } = await live()
    session.setFlowFocus(POP)
    const before = fitted(session)
    const told = counter(session)
    session.setFlowFocus({ kind: 'product', id: 'p_ghost' })
    session.setFlowFocus({ kind: 'vendor', id: 'p_card' })
    session.setFlowFocus({ kind: 'pop', id: 'MAL_X' })
    session.setFlowFocus({ kind: 'mal', id: '' })
    session.setFlowFocus({ kind: 'vendor', id: 'constructor' })
    expect(session.getState().flows).toBe(before)
    expect(told.count()).toBe(0)
    told.stop()
    session.stop()
  })
})

// ---------------------------------------------------------------- the hop count

describe('setFlowHops: a change that adds a node fits the view (spec 60 §Canvas)', () => {
  it('a higher count that adds a node asks for a fit; pan and zoom are the canvas answer', async () => {
    const { session } = await live()
    const before = fitted(session)
    // Hop 2 adds `MAL`.
    session.setFlowHops(2)
    const flows = session.getState().flows
    expect(flows.hops).toBe(2)
    expect(flows.fitPending).toBe(true)
    expect(flows.view).toBe(before.view)
    session.stop()
  })

  it('a higher count that adds no node keeps the pan and the zoom', async () => {
    const { session } = await live()
    session.setFlowHops(2)
    const before = fitted(session)
    // The neighborhood is complete at 2.
    for (const hops of [3, 8]) {
      session.setFlowHops(hops)
      expect(session.getState().flows.hops).toBe(hops)
      expect(session.getState().flows.fitPending).toBe(false)
      expect(session.getState().flows.view).toBe(before.view)
    }
    session.stop()
  })

  it('a lower count keeps the pan and the zoom', async () => {
    const { session } = await live()
    session.setFlowHops(2)
    const before = fitted(session)
    for (const hops of [1, 0]) {
      session.setFlowHops(hops)
      expect(session.getState().flows.fitPending).toBe(false)
      expect(session.getState().flows.view).toBe(before.view)
    }
    session.stop()
  })

  it('judges by the nodes shown, not by the number: a focus joined to nothing more is never fitted by a hop change', async () => {
    const { session } = await live()
    session.setFlowFocus(VENDOR)
    fitted(session)
    for (const hops of [0, 1, 5, 8, 2]) {
      session.setFlowHops(hops)
      expect(session.getState().flows.fitPending).toBe(false)
    }
    session.stop()
  })

  it('each step that adds a node asks, and only those', async () => {
    const { session } = await live()
    session.setFlowFocus(MAL)
    session.setFlowHops(0)
    // From `MAL`: hop 1 adds the Pop, hop 2 the card, hop 3 the issuer, then nothing.
    const asked: boolean[] = []
    for (const hops of [1, 2, 3, 4, 5]) {
      fitted(session)
      session.setFlowHops(hops)
      asked.push(session.getState().flows.fitPending)
    }
    expect(asked).toEqual([true, true, true, false, false])
    session.stop()
  })

  it('a fit that is already pending stays pending through a change that adds nothing', async () => {
    const { session } = await live()
    session.setFlowHops(2)
    expect(session.getState().flows.fitPending).toBe(true)
    session.setFlowHops(1)
    expect(session.getState().flows.fitPending).toBe(true)
    session.stop()
  })
})

// ---------------------------------------------------------------- the gaps

describe('setFlowGap: Node gap and Layer gap (spec 60 §Spacing and layout, criterion 5)', () => {
  it('accepts 16 through 320 for each gap, and redraws at once', async () => {
    const { session, server, calls } = await live()
    const told = counter(session)
    let expected = 0
    for (const which of ['node', 'layer'] as const) {
      for (const value of [16, 17, 100, 319, 320]) {
        session.setFlowGap(which, value)
        expect(session.getState().flows.gaps[which]).toBe(value)
        expected += 1
        // Told in the same call: the canvas redraws without waiting.
        expect(told.count()).toBe(expected)
      }
    }
    expect(session.getState().flows.gaps).toEqual({ node: 320, layer: 320 })
    await settle()
    expect(server.calls).toHaveLength(calls)
    told.stop()
    session.stop()
  })

  it('changes the one gap and keeps the other, the view, the dropped positions and everything else', async () => {
    const { session } = await live()
    session.setFlowFocus(POP)
    session.setFlowNodePosition(key(CARD), { x: 40, y: 50 })
    const before = fitted(session)
    session.setFlowGap('node', 64)
    let flows = session.getState().flows
    expect(flows).toEqual({ ...before, gaps: { node: 64, layer: 160 } })
    expect(flows.view).toBe(before.view)
    expect(flows.dragged).toBe(before.dragged)
    session.setFlowGap('layer', 200)
    flows = session.getState().flows
    expect(flows).toEqual({ ...before, gaps: { node: 64, layer: 200 } })
    // A gap change is no reason to fit.
    expect(flows.fitPending).toBe(false)
    session.stop()
  })

  it('a value outside 16 through 320 takes the nearer bound, and a fraction is cut off', async () => {
    const { session } = await live()
    for (const [given, held] of [
      [15, 16],
      [0, 16],
      [-200, 16],
      [321, 320],
      [5000, 320],
      [Infinity, 320],
      [-Infinity, 16],
      [48.9, 48],
      [199.5, 199],
    ]) {
      session.setFlowGap('node', 100)
      session.setFlowGap('node', given)
      expect(session.getState().flows.gaps.node).toBe(held)
      session.setFlowGap('layer', 100)
      session.setFlowGap('layer', given)
      expect(session.getState().flows.gaps.layer).toBe(held)
    }
    session.stop()
  })

  it('a value that is no number changes nothing, and nobody is told', async () => {
    const { session } = await live()
    session.setFlowGap('node', 90)
    const state = session.getState()
    const told = counter(session)
    for (const nothing of [NaN, undefined, null, '', '120', {}, [], true]) {
      session.setFlowGap('node', nothing as number)
      session.setFlowGap('layer', nothing as number)
    }
    expect(session.getState()).toBe(state)
    expect(told.count()).toBe(0)
    told.stop()
    session.stop()
  })

  it('the value it already has is a no-op, also when it is reached by clamping', async () => {
    const { session } = await live()
    session.setFlowGap('node', 16)
    const state = session.getState()
    const told = counter(session)
    session.setFlowGap('node', 16)
    session.setFlowGap('node', 3)
    session.setFlowGap('node', 16.9)
    session.setFlowGap('layer', 160)
    expect(session.getState()).toBe(state)
    expect(told.count()).toBe(0)
    told.stop()
    session.stop()
  })

  it('a state handed out is not changed by a later gap', async () => {
    const { session } = await live()
    const before = session.getState().flows
    session.setFlowGap('node', 200)
    session.setFlowGap('layer', 20)
    expect(before.gaps).toEqual({ node: 48, layer: 160 })
    session.stop()
  })

  it('works with no snapshot and with no stream', async () => {
    const idle = newSession(world())
    idle.setFlowGap('layer', 80)
    expect(idle.getState().flows.gaps).toEqual({ node: 48, layer: 80 })

    const { session, server } = await live()
    session.exit()
    const calls = server.calls.length
    session.setFlowGap('node', 32)
    expect(session.getState().flows.gaps.node).toBe(32)
    expect(server.calls).toHaveLength(calls)
  })
})

// ---------------------------------------------------------------- motion

describe('setFlowMotion: the Motion toggle (spec 60 §Motion, criterion 7)', () => {
  it('turns the traveling mark off and on; the value it already has is a no-op', async () => {
    const { session, server, calls } = await live()
    const before = session.getState().flows
    const told = counter(session)
    session.setFlowMotion(true)
    expect(told.count()).toBe(0)
    session.setFlowMotion(false)
    expect(told.count()).toBe(1)
    expect(session.getState().flows).toEqual({ ...before, motion: false })
    session.setFlowMotion(false)
    expect(told.count()).toBe(1)
    session.setFlowMotion(true)
    expect(told.count()).toBe(2)
    expect(session.getState().flows).toEqual(before)
    await settle()
    expect(server.calls).toHaveLength(calls)
    told.stop()
    session.stop()
  })

  it('takes a switch only: anything else changes nothing', async () => {
    const { session } = await live()
    const state = session.getState()
    for (const nothing of [0, 1, 'off', null, undefined, {}]) session.setFlowMotion(nothing as boolean)
    expect(session.getState()).toBe(state)
    session.stop()
  })

  it('is apart from the layers: a layer toggle does not change it, and it changes no layer', async () => {
    const { session } = await live()
    session.setFlowMotion(false)
    session.setFlowLayer('money', false)
    session.setFlowLayer('population', true)
    expect(session.getState().flows.motion).toBe(false)
    session.setFlowMotion(true)
    expect(session.getState().flows.layers).toEqual({ ...DEFAULT_LAYERS, money: false, population: true })
    session.stop()
  })
})

describe('prefersReducedMotion: reduced motion starts the toggle off (spec 60 §Motion)', () => {
  const holder = window as unknown as { matchMedia?: unknown }
  const had = Object.prototype.hasOwnProperty.call(holder, 'matchMedia')
  const original = holder.matchMedia

  function setMatchMedia(value: unknown): void {
    Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value })
  }

  afterEach(() => {
    if (had) setMatchMedia(original)
    else delete holder.matchMedia
  })

  /** A `matchMedia` that answers `matches` and records what it was asked. */
  function media(matches: unknown) {
    const asked: string[] = []
    setMatchMedia((query: string) => {
      asked.push(query)
      return { matches, media: query }
    })
    return asked
  }

  it('asks the browser for `(prefers-reduced-motion: reduce)`', () => {
    const asked = media(true)
    expect(prefersReducedMotion()).toBe(true)
    expect(asked).toEqual(['(prefers-reduced-motion: reduce)'])
  })

  it('when the browser asks for reduced motion the toggle starts off', async () => {
    media(true)
    expect(newSession(world()).getState().flows.motion).toBe(false)
    const { session } = await live()
    expect(session.getState().flows.motion).toBe(false)
    session.stop()
  })

  it('when it does not, the toggle starts on', async () => {
    media(false)
    expect(prefersReducedMotion()).toBe(false)
    expect(newSession(world()).getState().flows.motion).toBe(true)
  })

  it('where the browser cannot be asked, the toggle starts on', () => {
    // No `matchMedia` at all.
    setMatchMedia(undefined)
    expect(prefersReducedMotion()).toBe(false)
    expect(newSession(world()).getState().flows.motion).toBe(true)
    delete holder.matchMedia
    expect(prefersReducedMotion()).toBe(false)
    // One that is no function, and one that throws.
    setMatchMedia('yes')
    expect(prefersReducedMotion()).toBe(false)
    setMatchMedia(() => {
      throw new Error('not supported')
    })
    expect(prefersReducedMotion()).toBe(false)
    expect(newSession(world()).getState().flows.motion).toBe(true)
    // One that answers nothing, or something that is no yes.
    setMatchMedia(() => null)
    expect(prefersReducedMotion()).toBe(false)
    for (const odd of ['true', 1, undefined, {}]) {
      media(odd)
      expect(prefersReducedMotion()).toBe(false)
    }
  })

  it('it only starts the toggle: the operator turns Motion on, and it stays on', async () => {
    const asked = media(true)
    const { session, es } = await live()
    expect(session.getState().flows.motion).toBe(false)
    const askedAtStart = asked.length
    session.setFlowMotion(true)
    expect(session.getState().flows.motion).toBe(true)
    // Through a new tick, leaving and returning, and a world reload.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 1 }), seq: 2 })
    await settle()
    session.setSection('world')
    session.setSection('flows')
    es.emit(restarted(nextWorld()))
    await settle()
    expect(session.getState().resetCount).toBe(1)
    expect(session.getState().flows.motion).toBe(true)
    // The browser was asked when the session was made, and not again.
    expect(asked).toHaveLength(askedAtStart)
    session.stop()
  })

  it('the choice to turn Motion off is kept the same way where the browser asks for nothing', async () => {
    media(false)
    const { session, es } = await live()
    session.setFlowMotion(false)
    es.emit(restarted(nextWorld()))
    await settle()
    expect(session.getState().flows.motion).toBe(false)
    session.stop()
  })
})

// ---------------------------------------------------------------- the view

describe('setFlowView and requestFlowFit: pan, zoom and Fit (spec 60 §Canvas, criterion 3)', () => {
  it('holds the pan and the zoom it is given, and answers a pending fit', async () => {
    const { session, server, calls } = await live()
    expect(session.getState().flows.fitPending).toBe(true)
    const told = counter(session)
    session.setFlowView({ x: -120.5, y: 64, zoom: 0.75 })
    const flows = session.getState().flows
    expect(flows.view).toEqual({ x: -120.5, y: 64, zoom: 0.75 })
    expect(flows.fitPending).toBe(false)
    expect(told.count()).toBe(1)
    await settle()
    expect(server.calls).toHaveLength(calls)
    told.stop()
    session.stop()
  })

  it('keeps the zoom between 0.1 and 2.5', async () => {
    const { session } = await live()
    for (const [given, held] of [
      [0.1, 0.1],
      [2.5, 2.5],
      [1.3, 1.3],
      [0.09, 0.1],
      [0, 0.1],
      [-4, 0.1],
      [2.51, 2.5],
      [40, 2.5],
    ]) {
      session.setFlowView({ x: 1, y: 2, zoom: given })
      expect(session.getState().flows.view).toEqual({ x: 1, y: 2, zoom: held })
    }
    session.stop()
  })

  it('a view that is no set of numbers changes nothing, and a pending fit stays pending', async () => {
    const { session } = await live()
    const state = session.getState()
    const told = counter(session)
    for (const bad of [
      { x: NaN, y: 0, zoom: 1 },
      { x: 0, y: Infinity, zoom: 1 },
      { x: 0, y: 0, zoom: NaN },
      { x: 0, y: 0, zoom: Infinity },
      { x: '3', y: 0, zoom: 1 },
      { x: 0, y: 0 },
      {},
    ]) {
      session.setFlowView(bad as never)
    }
    expect(session.getState()).toBe(state)
    expect(state.flows.fitPending).toBe(true)
    expect(told.count()).toBe(0)
    told.stop()
    session.stop()
  })

  it('the view it already has is a no-op, unless a fit was pending', async () => {
    const { session } = await live()
    session.setFlowView({ x: 3, y: 4, zoom: 2 })
    const state = session.getState()
    const told = counter(session)
    session.setFlowView({ x: 3, y: 4, zoom: 2 })
    // Also when it is reached by clamping.
    session.setFlowView({ x: 3, y: 4, zoom: 2 })
    expect(session.getState()).toBe(state)
    expect(told.count()).toBe(0)
    // The fit of a diagram that already fills the view answers with the same
    // view: the fit is done.
    session.requestFlowFit()
    expect(told.count()).toBe(1)
    session.setFlowView({ x: 3, y: 4, zoom: 2 })
    expect(told.count()).toBe(2)
    expect(session.getState().flows.fitPending).toBe(false)
    told.stop()
    session.stop()
  })

  it('holds a copy: the caller changing its object changes nothing', async () => {
    const { session } = await live()
    const mine = { x: 1, y: 2, zoom: 1.5 }
    session.setFlowView(mine)
    mine.x = 999
    mine.zoom = 0.2
    expect(session.getState().flows.view).toEqual({ x: 1, y: 2, zoom: 1.5 })
    session.stop()
  })

  it('Fit: requestFlowFit asks the canvas, keeps the view until it answers, and asks once', async () => {
    const { session, server, calls } = await live()
    const before = fitted(session)
    const told = counter(session)
    session.requestFlowFit()
    expect(told.count()).toBe(1)
    expect(session.getState().flows).toEqual({ ...before, fitPending: true })
    expect(session.getState().flows.view).toBe(before.view)
    const state = session.getState()
    session.requestFlowFit()
    expect(told.count()).toBe(1)
    expect(session.getState()).toBe(state)
    await settle()
    expect(server.calls).toHaveLength(calls)
    told.stop()
    session.stop()
  })

  it('a layer change, a gap change, a Motion change and Reset layout keep the pan and the zoom', async () => {
    const { session } = await live()
    session.setFlowNodePosition(key(CARD), { x: 9, y: 9 })
    const before = fitted(session)
    session.setFlowLayer('messages', true)
    session.setFlowLayer('money', false)
    session.setFlowGap('node', 20)
    session.setFlowMotion(false)
    session.resetFlowLayout()
    const flows = session.getState().flows
    expect(flows.view).toBe(before.view)
    expect(flows.fitPending).toBe(false)
    session.stop()
  })

  it('a new tick keeps the pan and the zoom', async () => {
    const { session, es } = await live()
    const before = fitted(session)
    for (let tick = 6; tick <= 8; tick++) {
      es.emit({ event: 'tick_committed', data: { tick_id: tick }, seq: tick })
      es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: tick, last_event_seq: tick }), seq: tick + 100 })
      await settle()
      expect(session.getState().tickId).toBe(tick)
      expect(session.getState().flows).toBe(before)
    }
    session.stop()
  })
})

// ---------------------------------------------------------------- dragged nodes

describe('setFlowNodePosition: a dragged node (spec 60 §Canvas, criterion 4)', () => {
  it('keeps where a shown node was dropped, by node key', async () => {
    const { session, server, calls } = await live()
    const before = fitted(session)
    const told = counter(session)
    session.setFlowNodePosition(key(CARD), { x: 410.5, y: -77 })
    expect(told.count()).toBe(1)
    expect(session.getState().flows).toEqual({ ...before, dragged: { [key(CARD)]: { x: 410.5, y: -77 } } })
    session.setFlowNodePosition(key(POP), { x: 0, y: 0 })
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 410.5, y: -77 }, [key(POP)]: { x: 0, y: 0 } })
    // Dragging it again moves it.
    session.setFlowNodePosition(key(CARD), { x: 1, y: 2 })
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 1, y: 2 }, [key(POP)]: { x: 0, y: 0 } })
    // A drag is no reason to fit, and moves the view nowhere.
    expect(session.getState().flows.fitPending).toBe(false)
    expect(session.getState().flows.view).toBe(before.view)
    await settle()
    expect(server.calls).toHaveLength(calls)
    told.stop()
    session.stop()
  })

  it('the same place again is a no-op', async () => {
    const { session } = await live()
    session.setFlowNodePosition(key(CARD), { x: 5, y: 6 })
    const state = session.getState()
    const told = counter(session)
    session.setFlowNodePosition(key(CARD), { x: 5, y: 6 })
    expect(session.getState()).toBe(state)
    expect(told.count()).toBe(0)
    told.stop()
    session.stop()
  })

  it('holds a copy: the caller changing its object changes nothing', async () => {
    const { session } = await live()
    const mine = { x: 5, y: 6 }
    session.setFlowNodePosition(key(CARD), mine)
    mine.x = 777
    expect(session.getState().flows.dragged[key(CARD)]).toEqual({ x: 5, y: 6 })
    // And a state handed out is not changed by a later drag.
    const before = session.getState().flows.dragged
    session.setFlowNodePosition(key(CARD), { x: 8, y: 9 })
    expect(before).toEqual({ [key(CARD)]: { x: 5, y: 6 } })
    session.stop()
  })

  it('only a node that is shown can be placed', async () => {
    const { session } = await live()
    const state = session.getState()
    const told = counter(session)
    // At hop 1 from the first vendor: `MAL` is two hops away, the scheme and
    // its product are joined to nothing shown.
    session.setFlowNodePosition(key(MAL), { x: 1, y: 1 })
    session.setFlowNodePosition(key(VENDOR), { x: 1, y: 1 })
    session.setFlowNodePosition(key(PRODUCT), { x: 1, y: 1 })
    // No node at all: an unknown id, a bare id, a key every object has.
    session.setFlowNodePosition('product:p_ghost', { x: 1, y: 1 })
    session.setFlowNodePosition('p_card', { x: 1, y: 1 })
    session.setFlowNodePosition('constructor', { x: 1, y: 1 })
    session.setFlowNodePosition('__proto__', { x: 1, y: 1 })
    session.setFlowNodePosition('', { x: 1, y: 1 })
    expect(session.getState()).toBe(state)
    expect(told.count()).toBe(0)
    // Once it is shown it can be placed.
    session.setFlowHops(2)
    session.setFlowNodePosition(key(MAL), { x: 1, y: 1 })
    expect(session.getState().flows.dragged).toEqual({ [key(MAL)]: { x: 1, y: 1 } })
    told.stop()
    session.stop()
  })

  it('a place that is no pair of numbers is not taken', async () => {
    const { session } = await live()
    session.setFlowNodePosition(key(CARD), { x: 5, y: 6 })
    const state = session.getState()
    for (const bad of [{ x: NaN, y: 0 }, { x: 0, y: Infinity }, { x: '4', y: 0 }, { x: 1 }, {}]) {
      session.setFlowNodePosition(key(CARD), bad as never)
      session.setFlowNodePosition(key(POP), bad as never)
    }
    expect(session.getState()).toBe(state)
    session.stop()
  })

  it('with no snapshot there is no node to place', () => {
    const idle = newSession(world())
    idle.setFlowNodePosition(key(CARD), { x: 1, y: 1 })
    expect(idle.getState().flows.dragged).toEqual({})
  })

  it('a later tick leaves a dropped node where it was dropped', async () => {
    const { session, es } = await live()
    session.setFlowNodePosition(key(CARD), { x: 300, y: 40 })
    session.setFlowNodePosition(key(POP), { x: -80, y: 900 })
    const before = fitted(session)
    for (let tick = 6; tick <= 9; tick++) {
      // Another figure in every stock: the tick moved money.
      const snap = makeSnapshot({ tick_id: tick, last_event_seq: tick })
      for (const row of snap.containers ?? []) row.current_balance = (row.current_balance as number) + tick
      es.emit({ event: 'value_transfer_event', data: { tick_id: tick, transfer_id: `t${tick}`, status: 'executed' }, seq: tick * 10 })
      es.emit({ event: 'tick_committed', data: { tick_id: tick }, seq: tick * 10 + 1 })
      es.emit({ event: 'state_snapshot', data: snap, seq: tick * 10 + 2 })
      await settle()
      expect(session.getState().tickId).toBe(tick)
      expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 300, y: 40 }, [key(POP)]: { x: -80, y: 900 } })
      // Nothing of the Flows state changed at all.
      expect(session.getState().flows).toBe(before)
    }
    session.stop()
  })

  it('works with no stream: the last frame can still be rearranged after Exit', async () => {
    const { session, server } = await live()
    session.exit()
    const calls = server.calls.length
    session.setFlowNodePosition(key(CARD), { x: 2, y: 3 })
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 2, y: 3 } })
    session.resetFlowLayout()
    expect(session.getState().flows.dragged).toEqual({})
    expect(server.calls).toHaveLength(calls)
  })
})

describe('a dropped position is kept while its node is shown (spec 60 §Canvas and §Spacing and layout)', () => {
  /** The card, the Pop and `MAL` dropped, at hop 2 from the issuer. */
  async function dropped() {
    const ctx = await live()
    ctx.session.setFlowFocus(ISSUER)
    ctx.session.setFlowHops(2)
    ctx.session.setFlowNodePosition(key(CARD), { x: 10, y: 11 })
    ctx.session.setFlowNodePosition(key(POP), { x: 20, y: 21 })
    ctx.session.setFlowNodePosition(key(MAL), { x: 30, y: 31 })
    fitted(ctx.session)
    return ctx
  }
  const ALL = { [key(CARD)]: { x: 10, y: 11 }, [key(POP)]: { x: 20, y: 21 }, [key(MAL)]: { x: 30, y: 31 } }

  it('a lower hop count drops the positions of the nodes it no longer shows', async () => {
    const { session } = await dropped()
    session.setFlowHops(1)
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 10, y: 11 }, [key(POP)]: { x: 20, y: 21 } })
    session.setFlowHops(0)
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 10, y: 11 } })
    // Shown again, the node is placed by the layout: its drop is gone.
    session.setFlowHops(2)
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 10, y: 11 } })
    session.stop()
  })

  it('a higher hop count keeps every position', async () => {
    const { session } = await dropped()
    const before = session.getState().flows.dragged
    session.setFlowHops(5)
    expect(session.getState().flows.dragged).toBe(before)
    session.stop()
  })

  it('a focus change keeps the positions of the nodes the new neighborhood shows, and drops the others', async () => {
    const { session } = await dropped()
    // From the Pop at hop 2: the card, `MAL` and the issuer are shown.
    session.setFlowFocus(POP)
    expect(session.getState().flows.dragged).toEqual(ALL)
    // From the card at hop 1: the issuer and the Pop; `MAL` is two hops away.
    session.setFlowHops(1)
    session.setFlowFocus(CARD)
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 10, y: 11 }, [key(POP)]: { x: 20, y: 21 } })
    // From the scheme: none of them.
    session.setFlowFocus(VENDOR)
    expect(session.getState().flows.dragged).toEqual({})
    session.setFlowFocus(ISSUER)
    expect(session.getState().flows.dragged).toEqual({})
    session.stop()
  })

  it('Open in Flows drops them the same way', async () => {
    const { session } = await dropped()
    session.setSection('world')
    expect(session.openInFlows(VENDOR)).toBe(true)
    expect(session.getState().flows.dragged).toEqual({})
    session.stop()
  })

  it('a snapshot that no longer carries a dropped node drops its position, and keeps the others', async () => {
    const { session, es } = await dropped()
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 1, mal: null }), seq: 2 })
    await settle()
    expect(session.getState().resetCount).toBe(0)
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 10, y: 11 }, [key(POP)]: { x: 20, y: 21 } })
    // The Pop is gone: nothing but the card is left of the neighborhood.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 7, last_event_seq: 2, mal: null, pops: {} }), seq: 3 })
    await settle()
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 10, y: 11 } })
    session.stop()
  })

  it('a snapshot in which a dropped node is still there and no longer joined drops its position', async () => {
    const { session, es } = await dropped()
    // The Pop holds no instrument any more: it is joined to `MAL` only, and
    // neither is within two hops of the issuer.
    const snap = makeSnapshot({ tick_id: 6, last_event_seq: 1 })
    const pop = snap.pops?.pop_a
    snap.pops = { pop_a: { ...pop, product_links: [] } }
    es.emit({ event: 'state_snapshot', data: snap, seq: 2 })
    await settle()
    expect(session.getState().snapshot?.pops?.pop_a).toBeDefined()
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 10, y: 11 } })
    session.stop()
  })

  it('a snapshot that loses the focus returns to the first vendor and keeps what that neighborhood shows', async () => {
    const { session, es } = await live()
    session.setFlowFocus(POP)
    session.setFlowHops(1)
    session.setFlowNodePosition(key(CARD), { x: 10, y: 11 })
    session.setFlowNodePosition(key(MAL), { x: 30, y: 31 })
    fitted(session)
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 1, pops: {} }), seq: 2 })
    await settle()
    const flows = session.getState().flows
    expect(session.getState().resetCount).toBe(0)
    expect(flows.focus).toBeNull()
    // The card is in the neighborhood of the first vendor; `MAL` is joined to nothing.
    expect(flows.dragged).toEqual({ [key(CARD)]: { x: 10, y: 11 } })
    // The diagram is another neighborhood: it is fitted.
    expect(flows.fitPending).toBe(true)
    session.stop()
  })
})

describe('resetFlowLayout: Reset layout (spec 60 §Spacing and layout, criterion 4)', () => {
  it('clears every dropped position and keeps everything else', async () => {
    const { session, server, calls } = await live()
    session.setFlowFocus(POP)
    session.setFlowGap('node', 70)
    session.setFlowNodePosition(key(CARD), { x: 10, y: 11 })
    session.setFlowNodePosition(key(POP), { x: 20, y: 21 })
    session.setFlowNodePosition(key(MAL), { x: 30, y: 31 })
    const before = fitted(session)
    expect(Object.keys(before.dragged)).toHaveLength(3)
    const told = counter(session)
    session.resetFlowLayout()
    expect(told.count()).toBe(1)
    expect(session.getState().flows).toEqual({ ...before, dragged: {} })
    // The pan and the zoom stay: every node is placed again where it is drawn.
    expect(session.getState().flows.view).toBe(before.view)
    await settle()
    expect(server.calls).toHaveLength(calls)
    told.stop()
    session.stop()
  })

  it('with nothing dropped it is a no-op', async () => {
    const { session } = await live()
    const state = session.getState()
    const told = counter(session)
    session.resetFlowLayout()
    expect(session.getState()).toBe(state)
    expect(told.count()).toBe(0)
    told.stop()
    session.stop()
  })

  it('a state handed out is not changed by it, and a node can be dropped again after', async () => {
    const { session } = await live()
    session.setFlowNodePosition(key(CARD), { x: 10, y: 11 })
    const before = session.getState().flows
    session.resetFlowLayout()
    expect(before.dragged).toEqual({ [key(CARD)]: { x: 10, y: 11 } })
    session.setFlowNodePosition(key(CARD), { x: 1, y: 1 })
    expect(session.getState().flows.dragged).toEqual({ [key(CARD)]: { x: 1, y: 1 } })
    session.stop()
  })
})

// ---------------------------------------------------------------- leaving and returning

describe('leaving Flows and returning (spec 60 §Canvas)', () => {
  it('keeps the pan, the zoom, the gaps, the Motion choice and the dropped positions', async () => {
    const { session, server, calls } = await live()
    session.setSection('flows')
    session.setFlowFocus(POP)
    session.setFlowHops(2)
    session.setFlowGap('node', 90)
    session.setFlowGap('layer', 240)
    session.setFlowMotion(false)
    session.setFlowNodePosition(key(CARD), { x: 10, y: 11 })
    session.setFlowNodePosition(key(MAL), { x: 30, y: 31 })
    const flows = fitted(session, { x: -400, y: 250, zoom: 1.75 })
    for (const section of ['world', 'accounts', 'books', 'pipeline', 'obligations', 'messages', 'logs'] as SectionId[]) {
      session.setSection(section)
      expect(session.getState().flows).toBe(flows)
    }
    session.setSubtab('accounts', 'movements')
    session.setSubtab('world', 'pops')
    session.setSection('flows')
    expect(session.getState().ui.section).toBe('flows')
    expect(session.getState().flows).toBe(flows)
    expect(flows).toEqual({
      focus: POP,
      hops: 2,
      layers: DEFAULT_LAYERS,
      gaps: { node: 90, layer: 240 },
      motion: false,
      dragged: { [key(CARD)]: { x: 10, y: 11 }, [key(MAL)]: { x: 30, y: 31 } },
      view: { x: -400, y: 250, zoom: 1.75 },
      fitPending: false,
    })
    await settle()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a flow that opens its list, and the key back to Flows, keep them too', async () => {
    const { session } = await live()
    session.setSection('flows')
    session.setFlowNodePosition(key(CARD), { x: 10, y: 11 })
    const flows = fitted(session)
    session.openFlow('money', 5)
    expect(session.getState().ui.section).toBe('accounts')
    session.openFlow('settlement', 5)
    session.openFlow('messages', 5, { intentId: 'Spend' })
    expect(session.getState().ui.section).toBe('pipeline')
    session.setSection('flows')
    expect(session.getState().flows).toBe(flows)
    session.stop()
  })
})

// ---------------------------------------------------------------- Open in Flows

describe('openInFlows: Open in Flows (spec 60 §Open in Flows, criterion 8)', () => {
  for (const node of [...NODES, ISSUER, CARD]) {
    it(`opens Flows with a ${node.kind} (${node.id}) as the focus and fits the view`, async () => {
      const { session, server, calls, streams } = await live()
      session.setSection('accounts')
      session.setSubtab('accounts', 'balances')
      const before = fitted(session)
      const told = counter(session)
      expect(session.openInFlows(node)).toBe(true)
      const st = session.getState()
      expect(st.ui.section).toBe('flows')
      expect(st.flows.focus).toEqual(node)
      expect(st.flows.fitPending).toBe(true)
      // Told at once.
      expect(told.count()).toBeGreaterThan(0)
      // Flows had not been opened: the hop count is the default.
      expect(st.flows.hops).toBe(1)
      expect(st.flows).toEqual({ ...before, focus: node, fitPending: true })
      // Keyboard focus is asked to move into Flows, once.
      expect(takeFocus(session)).toBe('flows')
      expect(takeFocus(session)).toBeNull()
      expect(st.linkNotice).toBeNull()
      // The sub-tab the operator left is as they left it.
      expect(st.ui.subtab.accounts).toBe('balances')
      await settle()
      expect(server.calls).toHaveLength(calls)
      expect(MockEventSource.instances).toHaveLength(streams)
      told.stop()
      session.stop()
    })
  }

  it('keeps the hop count when Flows has been opened and the operator set one', async () => {
    const { session } = await live()
    session.setSection('flows')
    session.setFlowHops(4)
    session.setFlowLayer('messages', true)
    session.setFlowGap('layer', 300)
    session.setFlowMotion(false)
    session.setSection('world')
    const before = fitted(session)
    expect(session.openInFlows(POP)).toBe(true)
    const flows = session.getState().flows
    expect(flows.hops).toBe(4)
    // The layers, the gaps and the Motion choice are the operator's too.
    expect(flows).toEqual({ ...before, focus: POP, fitPending: true })
    session.stop()
  })

  it('the node that is already the focus: Flows opens and the view is fitted again', async () => {
    const { session } = await live()
    session.setFlowFocus(POP)
    const stored = session.getState().flows.focus
    fitted(session)
    session.setSection('books')
    expect(session.openInFlows(POP)).toBe(true)
    const st = session.getState()
    expect(st.ui.section).toBe('flows')
    expect(st.flows.focus).toBe(stored)
    expect(st.flows.fitPending).toBe(true)
    expect(takeFocus(session)).toBe('flows')
    session.stop()
  })

  it('from Flows itself it changes the focus and stays', async () => {
    const { session } = await live()
    session.setSection('flows')
    fitted(session)
    expect(session.openInFlows(MAL)).toBe(true)
    expect(session.getState().ui.section).toBe('flows')
    expect(session.getState().flows.focus).toEqual(MAL)
    expect(session.getState().flows.fitPending).toBe(true)
    expect(takeFocus(session)).toBe('flows')
    session.stop()
  })

  it('holds a copy of the node it is given', async () => {
    const { session } = await live()
    const mine: FlowNodeRef = { kind: 'pop', id: 'pop_a' }
    session.openInFlows(mine)
    mine.id = 'p_ghost'
    expect(session.getState().flows.focus).toEqual(POP)
    session.stop()
  })

  it('an id the snapshot does not carry leaves the operator where they are and says so', async () => {
    const { session, server, calls } = await live()
    session.setSection('books')
    session.setSubtab('books', 'ledgers')
    session.setFlowFocus(POP)
    const before = fitted(session)
    const ui = session.getState().ui
    const told = counter(session)
    expect(session.openInFlows({ kind: 'product', id: 'p_ghost' })).toBe(false)
    const st = session.getState()
    expect(st.ui).toBe(ui)
    expect(st.flows).toBe(before)
    expect(st.linkNotice).toBe('p_ghost is not in the snapshot: no party or product has that id.')
    // The sentence is also a line of the Logs section.
    expect(notices(session)).toContain(st.linkNotice)
    expect(told.count()).toBeGreaterThan(0)
    // Keyboard focus is not asked to move.
    expect(takeFocus(session)).toBeNull()
    await settle()
    expect(server.calls).toHaveLength(calls)
    told.stop()
    session.stop()
  })

  it('a known id under a kind it does not have is not in the snapshot either', async () => {
    const { session } = await live()
    session.setSection('world')
    const before = fitted(session)
    for (const wrong of [
      { kind: 'vendor', id: 'p_card' },
      { kind: 'product', id: 'v_issuer' },
      { kind: 'pop', id: 'MAL_X' },
      { kind: 'mal', id: 'pop_a' },
      { kind: 'mal', id: '' },
      { kind: 'vendor', id: 'constructor' },
      { kind: 'product', id: '__proto__' },
      { kind: 'pop', id: 'toString' },
    ] as FlowNodeRef[]) {
      expect(session.openInFlows(wrong)).toBe(false)
      expect(session.getState().ui.section).toBe('world')
      expect(session.getState().flows).toBe(before)
      expect(session.getState().linkNotice).toBe(`${wrong.id} is not in the snapshot: no party or product has that id.`)
    }
    session.stop()
  })

  it('with no snapshot nothing is in it', () => {
    const idle = newSession(world())
    const before = idle.getState().flows
    expect(idle.openInFlows(POP)).toBe(false)
    expect(idle.getState().ui.section).toBe('world')
    expect(idle.getState().flows).toBe(before)
    expect(idle.getState().linkNotice).toBe('pop_a is not in the snapshot: no party or product has that id.')
  })

  it('a link that opens Flows clears the notice of a link that led nowhere', async () => {
    const { session } = await live()
    session.openInFlows({ kind: 'pop', id: 'pop_ghost' })
    expect(session.getState().linkNotice).not.toBeNull()
    session.openInFlows(POP)
    expect(session.getState().linkNotice).toBeNull()
    session.stop()
  })

  it('works with no stream: the last frame can be opened in Flows after Exit', async () => {
    const { session, server } = await live()
    session.exit()
    const calls = server.calls.length
    expect(session.openInFlows(POP)).toBe(true)
    expect(session.getState().ui.section).toBe('flows')
    expect(session.getState().flows.focus).toEqual(POP)
    expect(server.calls).toHaveLength(calls)
  })

  it('a focus request nobody took is spent when the operator moves on', async () => {
    const { session } = await live()
    session.openInFlows(POP)
    session.setSection('logs')
    session.setSection('flows')
    expect(takeFocus(session)).toBeNull()
    session.stop()
  })
})

describe('openPartyInFlows, openProductInFlows, openIdInFlows: how an id is read (spec 60 §Open in Flows)', () => {
  /** A world in which ids are shared across kinds. */
  function sharedIds(): Snapshot {
    const snap = makeSnapshot({ tick_id: 5, last_event_seq: 0 })
    const issuer = snap.vendors?.v_issuer ?? {}
    const popA = snap.pops?.pop_a ?? {}
    snap.vendors = {
      ...snap.vendors,
      // A vendor whose product carries the vendor's own id.
      v_host: { vendor_id: 'v_host', vendor_label: 'Host', products: { v_host: { product_id: 'v_host', product_label: 'Host Product' } } },
      // A vendor with the id of a Pop.
      pop_b: { ...issuer, vendor_id: 'pop_b', vendor_label: 'Vendor Named Like A Pop', products: {} },
    }
    snap.pops = { ...snap.pops, pop_b: { ...popA, pop_id: 'pop_b', pop_label: 'Pop B', product_links: [] } }
    return snap
  }

  async function at(snapshot: Snapshot = makeSnapshot({ tick_id: 5, last_event_seq: 0 })) {
    const ctx = await live(createServer({ snapshot }))
    ctx.session.setSection('world')
    fitted(ctx.session)
    return ctx
  }

  /** What one call did: the focus it set and whether it opened Flows. */
  function outcome(session: Session, open: () => boolean) {
    session.setSection('world')
    fitted(session)
    const before = session.getState().flows
    const ok = open()
    const st = session.getState()
    if (!ok) {
      expect(st.ui.section).toBe('world')
      expect(st.flows).toBe(before)
      expect(takeFocus(session)).toBeNull()
      return { ok, notice: st.linkNotice }
    }
    expect(st.ui.section).toBe('flows')
    expect(st.flows.fitPending).toBe(true)
    expect(takeFocus(session)).toBe('flows')
    expect(st.linkNotice).toBeNull()
    return { ok, focus: st.flows.focus }
  }

  it('a party id is a vendor, MAL or a Pop', async () => {
    const { session, server, calls } = await at()
    expect(outcome(session, () => session.openPartyInFlows('v_scheme'))).toEqual({ ok: true, focus: VENDOR })
    expect(outcome(session, () => session.openPartyInFlows('MAL_X'))).toEqual({ ok: true, focus: MAL })
    expect(outcome(session, () => session.openPartyInFlows('pop_a'))).toEqual({ ok: true, focus: POP })
    // A product id names no party, and neither does an unknown id.
    expect(outcome(session, () => session.openPartyInFlows('p_card'))).toEqual({
      ok: false,
      notice: 'p_card is not in the snapshot: no party has that id.',
    })
    expect(outcome(session, () => session.openPartyInFlows('v_gone'))).toEqual({
      ok: false,
      notice: 'v_gone is not in the snapshot: no party has that id.',
    })
    for (const inherited of ['constructor', 'toString', '__proto__', '']) {
      expect(outcome(session, () => session.openPartyInFlows(inherited)).ok).toBe(false)
    }
    await settle()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a product id is that product; one that is a Pop id is that Pop, and one that is the MAL id is MAL', async () => {
    const { session, server, calls } = await at()
    expect(outcome(session, () => session.openProductInFlows('p_card'))).toEqual({ ok: true, focus: CARD })
    expect(outcome(session, () => session.openProductInFlows('p_scheme'))).toEqual({ ok: true, focus: PRODUCT })
    // The product id of a Pop's own container is the Pop id, and of the
    // `MAL` sink the `MAL` id (spec 60 §Layers).
    expect(outcome(session, () => session.openProductInFlows('pop_a'))).toEqual({ ok: true, focus: POP })
    expect(outcome(session, () => session.openProductInFlows('MAL_X'))).toEqual({ ok: true, focus: MAL })
    // A vendor id names no product, and neither does an unknown id.
    expect(outcome(session, () => session.openProductInFlows('v_issuer'))).toEqual({
      ok: false,
      notice: 'v_issuer is not in the snapshot: no product has that id.',
    })
    expect(outcome(session, () => session.openProductInFlows('p_unlisted'))).toEqual({
      ok: false,
      notice: 'p_unlisted is not in the snapshot: no product has that id.',
    })
    for (const inherited of ['constructor', 'toString', '__proto__', '']) {
      expect(outcome(session, () => session.openProductInFlows(inherited)).ok).toBe(false)
    }
    await settle()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('an id that may be a holder, a party or a product: a Pop first, then a product, then a vendor or MAL', async () => {
    const { session, server, calls } = await at()
    expect(outcome(session, () => session.openIdInFlows('pop_a'))).toEqual({ ok: true, focus: POP })
    expect(outcome(session, () => session.openIdInFlows('p_card'))).toEqual({ ok: true, focus: CARD })
    expect(outcome(session, () => session.openIdInFlows('v_scheme'))).toEqual({ ok: true, focus: VENDOR })
    expect(outcome(session, () => session.openIdInFlows('MAL_X'))).toEqual({ ok: true, focus: MAL })
    expect(outcome(session, () => session.openIdInFlows('x_gone'))).toEqual({
      ok: false,
      notice: 'x_gone is not in the snapshot: no party or product has that id.',
    })
    for (const inherited of ['constructor', 'toString', '__proto__', '']) {
      expect(outcome(session, () => session.openIdInFlows(inherited)).ok).toBe(false)
    }
    await settle()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a vendor and a product that share an id are two nodes: each action opens its own', async () => {
    const { session } = await at(sharedIds())
    const vendor: FlowNodeRef = { kind: 'vendor', id: 'v_host' }
    const product: FlowNodeRef = { kind: 'product', id: 'v_host' }
    expect(outcome(session, () => session.openInFlows(vendor))).toEqual({ ok: true, focus: vendor })
    expect(outcome(session, () => session.openInFlows(product))).toEqual({ ok: true, focus: product })
    expect(outcome(session, () => session.openPartyInFlows('v_host'))).toEqual({ ok: true, focus: vendor })
    expect(outcome(session, () => session.openProductInFlows('v_host'))).toEqual({ ok: true, focus: product })
    // A holder is a Pop or a product, never a vendor.
    expect(outcome(session, () => session.openIdInFlows('v_host'))).toEqual({ ok: true, focus: product })
    session.stop()
  })

  it('a vendor and a Pop that share an id: a party id is the vendor, a holder id and a product id are the Pop', async () => {
    const { session } = await at(sharedIds())
    expect(outcome(session, () => session.openPartyInFlows('pop_b'))).toEqual({ ok: true, focus: { kind: 'vendor', id: 'pop_b' } })
    expect(outcome(session, () => session.openIdInFlows('pop_b'))).toEqual({ ok: true, focus: { kind: 'pop', id: 'pop_b' } })
    expect(outcome(session, () => session.openProductInFlows('pop_b'))).toEqual({ ok: true, focus: { kind: 'pop', id: 'pop_b' } })
    session.stop()
  })

  it('each keeps the hop count', async () => {
    const { session } = await at()
    session.setSection('flows')
    session.setFlowHops(6)
    for (const open of [
      () => session.openPartyInFlows('pop_a'),
      () => session.openProductInFlows('p_card'),
      () => session.openIdInFlows('v_scheme'),
      () => session.openInFlows(MAL),
    ]) {
      expect(outcome(session, open).ok).toBe(true)
      expect(session.getState().flows.hops).toBe(6)
    }
    session.stop()
  })

  it('with no snapshot every id is not in it', () => {
    const idle = newSession(world())
    expect(idle.openPartyInFlows('v_issuer')).toBe(false)
    expect(idle.openProductInFlows('p_card')).toBe(false)
    expect(idle.openIdInFlows('pop_a')).toBe(false)
    expect(idle.getState().ui.section).toBe('world')
    expect(idle.getState().flows.focus).toBeNull()
  })
})

// ---------------------------------------------------------------- a new world

describe('a world reload (spec 60 §Unchanged, the last bullet)', () => {
  /** Everything of the Flows state away from its default, and the view fitted. */
  async function arranged(node: FlowNodeRef) {
    const ctx = await live()
    const { session } = ctx
    session.setSection('flows')
    session.setFlowFocus(node)
    session.setFlowHops(3)
    session.setFlowGap('node', 100)
    session.setFlowGap('layer', 250)
    session.setFlowMotion(false)
    for (const layer of ['money', 'settlement', 'population', 'messages'] as const) session.setFlowLayer(layer, !DEFAULT_LAYERS[layer])
    session.setFlowNodePosition(key(node), { x: 70, y: 80 })
    const before = fitted(session, { x: 600, y: -200, zoom: 2.2 })
    expect(before).toEqual({
      focus: node,
      hops: 3,
      layers: { money: false, settlement: false, population: true, messages: true },
      gaps: { node: 100, layer: 250 },
      motion: false,
      dragged: { [key(node)]: { x: 70, y: 80 } },
      view: { x: 600, y: -200, zoom: 2.2 },
      fitPending: false,
    })
    return ctx
  }

  /** After a reload: the focus as given; the hop count, the gaps and the
   *  Motion choice kept; nothing dropped; the default layers; a fit pending. */
  function expectReloaded(session: Session, focus: FlowNodeRef | null): void {
    const st = session.getState()
    expect(st.resetCount).toBe(1)
    expect(st.flows.focus).toEqual(focus)
    expect(st.flows.hops).toBe(3)
    expect(st.flows.gaps).toEqual({ node: 100, layer: 250 })
    expect(st.flows.motion).toBe(false)
    expect(st.flows.dragged).toEqual({})
    expect(st.flows.layers).toEqual(DEFAULT_LAYERS)
    // Pan and zoom return to Fit: the canvas fits when it draws the new world.
    expect(st.flows.fitPending).toBe(true)
    expect(st.ui.section).toBe('flows')
  }

  for (const node of NODES) {
    it(`world_restarted with a ${node.kind} focus the new snapshot carries: the focus, the hop count, the gaps and Motion are kept`, async () => {
      const { session, es } = await arranged(node)
      es.emit(restarted(nextWorld()))
      await settle()
      expect(session.getState().worldGeneration).toBe(1)
      expectReloaded(session, node)
      session.stop()
    })
  }

  it('a focus the new snapshot does not carry returns to the first vendor; the rest is the same', async () => {
    const { session, es } = await arranged(POP)
    es.emit(restarted(nextWorld({ pops: {} })))
    await settle()
    expectReloaded(session, null)
    session.stop()
  })

  it('a dropped node is placed by the layout again even when the new world carries it', async () => {
    const { session, es } = await arranged(POP)
    es.emit(restarted(nextWorld()))
    await settle()
    expect(session.getState().snapshot?.pops?.pop_a).toBeDefined()
    expect(session.getState().flows.dragged).toEqual({})
    // It can be dropped again in the new world.
    session.setFlowNodePosition(key(POP), { x: 1, y: 2 })
    expect(session.getState().flows.dragged).toEqual({ [key(POP)]: { x: 1, y: 2 } })
    session.stop()
  })

  it('world_restarted without a snapshot: the same, and the focus is judged when the snapshot arrives', async () => {
    const { session, es } = await arranged(POP)
    es.emit({ event: 'world_restarted', data: { world_generation: 1 }, seq: 1 })
    await settle()
    expect(session.getState().snapshot).toBeNull()
    expectReloaded(session, POP)
    // With no snapshot there is no node to drop.
    session.setFlowNodePosition(key(POP), { x: 1, y: 2 })
    expect(session.getState().flows.dragged).toEqual({})
    es.emit({ event: 'state_snapshot', data: nextWorld({ last_event_seq: 1 }), seq: 2 })
    await settle()
    expectReloaded(session, POP)
    session.stop()
  })

  it('a snapshot of a new world generation is a reload: the same rule', async () => {
    const { session, es } = await arranged(MAL)
    es.emit({ event: 'state_snapshot', data: nextWorld(), seq: 1 })
    await settle()
    expect(session.getState().worldGeneration).toBe(1)
    expectReloaded(session, MAL)
    session.stop()
  })

  it('a reconnect after server_shutdown is a reload: the same rule', async () => {
    const { session, es, server } = await arranged(PRODUCT)
    const before = session.getState().flows
    es.emit({ event: 'server_shutdown', data: { reason: 'restart', will_restart: true, reconnect_after_ms: 60_000 }, seq: 7 })
    es.fail()
    await settle()
    expect(session.getState().conn).toBe('waiting')
    // Nothing of the arrangement is lost while the server is away.
    expect(session.getState().flows).toBe(before)
    server.snapshot = makeSnapshot({ tick_id: 5, last_event_seq: 6 })
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expectReloaded(session, PRODUCT)
    session.stop()
  })

  it('a stream that drops and comes back to the same world is no reload: the arrangement stays', async () => {
    const { session, es } = await arranged(POP)
    const before = session.getState().flows
    es.fail()
    await settle()
    expect(session.getState().flows).toBe(before)
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().resetCount).toBe(0)
    expect(session.getState().flows).toEqual(before)
    session.stop()
  })

  it('the canvas answers the fit of the new world, and the operator arranges it again', async () => {
    const { session, es } = await arranged(POP)
    es.emit(restarted(nextWorld()))
    await settle()
    session.setFlowView({ x: 40, y: 40, zoom: 0.9 })
    expect(session.getState().flows.fitPending).toBe(false)
    expect(session.getState().flows.view).toEqual({ x: 40, y: 40, zoom: 0.9 })
    session.stop()
  })
})

// ---------------------------------------------------------------- client state only

describe('none of it is a command (spec 60 §Focus and hops: client state, not written to the world)', () => {
  it('every Flows action of handoff 103, live, sends no request and opens no stream', async () => {
    const { session, server, calls, streams } = await live()
    session.setSection('flows')
    session.setFlowFocus(POP)
    session.setFlowFocus(POP)
    session.setFlowHops(2)
    session.setFlowGap('node', 16)
    session.setFlowGap('layer', 320)
    session.setFlowMotion(false)
    session.setFlowMotion(true)
    session.setFlowView({ x: 1, y: 2, zoom: 0.5 })
    session.requestFlowFit()
    session.setFlowView({ x: 3, y: 4, zoom: 2.5 })
    session.setFlowNodePosition(key(CARD), { x: 5, y: 6 })
    session.setFlowNodePosition(key(MAL), { x: 7, y: 8 })
    session.resetFlowLayout()
    session.setSection('world')
    session.openInFlows(VENDOR)
    session.openPartyInFlows('MAL_X')
    session.openProductInFlows('p_card')
    session.openIdInFlows('pop_a')
    session.openInFlows({ kind: 'product', id: 'p_ghost' })
    session.openPartyInFlows('p_ghost')
    session.openProductInFlows('p_ghost')
    session.openIdInFlows('p_ghost')
    await settle()
    expect(server.calls).toHaveLength(calls)
    expect(server.calls.filter((call) => call.method !== 'GET')).toEqual([])
    expect(MockEventSource.instances).toHaveLength(streams)
    // The run is as it was: nothing was written to the world.
    expect(session.getState().lastAck).toBeNull()
    session.stop()
  })

  it('the same with the run paused or running: the snapshot says which, and the actions do not care', async () => {
    for (const mode of ['paused', 'running']) {
      MockEventSource.reset()
      const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 0, run_mode: mode, engine_state: mode }) })
      const { session, calls } = await live(server)
      expect(session.getState().runMode).toBe(mode)
      session.setFlowFocus(MAL)
      session.setFlowGap('node', 200)
      session.setFlowNodePosition(key(MAL), { x: 5, y: 6 })
      session.setFlowView({ x: 0, y: 0, zoom: 1.5 })
      expect(session.openInFlows(POP)).toBe(true)
      expect(session.getState().flows).toMatchObject({ focus: POP, gaps: { node: 200, layer: 160 }, view: { x: 0, y: 0, zoom: 1.5 } })
      await settle()
      expect(server.calls).toHaveLength(calls)
      session.stop()
    }
  })
})
