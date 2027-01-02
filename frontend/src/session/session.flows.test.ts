// Handoff 95, the session side of the Flows section (spec 60 §Neighborhood
// flows; ADR-0011): the focus, the hop count and the layers are client state,
// never a command; a world reload keeps the focus and the hop count; a flow
// opens the list that holds its events; and `flowsHeldFrom` says from which
// tick on the events of a tick are held in full. The ids below are fixture
// data of an invented world.
//
// Handoff 103 keeps every rule here (criterion 9). The Flows state gained the
// gaps, the Motion choice, the dropped positions and the view; they are
// tested in `session.flows.navigation.test.ts`. Here a whole-state
// comparison names them through `flowsState`. The layer ids `money` and
// `settlement` are the ones the operator reads as Transfers and Payments.

import { beforeEach, describe, expect, it } from 'vitest'
import { FILTER_VIEWS, filterKeys } from '../filters'
import type { FilterView } from '../filters'
import type { Session } from './session'
import {
  MockEventSource,
  connect,
  createServer,
  historyResponse,
  holdClosedReads,
  invoiceRec,
  makeSnapshot,
  newSession,
  rec,
  resolutionRec,
  settle,
} from '../test/harness'
import type { Call, MockServer } from '../test/harness'
import type { FlowNodeRef, FlowsUi, FocusTarget, HistoryRecord, Snapshot } from '../types'

const money = (amount: string, currency = 'USD') => ({ amount, currency })
const notices = (session: Session): string[] =>
  session
    .getState()
    .logs.logs.filter((e) => e.event === null)
    .map((e) => e.text)

const DEFAULT_LAYERS = { money: true, settlement: true, population: false, messages: false }

/** The Flows state of a session nobody has touched, with the given parts
 *  replaced: no stored focus, one hop, the default layers, the default gaps,
 *  Motion on, nothing dropped, the view not yet fitted. */
function flowsState(parts: Partial<FlowsUi> = {}): FlowsUi {
  return {
    focus: null,
    hops: 1,
    layers: DEFAULT_LAYERS,
    gaps: { node: 48, layer: 160 },
    motion: true,
    dragged: {},
    view: { x: 0, y: 0, zoom: 1 },
    fitPending: true,
    ...parts,
  }
}

/** One node of each kind of the invented world. */
const VENDOR: FlowNodeRef = { kind: 'vendor', id: 'v_scheme' }
const PRODUCT: FlowNodeRef = { kind: 'product', id: 'p_scheme' }
const POP: FlowNodeRef = { kind: 'pop', id: 'pop_a' }
const MAL: FlowNodeRef = { kind: 'mal', id: 'MAL_X' }
const NODES: FlowNodeRef[] = [VENDOR, PRODUCT, POP, MAL]

const FOCUS_TARGETS: FocusTarget[] = [
  'obligations',
  'pipeline',
  'books-movements',
  'books-ledgers',
  'accounts-movements',
  'accounts-balances',
  'world-agents',
  'world-pops',
]

/** The pending focus request, taken: at most one target answers. */
function takeFocus(session: Session): FocusTarget | null {
  const taken = FOCUS_TARGETS.filter((target) => session.consumeFocus(target))
  expect(taken.length).toBeLessThanOrEqual(1)
  return taken[0] ?? null
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => {
    resolve = r
  })
  return { promise, resolve }
}

/** Ticks 3..5: one transfer and one commit per tick, `seq` 1..6. */
function windowRecords(): HistoryRecord[] {
  const out: HistoryRecord[] = []
  let seq = 0
  for (let tick = 3; tick <= 5; tick++) {
    out.push(rec(++seq, tick, 'value_transfer_event', { transfer_id: `t${tick}`, status: 'executed', amount: money('10.00') }))
    out.push(rec(++seq, tick, 'tick_committed', {}))
  }
  return out
}

/** A world at tick 5 with its window (depth 3) recorded. */
function world(): MockServer {
  const records = windowRecords()
  return createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: records.length }), records })
}

const isFill = (call: Call) => call.path === '/history/events' && !call.query.has('after_seq') && !call.query.has('event')
const isJoin = (call: Call) => call.path === '/history/events' && call.query.has('after_seq')
const FAILED = { status: 500, body: { detail: 'history store unavailable' } }

/** A listener that counts its calls. */
function counter(session: Session): { count: () => number; stop: () => void } {
  let n = 0
  const stop = session.subscribe(() => {
    n += 1
  })
  return { count: () => n, stop }
}

/** A snapshot of the next world: generation 1, tick 0, nothing emitted. */
function nextWorld(overrides: Partial<Snapshot> = {}): Snapshot {
  return makeSnapshot({ world_generation: 1, tick_id: 0, last_event_seq: 0, obligations: [], ...overrides })
}

beforeEach(() => MockEventSource.reset())

// ---------------------------------------------------------------- defaults

describe('Flows state: defaults (ADR-0011 decisions 4 and 8)', () => {
  it('starts on the first vendor (no stored focus), one hop, Transfers and Payments on', async () => {
    const server = world()
    const idle = newSession(server)
    expect(idle.getState().flows).toEqual(flowsState())
    expect(idle.getState().flowsHeldFrom).toBeNull()

    const { session } = await connect(server)
    const flows = session.getState().flows
    expect(flows).toEqual(flowsState())
    expect(flows.layers.money).toBe(true)
    expect(flows.layers.settlement).toBe(true)
    expect(flows.layers.population).toBe(false)
    expect(flows.layers.messages).toBe(false)
    session.stop()
  })

  it('two sessions do not share the layer record', () => {
    const a = newSession(world())
    const b = newSession(world())
    a.setFlowLayer('messages', true)
    expect(a.getState().flows.layers.messages).toBe(true)
    expect(b.getState().flows.layers).toEqual(DEFAULT_LAYERS)
  })
})

// ---------------------------------------------------------------- the hop count

describe('setFlowHops (spec 60 §Focus and hops)', () => {
  it('accepts every count from 0 through 8', async () => {
    const { session } = await connect(world())
    for (const hops of [0, 2, 3, 4, 5, 6, 7, 8, 1]) {
      session.setFlowHops(hops)
      expect(session.getState().flows.hops).toBe(hops)
    }
    session.stop()
  })

  it('keeps the count within 0 through 8 and whole', async () => {
    const { session } = await connect(world())
    const set = (value: number): number => {
      session.setFlowHops(4)
      session.setFlowHops(value)
      return session.getState().flows.hops
    }
    expect(set(-1)).toBe(0)
    expect(set(-100)).toBe(0)
    expect(set(9)).toBe(8)
    expect(set(1000)).toBe(8)
    expect(set(Number.POSITIVE_INFINITY)).toBe(8)
    expect(set(Number.NEGATIVE_INFINITY)).toBe(0)
    expect(set(2.9)).toBe(2)
    session.stop()
  })

  it('a value that is no number changes nothing and tells nobody', async () => {
    const { session } = await connect(world())
    session.setFlowHops(5)
    const before = session.getState()
    const told = counter(session)
    for (const bad of [Number.NaN, undefined, null, '3', {}, [2]]) {
      expect(() => session.setFlowHops(bad as unknown as number)).not.toThrow()
      expect(session.getState().flows.hops).toBe(5)
    }
    expect(session.getState()).toBe(before)
    expect(told.count()).toBe(0)
    told.stop()
    session.stop()
  })

  it('keeps the focus and the layers', async () => {
    const { session } = await connect(world())
    session.setFlowFocus(POP)
    session.setFlowLayer('population', true)
    session.setFlowLayer('money', false)
    const before = session.getState().flows
    session.setFlowHops(6)
    const after = session.getState().flows
    expect(after).toEqual({ ...before, hops: 6 })
    expect(after.focus).toEqual(POP)
    expect(after.layers).toEqual({ money: false, settlement: true, population: true, messages: false })
    session.stop()
  })

  it('tells listeners at once, and not at all when the count is the same', async () => {
    // A long coalescing delay: only an immediate notification can arrive.
    const { session } = await connect(world(), { notifyDelayMs: 60_000 })
    const told = counter(session)
    session.setFlowHops(3)
    expect(told.count()).toBe(1)
    expect(session.getState().flows.hops).toBe(3)
    session.setFlowHops(3)
    session.setFlowHops(3.4)
    expect(told.count()).toBe(1)
    // A press at a bound changes nothing.
    session.setFlowHops(8)
    expect(told.count()).toBe(2)
    session.setFlowHops(9)
    expect(told.count()).toBe(2)
    told.stop()
    session.stop()
  })

  it('is client state: no request, no command, nothing written to the world', async () => {
    const server = world()
    const { session } = await connect(server)
    await settle()
    const calls = server.calls.length
    const snapshot = session.getState().snapshot
    for (const hops of [0, 8, 3]) session.setFlowHops(hops)
    await settle()
    expect(server.calls).toHaveLength(calls)
    const st = session.getState()
    expect(st.snapshot).toBe(snapshot)
    expect(st.lastControl).toBeNull()
    expect(st.lastAck).toBeNull()
    expect(st.resetCount).toBe(0)
    session.stop()
  })

  it('works before the first connect and while connecting', async () => {
    const server = world()
    const session = newSession(server)
    session.setFlowHops(2)
    expect(session.getState().conn).toBe('idle')
    expect(session.getState().flows.hops).toBe(2)

    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /snapshot'] = () => gate.promise
    session.start()
    await settle()
    expect(session.getState().conn).toBe('connecting')
    session.setFlowHops(7)
    expect(session.getState().flows.hops).toBe(7)

    gate.resolve({ body: server.snapshot })
    await settle()
    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    // The connect did not touch it.
    expect(session.getState().flows.hops).toBe(7)
    session.stop()
  })

  for (const runMode of ['paused', 'running']) {
    it(`works while the run is ${runMode}, and does not change the run`, async () => {
      const server = world()
      server.snapshot = { ...server.snapshot, run_mode: runMode, engine_state: runMode }
      const { session } = await connect(server)
      await settle()
      const calls = server.calls.length
      expect(session.getState().runMode).toBe(runMode)
      session.setFlowHops(4)
      expect(session.getState().flows.hops).toBe(4)
      expect(session.getState().runMode).toBe(runMode)
      expect(server.calls).toHaveLength(calls)
      session.stop()
    })
  }

  it('works with no stream: after Exit, between retries and after stop', async () => {
    const server = world()
    const { session, es } = await connect(server)
    await settle()

    session.exit()
    let calls = server.calls.length
    expect(session.getState().conn).toBe('exited')
    session.setFlowHops(5)
    expect(session.getState().flows.hops).toBe(5)
    // No "not sent: no live stream" refusal either: it is not a command.
    expect(notices(session).some((text) => text.includes('not sent'))).toBe(false)
    expect(server.calls).toHaveLength(calls)

    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().flows.hops).toBe(5)
    expect(MockEventSource.last).not.toBe(es)

    // The stream is lost: the session waits for its retry.
    MockEventSource.last.fail()
    expect(session.getState().conn).toBe('waiting')
    calls = server.calls.length
    session.setFlowHops(0)
    expect(session.getState().flows.hops).toBe(0)
    expect(server.calls).toHaveLength(calls)

    session.stop()
    session.setFlowHops(8)
    expect(session.getState().flows.hops).toBe(8)
    expect(server.calls).toHaveLength(calls)
  })
})

// ---------------------------------------------------------------- the focus

describe('setFlowFocus (spec 60 §Focus and hops)', () => {
  for (const node of NODES) {
    it(`focuses a ${node.kind} and keeps the hop count and the layers`, async () => {
      const server = world()
      const { session } = await connect(server)
      await settle()
      session.setFlowHops(3)
      session.setFlowLayer('messages', true)
      const calls = server.calls.length
      session.setFlowFocus(node)
      const flows = session.getState().flows
      expect(flows.focus).toEqual(node)
      expect(flows.hops).toBe(3)
      expect(flows.layers).toEqual({ ...DEFAULT_LAYERS, messages: true })
      await settle()
      expect(server.calls).toHaveLength(calls)
      session.stop()
    })
  }

  it('tells listeners at once; the same focus again is a no-op', async () => {
    const { session } = await connect(world(), { notifyDelayMs: 60_000 })
    const told = counter(session)
    session.setFlowFocus(PRODUCT)
    expect(told.count()).toBe(1)
    const state = session.getState()
    // The same node, as another object: nothing changes, nobody is told.
    session.setFlowFocus({ kind: 'product', id: 'p_scheme' })
    expect(told.count()).toBe(1)
    expect(session.getState()).toBe(state)
    // The same id as another kind is another node.
    session.setFlowFocus(VENDOR)
    expect(told.count()).toBe(2)
    expect(session.getState().flows.focus).toEqual(VENDOR)
    told.stop()
    session.stop()
  })

  it('a vendor and a product that carry the same id are two nodes', async () => {
    const snap = makeSnapshot({ tick_id: 5, last_event_seq: 0 })
    const scheme = snap.vendors?.v_scheme
    // The vendor's product has the vendor's own id.
    snap.vendors = { ...snap.vendors, v_scheme: { ...scheme, products: { v_scheme: { product_id: 'v_scheme', product_label: 'Scheme Access' } } } }
    const { session } = await connect(createServer({ snapshot: snap }), { notifyDelayMs: 60_000 })
    const told = counter(session)
    session.setFlowFocus({ kind: 'vendor', id: 'v_scheme' })
    expect(session.getState().flows.focus).toEqual({ kind: 'vendor', id: 'v_scheme' })
    session.setFlowFocus({ kind: 'product', id: 'v_scheme' })
    expect(session.getState().flows.focus).toEqual({ kind: 'product', id: 'v_scheme' })
    session.setFlowFocus({ kind: 'vendor', id: 'v_scheme' })
    expect(session.getState().flows.focus).toEqual({ kind: 'vendor', id: 'v_scheme' })
    expect(told.count()).toBe(3)
    told.stop()
    session.stop()
  })

  it('holds a copy: the caller changing its object changes nothing', async () => {
    const { session } = await connect(world())
    const mine: FlowNodeRef = { kind: 'pop', id: 'pop_a' }
    session.setFlowFocus(mine)
    mine.id = 'p_ghost'
    expect(session.getState().flows.focus).toEqual(POP)
    session.stop()
  })

  it('a node the snapshot does not carry is not taken as the focus', async () => {
    const { session } = await connect(world(), { notifyDelayMs: 60_000 })
    session.setFlowFocus(POP)
    const told = counter(session)
    // An unknown id, and a known id under a kind it does not have.
    session.setFlowFocus({ kind: 'product', id: 'p_ghost' })
    session.setFlowFocus({ kind: 'vendor', id: 'p_card' })
    session.setFlowFocus({ kind: 'product', id: 'v_issuer' })
    session.setFlowFocus({ kind: 'pop', id: 'MAL_X' })
    session.setFlowFocus({ kind: 'mal', id: 'pop_a' })
    expect(session.getState().flows.focus).toEqual(POP)
    expect(told.count()).toBe(0)
    told.stop()
    session.stop()

    // With no snapshot there is no node to focus.
    const idle = newSession(world())
    idle.setFlowFocus(VENDOR)
    expect(idle.getState().flows.focus).toBeNull()
  })

  it('works with no stream: the last frame stays usable after Exit', async () => {
    const server = world()
    const { session } = await connect(server)
    await settle()
    session.exit()
    const calls = server.calls.length
    session.setFlowFocus(MAL)
    expect(session.getState().flows.focus).toEqual(MAL)
    expect(server.calls).toHaveLength(calls)
  })
})

// ---------------------------------------------------------------- the layers

describe('setFlowLayer (spec 60 §Layers)', () => {
  it('turns one layer on or off and keeps the others, the focus and the hop count', async () => {
    const server = world()
    const { session } = await connect(server)
    await settle()
    session.setFlowFocus(PRODUCT)
    session.setFlowHops(2)
    const calls = server.calls.length
    const layers = { ...DEFAULT_LAYERS }
    for (const [layer, on] of [
      ['population', true],
      ['messages', true],
      ['money', false],
      ['settlement', false],
      ['money', true],
      ['population', false],
    ] as const) {
      session.setFlowLayer(layer, on)
      layers[layer] = on
      const flows = session.getState().flows
      expect(flows.layers).toEqual(layers)
      expect(flows.focus).toEqual(PRODUCT)
      expect(flows.hops).toBe(2)
    }
    await settle()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('tells listeners at once; the value it already has is a no-op', async () => {
    const { session } = await connect(world(), { notifyDelayMs: 60_000 })
    const told = counter(session)
    session.setFlowLayer('population', true)
    expect(told.count()).toBe(1)
    const state = session.getState()
    session.setFlowLayer('population', true)
    session.setFlowLayer('money', true)
    session.setFlowLayer('messages', false)
    expect(told.count()).toBe(0 + 1)
    expect(session.getState()).toBe(state)
    told.stop()
    session.stop()
  })

  it('a state handed out is not changed by a later toggle', async () => {
    const { session } = await connect(world())
    const before = session.getState().flows
    session.setFlowLayer('messages', true)
    session.setFlowHops(4)
    session.setFlowFocus(POP)
    expect(before).toEqual(flowsState())
    session.stop()
  })
})

// ---------------------------------------------------------------- a new world

describe('a world reload keeps the focus and the hop count (spec 60 §Focus and hops)', () => {
  /** Connected, with a focus, four hops and every layer flipped. */
  async function focused(node: FlowNodeRef) {
    const server = world()
    const { session, es } = await connect(server)
    await settle()
    session.setSection('flows')
    session.setFlowFocus(node)
    session.setFlowHops(4)
    for (const layer of ['money', 'settlement', 'population', 'messages'] as const) session.setFlowLayer(layer, !DEFAULT_LAYERS[layer])
    expect(session.getState().flows).toEqual(
      flowsState({ focus: node, hops: 4, layers: { money: false, settlement: false, population: true, messages: true } }),
    )
    return { server, session, es }
  }

  const restarted = (snapshot: Snapshot) => ({ event: 'world_restarted', data: { world_generation: 1, snapshot }, seq: 1 })

  /** After a reset: the hop count stays, the layers are the defaults. */
  function expectFlows(session: Session, focus: FlowNodeRef | null, resets = 1): FlowsUi {
    const st = session.getState()
    expect(st.resetCount).toBe(resets)
    expect(st.flows).toEqual(flowsState({ focus, hops: 4 }))
    // The primary section stays where the operator left it.
    expect(st.ui.section).toBe('flows')
    return st.flows
  }

  for (const node of NODES) {
    it(`world_restarted: a ${node.kind} focus the new snapshot carries is kept`, async () => {
      const { session, es } = await focused(node)
      es.emit(restarted(nextWorld()))
      await settle()
      expect(session.getState().worldGeneration).toBe(1)
      expectFlows(session, node)
      session.stop()
    })
  }

  /** The next world without one node of the invented world. */
  const WITHOUT: [FlowNodeRef, () => Snapshot][] = [
    [
      VENDOR,
      () => {
        const snap = nextWorld()
        delete snap.vendors?.v_scheme
        return snap
      },
    ],
    [
      PRODUCT,
      () => {
        const snap = nextWorld()
        delete snap.vendors?.v_scheme?.products?.p_scheme
        return snap
      },
    ],
    [POP, () => nextWorld({ pops: {} })],
    [MAL, () => nextWorld({ mal: { mal_id: 'MAL_OTHER', mal_label: 'Market At Large' } })],
  ]

  for (const [node, without] of WITHOUT) {
    it(`world_restarted: a ${node.kind} focus the new snapshot does not carry returns to the first vendor; the hop count stays`, async () => {
      const { session, es } = await focused(node)
      es.emit(restarted(without()))
      await settle()
      // Null is the first vendor in snapshot order.
      expectFlows(session, null)
      session.stop()
    })
  }

  it('the id alone is not enough: a product focus is not kept by a vendor of the same id', async () => {
    const { session, es } = await focused({ kind: 'product', id: 'p_card' })
    const snap = nextWorld()
    const issuer = snap.vendors?.v_issuer
    // The next world has a vendor with that id and no product with it.
    snap.vendors = { p_card: { ...issuer, vendor_id: 'p_card', products: {} } }
    es.emit(restarted(snap))
    await settle()
    expectFlows(session, null)
    session.stop()
  })

  it('world_restarted without a snapshot: the focus is judged when the snapshot arrives', async () => {
    const { session, es } = await focused(POP)
    es.emit({ event: 'world_restarted', data: { world_generation: 1 }, seq: 1 })
    await settle()
    expect(session.getState().snapshot).toBeNull()
    expectFlows(session, POP)
    es.emit({ event: 'state_snapshot', data: nextWorld({ pops: {}, last_event_seq: 1 }), seq: 2 })
    await settle()
    expectFlows(session, null)
    session.stop()
  })

  it('a reconnect after server_shutdown is a new world: kept when carried, the first vendor when not', async () => {
    for (const [carried, expected] of [
      [true, PRODUCT],
      [false, null],
    ] as const) {
      MockEventSource.reset()
      const { server, session, es } = await focused(PRODUCT)
      es.emit({ event: 'server_shutdown', data: { reason: 'restart', will_restart: true, reconnect_after_ms: 60_000 }, seq: 7 })
      es.fail()
      await settle()
      expect(session.getState().conn).toBe('waiting')
      // Nothing is reset until the server answers again.
      expect(session.getState().flows.focus).toEqual(PRODUCT)
      // The server that comes back shows the same generation and tick.
      if (!carried) {
        const snap = makeSnapshot({ tick_id: 5, last_event_seq: 6 })
        delete snap.vendors?.v_scheme?.products?.p_scheme
        server.snapshot = snap
      }
      session.reconnect()
      await settle()
      MockEventSource.last.open()
      await settle()
      expect(session.getState().conn).toBe('live')
      expect(notices(session).some((text) => text.includes('world_state_reset reason=reconnected_after_server_shutdown'))).toBe(true)
      expectFlows(session, expected)
      session.stop()
    }
  })

  it('a snapshot of a new world generation is a new world: the same rule', async () => {
    for (const [carried, expected] of [
      [true, VENDOR],
      [false, null],
    ] as const) {
      MockEventSource.reset()
      const { session, es } = await focused(VENDOR)
      const snap = nextWorld()
      if (!carried) delete snap.vendors?.v_scheme
      es.emit({ event: 'state_snapshot', data: snap, seq: 1 })
      await settle()
      expect(session.getState().worldGeneration).toBe(1)
      expectFlows(session, expected)
      session.stop()
    }
  })

  it('the focus stays on the first vendor once it returned there, also when the id comes back', async () => {
    const { session, es } = await focused(POP)
    const layers = session.getState().flows.layers
    // The same world: the next snapshot carries no such Pop.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 7, pops: {} }), seq: 8 })
    await settle()
    let st = session.getState()
    expect(st.resetCount).toBe(0)
    expect(st.flows.focus).toBeNull()
    expect(st.flows.hops).toBe(4)
    // No world reset: the layers are the operator's.
    expect(st.flows.layers).toEqual(layers)

    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 7, last_event_seq: 8 }), seq: 9 })
    await settle()
    st = session.getState()
    expect(st.snapshot?.pops?.pop_a).toBeDefined()
    expect(st.flows.focus).toBeNull()
    expect(st.flows.hops).toBe(4)
    session.stop()
  })

  it('a snapshot that still carries the focus changes nothing of the Flows state', async () => {
    const { session, es } = await focused(MAL)
    const before = session.getState().flows
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 7 }), seq: 8 })
    await settle()
    expect(session.getState().tickId).toBe(6)
    expect(session.getState().flows).toBe(before)
    session.stop()
  })
})

describe('the section (handoff 95 criterion 1; spec 60 §Focus and hops)', () => {
  it("setSection takes 'flows', and a world reset keeps the operator there", async () => {
    const { session, es } = await connect(world(), { notifyDelayMs: 60_000 })
    const told = counter(session)
    session.setSection('flows')
    expect(told.count()).toBe(1)
    expect(session.getState().ui.section).toBe('flows')
    es.emit({ event: 'world_restarted', data: { world_generation: 1, snapshot: nextWorld() }, seq: 1 })
    await settle()
    expect(session.getState().resetCount).toBe(1)
    expect(session.getState().ui.section).toBe('flows')
    told.stop()
    session.stop()
  })

  it('leaving Flows and returning keeps the focus, the hop count and the layers', async () => {
    const server = world()
    const { session } = await connect(server)
    await settle()
    session.setSection('flows')
    session.setFlowFocus(POP)
    session.setFlowHops(6)
    session.setFlowLayer('population', true)
    session.setFlowLayer('settlement', false)
    const flows = session.getState().flows
    const calls = server.calls.length
    for (const section of ['world', 'accounts', 'logs'] as const) {
      session.setSection(section)
      expect(session.getState().flows).toBe(flows)
    }
    session.setSubtab('accounts', 'movements')
    session.setSection('flows')
    expect(session.getState().ui.section).toBe('flows')
    expect(session.getState().flows).toBe(flows)
    expect(flows).toEqual(flowsState({ focus: POP, hops: 6, layers: { money: true, settlement: false, population: true, messages: false } }))
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })
})

// ---------------------------------------------------------------- held ticks

describe('flowsHeldFrom: the lowest tick held in full (spec 60 §Tick and missing history)', () => {
  it('after a connect it is the first tick of the fill: tick - N + 1, not below 0', async () => {
    for (const [tick, from] of [
      [5, 3],
      [3, 1],
      [2, 0],
      [1, 0],
      [0, 0],
    ]) {
      MockEventSource.reset()
      const server = createServer({ snapshot: makeSnapshot({ tick_id: tick, last_event_seq: 0 }) })
      const { session } = await connect(server)
      const fill = server.calls.find(isFill)
      expect(fill?.query.get('from_tick')).toBe(String(from))
      expect(session.getState().historyTicks).toBe(3)
      expect(session.getState().flowsHeldFrom).toBe(from)
      session.stop()
    }
  })

  it('it is null while the fill is in flight: the snapshot is in, its events are not', async () => {
    const server = world()
    const gate = deferred<{ body: unknown }>()
    let held: Call | null = null
    server.handlers['GET /history/events'] = (call) => {
      if (held !== null || !isFill(call)) return { body: historyResponse(server, call.query) }
      held = call
      return gate.promise
    }
    const session = newSession(server)
    session.start()
    await settle()
    expect(held).not.toBeNull()
    expect(session.getState().snapshot?.tick_id).toBe(5)
    expect(session.getState().logs.accounts).toHaveLength(0)
    expect(session.getState().flowsHeldFrom).toBeNull()

    gate.resolve({ body: historyResponse(server, (held as unknown as Call).query) })
    await settle()
    expect(session.getState().logs.accounts).toHaveLength(3)
    expect(session.getState().flowsHeldFrom).toBe(3)
    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().flowsHeldFrom).toBe(3)
    session.stop()
  })

  it('a failed fill and join: null, the session still goes live, and the first tick that opens on the stream sets it', async () => {
    const server = world()
    server.handlers['GET /history/events'] = () => FAILED
    const { session, es } = await connect(server)
    await settle()
    let st = session.getState()
    expect(st.conn).toBe('live')
    expect(notices(session).some((text) => text.startsWith('history fill failed'))).toBe(true)
    expect(notices(session).some((text) => text.startsWith('history join failed'))).toBe(true)
    expect(st.flowsHeldFrom).toBeNull()

    // Events of the tick the snapshot is of, or of a tick already open, do
    // not make a tick whole.
    es.emit({ event: 'value_transfer_event', data: { tick_id: 6, transfer_id: 'x', status: 'executed', amount: money('1.00') }, seq: 9 })
    es.emit({ event: 'tick_committed', data: { tick_id: 6 }, seq: 10 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 10 }), seq: 11 })
    await settle()
    expect(session.getState().tickId).toBe(6)
    expect(session.getState().flowsHeldFrom).toBeNull()

    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 7, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }, seq: 12 })
    await settle()
    expect(session.getState().flowsHeldFrom).toBe(7)
    // It is the lowest such tick: a later tick does not move it.
    es.emit({ event: 'tick_committed', data: { tick_id: 7 }, seq: 13 })
    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 8, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }, seq: 14 })
    await settle()
    st = session.getState()
    expect(st.flowsHeldFrom).toBe(7)
    session.stop()
  })

  it('a failed fill whose join then reads the whole window: the window is held', async () => {
    const server = world()
    let failed = 0
    server.handlers['GET /history/events'] = (call) => {
      if (isFill(call) && failed++ === 0) return FAILED
      return { body: historyResponse(server, call.query) }
    }
    const session = newSession(server)
    session.start()
    await settle()
    expect(notices(session).some((text) => text.startsWith('history fill failed'))).toBe(true)
    // Not yet: nothing of the snapshot's tick has been read.
    expect(session.getState().logs.accounts).toHaveLength(0)
    expect(session.getState().flowsHeldFrom).toBeNull()

    MockEventSource.last.open()
    await settle()
    const join = server.calls.find(isJoin)
    expect(join?.query.get('after_seq')).toBe('0')
    expect(join?.query.get('from_tick')).toBe('3')
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.logs.accounts.map((e) => e.tick)).toEqual([3, 4, 5])
    expect(st.flowsHeldFrom).toBe(3)
    session.stop()
  })

  it('a failed join after a good fill: null, then set by the first tick that opens', async () => {
    const server = world()
    server.handlers['GET /history/events'] = (call) => (isJoin(call) ? FAILED : { body: historyResponse(server, call.query) })
    const session = newSession(server)
    session.start()
    await settle()
    expect(session.getState().flowsHeldFrom).toBe(3)
    const es = MockEventSource.last
    es.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(notices(session).some((text) => text.startsWith('history join failed'))).toBe(true)
    // Events between the fill and the stream may be missing.
    expect(session.getState().flowsHeldFrom).toBeNull()

    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 6, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }, seq: 7 })
    await settle()
    expect(session.getState().flowsHeldFrom).toBe(6)
    session.stop()
  })

  it('a tick that opens does not move a mark that is set', async () => {
    const { session, es } = await connect(world())
    expect(session.getState().flowsHeldFrom).toBe(3)
    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 6, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }, seq: 7 })
    es.emit({ event: 'tick_committed', data: { tick_id: 6 }, seq: 8 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 8 }), seq: 9 })
    await settle()
    expect(session.getState().tickId).toBe(6)
    expect(session.getState().flowsHeldFrom).toBe(3)
    session.stop()
  })

  it('a world reset in the stream sets it null; the next tick that opens sets it to that tick', async () => {
    const { session, es } = await connect(world())
    expect(session.getState().flowsHeldFrom).toBe(3)
    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_config' }, seq: 7 })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, snapshot: nextWorld() }, seq: 1 })
    await settle()
    let st = session.getState()
    expect(st.resetCount).toBe(1)
    expect(st.tickId).toBe(0)
    expect(st.flowsHeldFrom).toBeNull()

    es.emit({ event: 'state_snapshot', data: nextWorld({ last_event_seq: 1 }), seq: 2 })
    await settle()
    expect(session.getState().flowsHeldFrom).toBeNull()

    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 1, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }, seq: 3 })
    es.emit({ event: 'value_transfer_event', data: { tick_id: 1, transfer_id: 'n1', status: 'executed', amount: money('2.00') }, seq: 4 })
    es.emit({ event: 'tick_committed', data: { tick_id: 1 }, seq: 5 })
    es.emit({ event: 'state_snapshot', data: nextWorld({ tick_id: 1, last_event_seq: 5 }), seq: 6 })
    await settle()
    st = session.getState()
    expect(st.tickId).toBe(1)
    // The first committed tick after Reload is held: its flows are drawn.
    expect(st.flowsHeldFrom).toBe(1)
    session.stop()
  })

  it('a snapshot of another world generation resets it the same way', async () => {
    const { session, es } = await connect(world())
    es.emit({ event: 'state_snapshot', data: nextWorld({ tick_id: 2, last_event_seq: 4 }), seq: 5 })
    await settle()
    expect(session.getState().resetCount).toBe(1)
    expect(session.getState().flowsHeldFrom).toBeNull()
    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 3, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }, seq: 6 })
    await settle()
    expect(session.getState().flowsHeldFrom).toBe(3)
    session.stop()
  })

  it('a reconnect after server_shutdown fills the new world: the first tick of that fill', async () => {
    const server = world()
    const { session, es } = await connect(server)
    es.emit({ event: 'server_shutdown', data: { reason: 'restart', will_restart: true, reconnect_after_ms: 60_000 }, seq: 7 })
    es.fail()
    await settle()
    // Offline the last frame stays, and so does its mark.
    expect(session.getState().flowsHeldFrom).toBe(3)

    server.snapshot = makeSnapshot({ tick_id: 1, last_event_seq: 2 })
    server.records = [rec(1, 1, 'value_transfer_event', { transfer_id: 'r1', status: 'executed', amount: money('3.00') }), rec(2, 1, 'tick_committed', {})]
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(1)
    expect(st.logs.accounts.map((e) => e.data?.transfer_id)).toEqual(['r1'])
    expect(st.flowsHeldFrom).toBe(0)
    session.stop()
  })

  it('a reconnect to the same world moves it to the first tick of the new fill', async () => {
    const server = world()
    const { session, es } = await connect(server)
    await settle()
    expect(session.getState().flowsHeldFrom).toBe(3)
    es.fail()
    expect(session.getState().conn).toBe('waiting')
    // The last frame and its mark stay while no stream is live.
    expect(session.getState().flowsHeldFrom).toBe(3)

    // The world ran on to tick 9 meanwhile.
    let seq = server.records.length
    for (let tick = 6; tick <= 9; tick++) {
      server.records.push(rec(++seq, tick, 'value_transfer_event', { transfer_id: `t${tick}`, status: 'executed', amount: money('10.00') }))
      server.records.push(rec(++seq, tick, 'tick_committed', {}))
    }
    server.snapshot = makeSnapshot({ tick_id: 9, last_event_seq: seq })
    const gate = deferred<void>()
    let fills = 0
    server.handlers['GET /history/events'] = async (call) => {
      if (isFill(call) && fills++ === 0) await gate.promise
      return { body: historyResponse(server, call.query) }
    }
    session.reconnect()
    await settle()
    // The snapshot of tick 9 is shown and the lists end at tick 5: tick 9 is
    // not held until the fill has been applied.
    let st = session.getState()
    expect(st.tickId).toBe(9)
    expect(st.logs.accounts.map((e) => e.tick)).toEqual([3, 4, 5])
    expect(st.flowsHeldFrom).toBeNull()

    gate.resolve()
    await settle()
    MockEventSource.last.open()
    await settle()
    st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(0)
    expect(st.logs.accounts.map((e) => e.tick)).toEqual([7, 8, 9])
    expect(st.flowsHeldFrom).toBe(7)
    session.stop()
  })

  it('a reconnect whose fill fails and whose join reads the gap: held from the mark it had, moved up to the new window', async () => {
    const server = world()
    const { session, es } = await connect(server)
    await settle()
    expect(session.getState().flowsHeldFrom).toBe(3)
    es.fail()

    // The world ran on to tick 7 meanwhile.
    let seq = server.records.length
    for (let tick = 6; tick <= 7; tick++) {
      server.records.push(rec(++seq, tick, 'value_transfer_event', { transfer_id: `t${tick}`, status: 'executed', amount: money('10.00') }))
      server.records.push(rec(++seq, tick, 'tick_committed', {}))
    }
    server.snapshot = makeSnapshot({ tick_id: 7, last_event_seq: seq })
    let fills = 0
    server.handlers['GET /history/events'] = (call) => {
      if (isFill(call) && fills++ === 0) return FAILED
      return { body: historyResponse(server, call.query) }
    }
    session.reconnect()
    await settle()
    expect(notices(session).some((text) => text.startsWith('history fill failed'))).toBe(true)
    // The snapshot of tick 7 is shown, and nothing of ticks 6 and 7 is held.
    expect(session.getState().tickId).toBe(7)
    expect(session.getState().flowsHeldFrom).toBeNull()

    MockEventSource.last.open()
    await settle()
    const joins = server.calls.filter(isJoin)
    expect(joins[joins.length - 1].query.get('after_seq')).toBe('6')
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(0)
    // Ticks 3..5 were held before, the join read 6 and 7, the window is 5..7.
    expect(st.logs.accounts.map((e) => e.tick)).toEqual([5, 6, 7])
    expect(st.flowsHeldFrom).toBe(5)
    session.stop()
  })

  it('a reconnect that changed nothing keeps the ticks it held', async () => {
    const server = world()
    const { session, es } = await connect(server)
    await settle()
    es.fail()
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.logs.accounts.map((e) => e.tick)).toEqual([3, 4, 5])
    expect(st.flowsHeldFrom).toBe(3)
    session.stop()
  })

  it('a connect whose snapshot read fails leaves the last frame and its mark', async () => {
    const server = world()
    const { session, es } = await connect(server)
    await settle()
    es.fail()
    server.down = new Error('connection refused')
    session.reconnect()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('waiting')
    expect(st.tickId).toBe(5)
    expect(st.logs.accounts.map((e) => e.tick)).toEqual([3, 4, 5])
    expect(st.flowsHeldFrom).toBe(3)
    session.stop()
  })

  it('a fill does not vouch for records the join skips: a tick this client never held stays not held', async () => {
    // The history store fails while the client connects: nothing of ticks
    // 3..5 is read.
    const server = world()
    server.handlers['GET /history/events'] = () => FAILED
    const { session, es } = await connect(server)
    await settle()
    expect(session.getState().flowsHeldFrom).toBeNull()
    // Tick 6 opens on the stream; the snapshot is still of tick 5.
    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 6, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }, seq: 7 })
    await settle()
    expect(session.getState().flowsHeldFrom).toBe(6)

    // The stream is lost and the store answers again. The fill reads ticks
    // 3..5, but their records have a `seq` below the one already applied, so
    // the join skips them: the lists still hold no event of tick 5.
    es.fail()
    delete server.handlers['GET /history/events']
    server.records.push(rec(7, 6, 'tick_intake_window_opened', {}))
    server.snapshot = makeSnapshot({ tick_id: 5, last_event_seq: 7 })
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(0)
    const fills = server.calls.filter(isFill)
    expect(fills[fills.length - 1].query.get('from_tick')).toBe('3')
    expect(st.tickId).toBe(5)
    expect(st.logs.accounts).toHaveLength(0)
    // So tick 5 must not count as held: the mark stays at the first tick
    // this client saw from its start.
    expect(st.flowsHeldFrom).toBe(6)
    session.stop()
  })

  it('a fill discarded for another world generation and read again: held from the fill that was applied', async () => {
    const server = world()
    let fills = 0
    server.handlers['GET /history/events'] = (call) => {
      const body = historyResponse(server, call.query)
      // The first fill is answered by a world the snapshot was not read from.
      if (isFill(call) && fills++ === 0) return { body: { ...body, world_generation: 4 } }
      return { body }
    }
    const { session } = await connect(server)
    await settle()
    expect(fills).toBe(2)
    expect(notices(session).some((text) => text.startsWith('history fill discarded'))).toBe(true)
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.logs.accounts.map((e) => e.tick)).toEqual([3, 4, 5])
    expect(st.flowsHeldFrom).toBe(3)
    session.stop()
  })

  it('a join that finds a new world reads that world from its start: its window is held', async () => {
    const server = world()
    let joins = 0
    server.handlers['GET /history/events'] = (call) => {
      if (isJoin(call) && joins++ === 0) {
        // The world was replaced between the fill and the stream.
        server.snapshot = nextWorld({ tick_id: 2, last_event_seq: 4 })
        server.records = [
          rec(1, 1, 'value_transfer_event', { transfer_id: 'n1', status: 'executed', amount: money('1.00') }),
          rec(2, 1, 'tick_committed', {}),
          rec(3, 2, 'value_transfer_event', { transfer_id: 'n2', status: 'executed', amount: money('2.00') }),
          rec(4, 2, 'tick_committed', {}),
        ]
      }
      return { body: historyResponse(server, call.query) }
    }
    const { session } = await connect(server)
    await settle()
    expect(joins).toBe(2)
    // The notice of the discarded response left with the old world's lines.
    expect(notices(session).some((text) => text.startsWith('world_state_reset reason=snapshot mismatch'))).toBe(true)
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.worldGeneration).toBe(1)
    expect(st.resetCount).toBe(1)
    expect(st.tickId).toBe(2)
    expect(st.logs.accounts.map((e) => e.data?.transfer_id)).toEqual(['n1', 'n2'])
    expect(st.flowsHeldFrom).toBe(0)
    session.stop()
  })

  it('a join that reads the snapshot again: that snapshot is not held until the next pass has read its tick', async () => {
    const server = world()
    const gate = deferred<void>()
    let joins = 0
    server.handlers['GET /history/events'] = async (call) => {
      if (isJoin(call)) {
        joins += 1
        if (joins === 1) {
          // Tick 6 ran between the fill and the stream; the first answer is
          // for another world generation and is discarded.
          server.records.push(
            rec(7, 6, 'value_transfer_event', { transfer_id: 't6', status: 'executed', amount: money('10.00') }),
            rec(8, 6, 'tick_committed', {}),
          )
          server.snapshot = makeSnapshot({ tick_id: 6, last_event_seq: 8 })
          return { body: { ...historyResponse(server, call.query), world_generation: 4 } }
        }
        if (joins === 2) await gate.promise
      }
      return { body: historyResponse(server, call.query) }
    }
    const session = newSession(server)
    session.start()
    await settle()
    expect(session.getState().flowsHeldFrom).toBe(3)
    MockEventSource.last.open()
    await settle()
    // The snapshot of tick 6 is shown; the second pass has not answered.
    let st = session.getState()
    expect(joins).toBe(2)
    expect(st.conn).toBe('connecting')
    expect(st.tickId).toBe(6)
    expect(st.logs.accounts.map((e) => e.tick)).toEqual([3, 4, 5])
    expect(st.flowsHeldFrom).toBeNull()

    gate.resolve()
    await settle()
    st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(0)
    expect(st.logs.accounts.map((e) => e.tick)).toEqual([4, 5, 6])
    expect(st.flowsHeldFrom).toBe(4)
    session.stop()
  })

  it('a join whose snapshot read fails after a discarded response: null', async () => {
    const server = world()
    let snapshots = 0
    server.handlers['GET /snapshot'] = () => (snapshots++ === 0 ? { body: server.snapshot } : { status: 503, body: {} })
    server.handlers['GET /history/events'] = (call) => {
      const body = historyResponse(server, call.query)
      return { body: isJoin(call) ? { ...body, world_generation: 4 } : body }
    }
    const { session } = await connect(server)
    await settle()
    expect(notices(session).some((text) => text.startsWith('history join discarded'))).toBe(true)
    expect(notices(session).some((text) => text.startsWith('snapshot read failed'))).toBe(true)
    expect(session.getState().conn).toBe('live')
    expect(session.getState().flowsHeldFrom).toBeNull()
    session.stop()
  })

  it('Exit and stop keep the last frame and its mark', async () => {
    const server = world()
    const { session } = await connect(server)
    await settle()
    session.exit()
    expect(session.getState().conn).toBe('exited')
    expect(session.getState().flowsHeldFrom).toBe(3)
    session.stop()
    expect(session.getState().flowsHeldFrom).toBe(3)
  })

  describe('a snapshot read that overtakes the stream', () => {
    const transfer = (seq: number, id: string) => ({
      event: 'value_transfer_event',
      data: { tick_id: 6, transfer_id: id, status: 'executed', amount: money('10.00') },
      seq,
    })
    const opened = { event: 'tick_intake_window_opened', data: { tick_id: 6, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }, seq: 7 }

    it('is of a tick whose events are still arriving: not held until that tick commits on the stream', async () => {
      const server = world()
      const { session, es } = await connect(server)
      await settle()
      expect(session.getState().lastCommittedTick).toBe(5)
      // Tick 6 runs. The stream has delivered its first transfer.
      es.emit(opened)
      es.emit(transfer(8, 'a'))
      await settle()
      expect(session.getState().flowsHeldFrom).toBe(3)

      // The read after an obligation action is answered by a server that has
      // already committed tick 6 and emitted all of it.
      server.snapshot = makeSnapshot({ tick_id: 6, last_event_seq: 11 })
      await session.refreshSnapshot()
      let st = session.getState()
      // The snapshot is applied: stocks are the latest.
      expect(st.tickId).toBe(6)
      expect(st.snapshot?.tick_id).toBe(6)
      // One of the two transfers of tick 6 is held: its flows are not.
      expect(st.logs.accounts.filter((e) => e.tick === 6)).toHaveLength(1)
      expect(st.flowsHeldFrom).toBeNull()

      es.emit(transfer(9, 'b'))
      await settle()
      expect(session.getState().flowsHeldFrom).toBeNull()
      es.emit({ event: 'tick_committed', data: { tick_id: 6 }, seq: 10 })
      await settle()
      st = session.getState()
      expect(st.logs.accounts.filter((e) => e.tick === 6)).toHaveLength(2)
      expect(st.flowsHeldFrom).toBe(3)

      // The stream's own snapshot of tick 6 is older than the read and is
      // dropped: the mark does not depend on it.
      es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 10 }), seq: 12 })
      await settle()
      expect(session.getState().snapshot?.last_event_seq).toBe(11)
      expect(session.getState().flowsHeldFrom).toBe(3)
      session.stop()
    })

    it('a commit of an earlier tick does not vouch for it', async () => {
      const server = world()
      const { session, es } = await connect(server)
      await settle()
      server.snapshot = makeSnapshot({ tick_id: 7, last_event_seq: 30 })
      await session.refreshSnapshot()
      expect(session.getState().tickId).toBe(7)
      expect(session.getState().flowsHeldFrom).toBeNull()
      es.emit(opened)
      es.emit({ event: 'tick_committed', data: { tick_id: 6 }, seq: 8 })
      await settle()
      expect(session.getState().flowsHeldFrom).toBeNull()
      es.emit({ event: 'tick_committed', data: { tick_id: 7 }, seq: 9 })
      await settle()
      expect(session.getState().flowsHeldFrom).toBe(3)
      session.stop()
    })

    it('a snapshot from the stream ends it too: every event of its tick came before it', async () => {
      const server = world()
      const { session, es } = await connect(server)
      await settle()
      server.snapshot = makeSnapshot({ tick_id: 6, last_event_seq: 9 })
      await session.refreshSnapshot()
      expect(session.getState().flowsHeldFrom).toBeNull()
      es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 9 }), seq: 10 })
      await settle()
      expect(session.getState().flowsHeldFrom).toBe(3)
      session.stop()
    })

    it('a read of the tick already shown, or of a tick the stream has committed, changes nothing', async () => {
      const server = world()
      const { session, es } = await connect(server)
      await settle()
      // Paused: the read after an action is of the same tick.
      server.snapshot = makeSnapshot({ tick_id: 5, last_event_seq: 8 })
      await session.refreshSnapshot()
      expect(session.getState().snapshot?.last_event_seq).toBe(8)
      expect(session.getState().flowsHeldFrom).toBe(3)

      // The commit of tick 6 is in, its snapshot is not yet: a read of tick 6
      // is of a tick whose events are all held.
      es.emit({ ...opened, seq: 9 })
      es.emit(transfer(10, 'a'))
      es.emit({ event: 'tick_committed', data: { tick_id: 6 }, seq: 11 })
      await settle()
      server.snapshot = makeSnapshot({ tick_id: 6, last_event_seq: 11 })
      await session.refreshSnapshot()
      expect(session.getState().tickId).toBe(6)
      expect(session.getState().flowsHeldFrom).toBe(3)
      session.stop()
    })

    it('the stream lost before that commit: the next connect fills the tick', async () => {
      const server = world()
      const { session, es } = await connect(server)
      await settle()
      es.emit(opened)
      es.emit(transfer(8, 'a'))
      await settle()
      server.snapshot = makeSnapshot({ tick_id: 6, last_event_seq: 10 })
      await session.refreshSnapshot()
      expect(session.getState().flowsHeldFrom).toBeNull()
      es.fail()
      expect(session.getState().flowsHeldFrom).toBeNull()

      server.records.push(
        rec(7, 6, 'tick_intake_window_opened', {}),
        rec(8, 6, 'value_transfer_event', { transfer_id: 'a', status: 'executed', amount: money('10.00') }),
        rec(9, 6, 'value_transfer_event', { transfer_id: 'b', status: 'executed', amount: money('10.00') }),
        rec(10, 6, 'tick_committed', {}),
      )
      session.reconnect()
      await settle()
      MockEventSource.last.open()
      await settle()
      const st = session.getState()
      expect(st.conn).toBe('live')
      expect(st.logs.accounts.filter((e) => e.tick === 6).map((e) => e.data?.transfer_id)).toEqual(['a', 'b'])
      expect(st.flowsHeldFrom).toBe(4)
      session.stop()
    })
  })
})

// ---------------------------------------------------------------- a flow opens its list

describe('openFlow (spec 60 §Neighborhood flows, Clicks)', () => {
  /** Every filter of every view set to something, plus scopes of other kinds. */
  function fillEveryFilter(session: Session): Record<string, string> {
    const set: Record<string, string> = {}
    for (const view of Object.keys(FILTER_VIEWS) as FilterView[]) {
      for (const key of filterKeys(view)) set[key] = key.endsWith('tickFrom') ? '1' : key.endsWith('tickTo') ? '9' : `x-${key}`
    }
    Object.assign(set, { booksProduct: 'p_scheme', accountsProduct: 'p_scheme', accountsPop: 'pop_a', worldPop: 'pop_a' })
    for (const [key, value] of Object.entries(set)) session.setScope(key, value)
    expect(session.getState().ui.scope).toEqual(set)
    return set
  }

  /** The scope after a link: `before`, less the keys of `cleared`, plus `set`. */
  function expectScope(session: Session, before: Record<string, string>, cleared: string[], set: Record<string, string>): void {
    const expected: Record<string, string> = { ...before }
    for (const key of cleared) delete expected[key]
    Object.assign(expected, set)
    expect(session.getState().ui.scope).toEqual(expected)
  }

  async function scene(deps: Parameters<typeof connect>[1] = {}) {
    const server = world()
    const { session, es } = await connect(server, deps)
    await settle()
    session.setSection('flows')
    return { server, session, es }
  }

  it('a money flow opens Accounts / Movements with the tick range set to that tick; product stays All', async () => {
    const { server, session } = await scene()
    const before = fillEveryFilter(session)
    const calls = server.calls.length

    session.openFlow('money', 5)
    const st = session.getState()
    expect(st.ui.section).toBe('accounts')
    expect(st.ui.subtab).toEqual({ world: 'summary', books: 'ledgers', accounts: 'movements' })
    // Every Accounts filter is All and the text is empty; the filters of the
    // other views and the Balances scope are untouched.
    expectScope(session, before, filterKeys('accounts'), { 'f:accounts:tickFrom': '5', 'f:accounts:tickTo': '5' })
    expect(takeFocus(session)).toBe('accounts-movements')
    expect(takeFocus(session)).toBeNull()
    await settle()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a money flow with a product sets product too', async () => {
    const { session } = await scene()
    const before = fillEveryFilter(session)
    session.openFlow('money', 4, { product: 'p_card' })
    expectScope(session, before, filterKeys('accounts'), {
      'f:accounts:tickFrom': '4',
      'f:accounts:tickTo': '4',
      'f:accounts:product': 'p_card',
    })
    expect(takeFocus(session)).toBe('accounts-movements')
    // The next flow names no product: it is All again.
    session.openFlow('money', 5, { product: undefined, intentId: 'Spend' })
    expectScope(session, before, filterKeys('accounts'), { 'f:accounts:tickFrom': '5', 'f:accounts:tickTo': '5' })
    session.stop()
  })

  it('a settlement flow opens Books / Movements with the tick range set to that tick', async () => {
    const { server, session } = await scene()
    const before = fillEveryFilter(session)
    const calls = server.calls.length
    // A product or an intent id is no part of a settlement link.
    session.openFlow('settlement', 5, { product: 'p_card', intentId: 'Spend' })
    const st = session.getState()
    expect(st.ui.section).toBe('books')
    expect(st.ui.subtab).toEqual({ world: 'summary', books: 'movements', accounts: 'balances' })
    expectScope(session, before, filterKeys('books'), { 'f:books:tickFrom': '5', 'f:books:tickTo': '5' })
    expect(takeFocus(session)).toBe('books-movements')
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a message flow opens Pipeline with the tick range set to that tick and the text set to its intent id', async () => {
    const { server, session } = await scene()
    const before = fillEveryFilter(session)
    const calls = server.calls.length
    session.openFlow('messages', 5, { intentId: 'Spend-Clearing', product: 'p_card' })
    const st = session.getState()
    expect(st.ui.section).toBe('pipeline')
    expect(st.ui.subtab).toEqual({ world: 'summary', books: 'ledgers', accounts: 'balances' })
    expectScope(session, before, filterKeys('pipeline'), {
      'f:pipeline:tickFrom': '5',
      'f:pipeline:tickTo': '5',
      'f:pipeline:text': 'Spend-Clearing',
    })
    expect(takeFocus(session)).toBe('pipeline')
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('tick 0 is a tick; a value that is no tick id opens nothing', async () => {
    const { session } = await scene({ notifyDelayMs: 60_000 })
    session.openFlow('money', 0)
    expect(session.getState().ui.scope).toEqual({ 'f:accounts:tickFrom': '0', 'f:accounts:tickTo': '0' })
    session.setSection('flows')
    session.clearFilters('accounts')
    const state = session.getState()
    const told = counter(session)
    for (const bad of [Number.NaN, -1, 2.5, Number.POSITIVE_INFINITY, undefined, '5']) {
      session.openFlow('money', bad as unknown as number)
      session.openFlow('settlement', bad as unknown as number)
      session.openFlow('messages', bad as unknown as number, { intentId: 'Spend' })
    }
    expect(session.getState()).toBe(state)
    expect(told.count()).toBe(0)
    expect(takeFocus(session)).toBeNull()
    told.stop()
    session.stop()
  })

  for (const layer of ['money', 'settlement', 'messages'] as const) {
    it(`a ${layer} flow tells listeners at once, clears a link notice and keeps the Flows state`, async () => {
      const { server, session } = await scene({ notifyDelayMs: 60_000 })
      session.setFlowFocus(POP)
      session.setFlowHops(3)
      session.setFlowLayer('messages', true)
      const flows = session.getState().flows
      // A link that led nowhere left its sentence.
      expect(session.openParty('p_ghost')).toBe(false)
      expect(session.getState().linkNotice).not.toBeNull()
      const calls = server.calls.length
      const told = counter(session)

      session.openFlow(layer, 5, { intentId: 'Spend' })
      expect(told.count()).toBe(1)
      const st = session.getState()
      expect(st.ui.section).not.toBe('flows')
      expect(st.linkNotice).toBeNull()
      expect(st.flows).toBe(flows)
      expect(server.calls).toHaveLength(calls)

      // Returning to Flows finds the diagram as it was.
      session.setSection('flows')
      expect(session.getState().flows).toBe(flows)
      told.stop()
      session.stop()
    })

    it(`a ${layer} flow works with no live stream`, async () => {
      const { server, session } = await scene()
      session.exit()
      const calls = server.calls.length
      session.openFlow(layer, 5, { intentId: 'Spend' })
      const st = session.getState()
      expect(st.conn).toBe('exited')
      expect(st.ui.section).toBe(layer === 'money' ? 'accounts' : layer === 'settlement' ? 'books' : 'pipeline')
      expect(notices(session).some((text) => text.includes('not sent'))).toBe(false)
      await settle()
      expect(server.calls).toHaveLength(calls)
    })

    it(`a ${layer} flow is the operator moving: a late closed-obligation answer does not move them again`, async () => {
      const { server, session } = await scene()
      server.records.push(invoiceRec(12, 5, 'inv_late'), resolutionRec(13, 5, 'inv_late'))
      const held = holdClosedReads(server)
      // A link to an invoice that is not among the rows held waits for a read.
      const going = session.openInvoice('inv_late')
      await settle()
      expect(held).toHaveLength(1)

      session.openFlow(layer, 5, { intentId: 'Spend' })
      const ui = session.getState().ui
      held[0].answer()
      expect(await going).toBe(false)
      await settle()
      const st = session.getState()
      expect(st.ui).toEqual(ui)
      expect(st.ui.section).not.toBe('obligations')
      expect(st.ui.selected.obligation).toBeNull()
      expect(notices(session)).toContain(
        'link to inv_late dropped: the section or sub-tab was changed while closed obligations were read',
      )
      // The focus request is still the flow's own.
      expect(takeFocus(session)).toBe(layer === 'money' ? 'accounts-movements' : layer === 'settlement' ? 'books-movements' : 'pipeline')
      session.stop()
    })
  }

  it('the tick filter it sets shows the lines of that tick only', async () => {
    const { session } = await scene()
    session.openFlow('money', 4)
    const st = session.getState()
    // The list itself is not cut: the filter hides rows, it does not drop them.
    expect(st.logs.accounts.map((e) => e.tick)).toEqual([3, 4, 5])
    expect(st.ui.scope).toEqual({ 'f:accounts:tickFrom': '4', 'f:accounts:tickTo': '4' })
    session.stop()
  })
})
