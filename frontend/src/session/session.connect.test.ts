// Handoff 93 criterion 3: connect order, fill, `seq` join (spec 52 §Client use
// of history, spec 60 §Web client, Session and history). The ids below are
// fixture data of an invented world.

import { beforeEach, describe, expect, it } from 'vitest'
import { HISTORY_PAGE_LIMIT, countdownText } from './session'
import type { Session } from './session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, rec, settle } from '../test/harness'
import type { Call, MockServer } from '../test/harness'
import type { HistoryRecord, LogId, Snapshot } from '../types'

const seqs = (session: Session, log: LogId) => session.getState().logs[log].map((e) => e.seq)
const eventSeqs = (session: Session, log: LogId) => seqs(session, log).filter((s): s is number => s !== null)
const notices = (session: Session) =>
  session
    .getState()
    .logs.logs.filter((e) => e.event === null)
    .map((e) => e.text)

function historyBody(events: HistoryRecord[], generation = 0) {
  const ticks = events.map((r) => r.tick_id)
  return {
    world_generation: generation,
    retained_from_tick: ticks.length ? Math.min(...ticks) : null,
    retained_to_tick: ticks.length ? Math.max(...ticks) : null,
    events,
    next_after_seq: null,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => {
    resolve = r
  })
  return { promise, resolve }
}

/** Wait, in real time, until a condition holds. */
async function until(condition: () => boolean, timeoutMs = 2000): Promise<void> {
  const deadline = Date.now() + timeoutMs
  while (!condition() && Date.now() < deadline) await new Promise((r) => setTimeout(r, 5))
  expect(condition()).toBe(true)
}

const historyCalls = (server: MockServer): Call[] => server.callsTo('GET', '/history/events')
const snapshotCalls = (server: MockServer): Call[] => server.callsTo('GET', '/snapshot')

/** Three records of ticks 4 and 5, one per movement list, and the commit. */
function baseRecords(): HistoryRecord[] {
  return [
    rec(1, 4, 'value_transfer_event', { transfer_id: 't1', status: 'executed' }),
    rec(2, 5, 'posting_entry_event', { posting_id: 'p1' }),
    rec(3, 5, 'tick_committed', {}),
  ]
}

describe('criterion 3: connect order', () => {
  beforeEach(() => MockEventSource.reset())

  it('reads GET /snapshot, then GET /history/events, and only then opens the stream on /events', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    const order: string[] = []
    const fetchSpy = ((input: RequestInfo | URL, init?: RequestInit) => {
      order.push(`${init?.method ?? 'GET'} ${String(input).split('?')[0]}`)
      return server.fetch(input, init)
    }) as typeof fetch
    class Probe extends MockEventSource {
      constructor(url: string) {
        super(url)
        order.push(`STREAM ${url}`)
      }
    }
    const session = newSession(server, { fetch: fetchSpy, EventSource: Probe })
    expect(session.getState().conn).toBe('idle')
    session.start()
    expect(session.getState().conn).toBe('connecting')
    await settle()

    expect(order).toEqual(['GET /snapshot', 'GET /history/events', 'STREAM /events'])
    expect(MockEventSource.instances).toHaveLength(1)
    // The window is filled before the stream delivers anything.
    expect(eventSeqs(session, 'accounts')).toEqual([1])
    expect(eventSeqs(session, 'books')).toEqual([2])
    expect(session.getState().conn).toBe('connecting')

    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().banner).toBeNull()
    // Connecting sends no command of any kind.
    expect(server.calls.every((c) => c.method === 'GET')).toBe(true)
    session.stop()
  })

  it('does not open the stream before the snapshot answered', async () => {
    const server = createServer()
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /snapshot'] = () => gate.promise
    const session = newSession(server)
    session.start()
    await settle()
    expect(MockEventSource.instances).toHaveLength(0)
    expect(historyCalls(server)).toHaveLength(0)
    gate.resolve({ body: server.snapshot })
    await settle()
    expect(historyCalls(server)).toHaveLength(1)
    expect(MockEventSource.instances).toHaveLength(1)
    session.stop()
  })

  it('start() twice, and stop() then start(), never hold two streams', async () => {
    const server = createServer()
    const session = newSession(server)
    session.start()
    session.start()
    session.stop()
    session.start()
    await settle()
    expect(MockEventSource.instances.filter((es) => !es.closed)).toHaveLength(1)
    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    session.stop()
    expect(MockEventSource.last.closed).toBe(true)
    expect(session.getState().conn).toBe('idle')
  })
})

describe('criterion 3: the window that is filled', () => {
  beforeEach(() => MockEventSource.reset())

  async function fillQuery(snapshot: Snapshot) {
    MockEventSource.reset()
    const server = createServer({ snapshot })
    const { session } = await connect(server)
    const first = historyCalls(server)[0]
    session.stop()
    return { query: first.query, state: session.getState() }
  }

  it('asks from tick_id - N + 1 with N = debug_history_default_ticks', async () => {
    const { query, state } = await fillQuery(makeSnapshot({ tick_id: 5 }))
    expect(state.historyTicks).toBe(3)
    expect(query.get('from_tick')).toBe('3')
    // The fill reads to the newest record and takes every event name.
    expect(query.has('to_tick')).toBe(false)
    expect(query.getAll('event')).toEqual([])
    expect(query.has('after_seq')).toBe(false)
  })

  it('clamps N to debug_history_max_ticks', async () => {
    const snapshot = makeSnapshot({ tick_id: 50 })
    snapshot.config = { ...snapshot.config, debug_history_default_ticks: 20, debug_history_max_ticks: 10 }
    const { query, state } = await fillQuery(snapshot)
    expect(state.historyTicks).toBe(10)
    expect(state.historyMaxTicks).toBe(10)
    expect(query.get('from_tick')).toBe('41')
  })

  it('never asks for a negative tick', async () => {
    const { query } = await fillQuery(makeSnapshot({ tick_id: 1 }))
    expect(query.get('from_tick')).toBe('0')
    const zero = await fillQuery(makeSnapshot({ tick_id: 0 }))
    expect(zero.query.get('from_tick')).toBe('0')
  })

  it('keeps the limit inside the 1..5000 the endpoint accepts', async () => {
    const { query } = await fillQuery(makeSnapshot())
    const limit = Number(query.get('limit'))
    expect(limit).toBe(HISTORY_PAGE_LIMIT)
    expect(limit).toBeGreaterThanOrEqual(1)
    expect(limit).toBeLessThanOrEqual(5000)
  })

  it('follows next_after_seq until the query has no record left', async () => {
    const events = ['settlement_demand_event', 'posting_entry_event', 'value_transfer_event']
    const total = HISTORY_PAGE_LIMIT * 2 + 500
    const records = Array.from({ length: total }, (_, i) => rec(i + 1, 5, events[i % 3], { n: i + 1 }))
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: total }), records })
    const session = newSession(server)
    session.start()
    await until(() => MockEventSource.instances.length === 1)

    const calls = historyCalls(server)
    expect(calls.map((c) => c.query.get('after_seq'))).toEqual([
      null,
      String(HISTORY_PAGE_LIMIT),
      String(HISTORY_PAGE_LIMIT * 2),
    ])
    // Every page repeats the tick range of the query.
    expect(new Set(calls.map((c) => c.query.get('from_tick')))).toEqual(new Set(['3']))

    const all = [...eventSeqs(session, 'pipeline'), ...eventSeqs(session, 'books'), ...eventSeqs(session, 'accounts')]
    expect(all).toHaveLength(total)
    expect(new Set(all).size).toBe(total)
    for (const log of ['pipeline', 'books', 'accounts'] as const) {
      const list = eventSeqs(session, log)
      expect(list).toEqual([...list].sort((a, b) => a - b))
    }
    session.stop()
  })

  it('applies a filled record as a line, not as the state of the server now', async () => {
    const server = createServer({
      snapshot: makeSnapshot({ tick_id: 5, run_mode: 'paused', speed_multiplier: 1, last_event_seq: 6 }),
      records: [
        rec(1, 5, 'tick_intake_window_opened', { intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }),
        rec(2, 5, 'pause_requested', {}),
        rec(3, 5, 'speed_changed', { previous_multiplier: 1, speed_multiplier: 3 }),
        rec(4, 5, 'command_ack', { command_id: 'abcdefgh-1', accepted: true, target_tick: 5 }),
        rec(5, 5, 'operator_action_ack_event', { action: 'hold', entity_type: 'invoice', entity_id: 'inv_fee_1', accepted: true }),
        rec(6, 5, 'tick_committed', { inter_tick_wait_ms: 500, simulation_date: '2030-03-06', transact_amount: 12 }),
      ],
    })
    const { session } = await connect(server)
    const st = session.getState()
    expect(eventSeqs(session, 'logs')).toEqual([1, 2, 3, 4, 5, 6])
    expect(st.runMode).toBe('paused')
    expect(st.speed).toBe(1)
    expect(st.intakeOpen).toBe(false)
    expect(st.lastAck).toBeNull()
    expect(countdownText(st, Date.now())).toBe('')
    // The last commit the client holds is still known from the fill.
    expect(st.lastCommittedTick).toBe(5)
    expect(st.lastTickSummary).toMatchObject({ tick_id: 5, transact_amount: 12 })
    // A filled acknowledgement is history: it triggers no snapshot read.
    expect(snapshotCalls(server)).toHaveLength(1)
    session.stop()
  })

  it('gives a filled line the tick of its record', async () => {
    const server = createServer({
      snapshot: makeSnapshot({ tick_id: 5 }),
      // `command_ack` has no `tick_id` in its payload: the record's tick counts.
      records: [{ seq: 1, tick_id: 4, event: 'command_ack', data: { command_id: 'c1', accepted: true, target_tick: 5 } }],
    })
    const { session } = await connect(server)
    const line = session.getState().logs.logs.find((e) => e.seq === 1)
    expect(line?.tick).toBe(4)
    session.stop()
  })
})

describe('criterion 3: the seq join', () => {
  beforeEach(() => MockEventSource.reset())

  it('applies an event once when both the fill and the stream deliver it', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    const { session, es } = await connect(server)
    es.emit({ event: 'value_transfer_event', data: { tick_id: 4, transfer_id: 't1', status: 'executed' }, seq: 1 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p1' }, seq: 2 })
    es.emit({ event: 'tick_committed', data: { tick_id: 5 }, seq: 3 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 6, posting_id: 'p2' }, seq: 4 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 6, posting_id: 'p2' }, seq: 4 })
    await settle()
    expect(eventSeqs(session, 'accounts')).toEqual([1])
    expect(eventSeqs(session, 'books')).toEqual([2, 4])
    expect(eventSeqs(session, 'logs')).toEqual([3])
    session.stop()
  })

  it('does not skip an event emitted between the fill and the stream opening', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    const session = newSession(server)
    session.start()
    await settle()
    const es = MockEventSource.last
    expect(historyCalls(server)).toHaveLength(1)

    // Emitted after the fill was read and before the stream was accepted: no
    // subscriber received them, only the history store has them.
    server.records.push(rec(4, 5, 'value_transfer_event', { transfer_id: 't2', status: 'executed' }))
    server.records.push(rec(5, 5, 'settlement_demand_event', { settlement_demand_id: 'd1' }))
    server.snapshot = makeSnapshot({ last_event_seq: 5 })

    es.open()
    await settle()
    es.emit({ event: 'value_transfer_event', data: { tick_id: 5, transfer_id: 't3', status: 'executed' }, seq: 6 })
    await settle()

    expect(eventSeqs(session, 'accounts')).toEqual([1, 4, 6])
    expect(eventSeqs(session, 'pipeline')).toEqual([5])
    // The catch-up asks only for what is newer than the fill.
    const join = historyCalls(server)[1]
    expect(join.query.get('after_seq')).toBe('3')
    expect(join.query.get('from_tick')).toBe('3')
    expect(session.getState().conn).toBe('live')
    session.stop()
  })

  it('holds stream envelopes until the catch-up is applied, then applies them in order, each once', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    const session = newSession(server)
    session.start()
    await settle()
    const es = MockEventSource.last

    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    es.open()
    // The stream is open; these wait for the catch-up.
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p5' }, seq: 5 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p6' }, seq: 6 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p7' }, seq: 7 })
    await settle()
    expect(eventSeqs(session, 'books')).toEqual([2])
    expect(session.getState().conn).toBe('connecting')

    // The catch-up holds 4 (missed by the stream) and 5 (also on the stream).
    gate.resolve({
      body: historyBody([
        rec(4, 5, 'posting_entry_event', { posting_id: 'p4' }),
        rec(5, 5, 'posting_entry_event', { posting_id: 'p5' }),
      ]),
    })
    await settle()
    expect(eventSeqs(session, 'books')).toEqual([2, 4, 5, 6, 7])
    expect(session.getState().conn).toBe('live')
    session.stop()
  })

  it('applies an envelope delivered before the stream reported open', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    const session = newSession(server)
    session.start()
    await settle()
    const es = MockEventSource.last
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p4' }, seq: 4 })
    es.open()
    await settle()
    expect(eventSeqs(session, 'books')).toEqual([2, 4])
    session.stop()
  })

  it('a stream lost before the join finished leaves its waiting envelopes to the next connect, so the gap is not skipped', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    const session = newSession(server)
    session.start()
    await settle()
    const es = MockEventSource.last
    // Seq 4 is emitted before the stream is accepted: only the history has it.
    server.records.push(rec(4, 5, 'posting_entry_event', { posting_id: 'p4' }))
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    es.open()
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p5' }, seq: 5 })
    es.fail()
    await settle()
    expect(session.getState().conn).toBe('waiting')
    // Seq 5 was not applied over the gap: applied now, it would make seq 4 look
    // already applied to the next fill.
    expect(eventSeqs(session, 'books')).toEqual([2])

    gate.resolve({ body: historyBody([]) })
    delete server.handlers['GET /history/events']
    server.records.push(rec(5, 5, 'posting_entry_event', { posting_id: 'p5' }))
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(eventSeqs(session, 'books')).toEqual([2, 4, 5])
    session.stop()
  })

  it('reads the snapshot again when the fill holds events newer than the snapshot it read', async () => {
    // The snapshot is read at tick 5. Tick 6 commits, and its state_snapshot
    // is emitted, before the fill is read and before the stream opens: the
    // fill carries the tick-6 events, and no stream envelope will ever carry
    // the tick-6 snapshot (spec 52: a recorded event with a `seq` above
    // `last_event_seq` is not yet in that snapshot).
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 3 }), records: baseRecords() })
    server.handlers['GET /snapshot'] = () => {
      const body = server.snapshot
      delete server.handlers['GET /snapshot']
      server.records.push(rec(4, 6, 'value_transfer_event', { transfer_id: 't6', status: 'executed' }))
      server.records.push(rec(5, 6, 'tick_committed', { simulation_date: '2030-03-07' }))
      server.snapshot = makeSnapshot({ tick_id: 6, simulation_date: '2030-03-07', run_mode: 'paused', last_event_seq: 5 })
      return { body }
    }
    const { session } = await connect(server)
    const st = session.getState()
    expect(eventSeqs(session, 'accounts')).toEqual([1, 4])
    expect(st.lastCommittedTick).toBe(6)
    // Current state is the snapshot of the tick the lists show.
    expect(st.tickId).toBe(6)
    expect(st.snapshot?.tick_id).toBe(6)
    expect(st.simulationDate).toBe('2030-03-07')
    expect(st.resetCount).toBe(0)
    session.stop()
  })

  it('reads the snapshot again when the catch-up found events of the gap', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 3 }), records: baseRecords() })
    const session = newSession(server)
    session.start()
    await settle()
    server.records.push(rec(4, 6, 'tick_committed', {}))
    server.snapshot = makeSnapshot({ tick_id: 6, last_event_seq: 4 })
    MockEventSource.last.open()
    await settle()
    expect(session.getState().tickId).toBe(6)
    expect(snapshotCalls(server)).toHaveLength(2)
    expect(session.getState().resetCount).toBe(0)
    session.stop()
  })

  it('ignores a stream frame that is not a JSON envelope', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    const { session, es } = await connect(server)
    const before = session.getState().logs.logs.length
    es.onmessage?.({ data: 'not json' })
    es.onmessage?.({ data: '42' })
    es.onmessage?.({ data: 'null' })
    await settle()
    expect(session.getState().logs.logs).toHaveLength(before)
    expect(session.getState().conn).toBe('live')
    session.stop()
  })
})

describe('criterion 3: a history response for another world generation', () => {
  beforeEach(() => MockEventSource.reset())

  it('is discarded and the snapshot is read again', async () => {
    const good = baseRecords()
    const server = createServer({
      snapshot: makeSnapshot({ last_event_seq: 3 }),
      records: [rec(1, 5, 'value_transfer_event', { transfer_id: 'other-world', status: 'executed' })],
    })
    server.historyGeneration = 4
    let reads = 0
    server.handlers['GET /snapshot'] = () => {
      reads += 1
      if (reads === 2) {
        // By the second read the server answers for the world of the snapshot.
        server.historyGeneration = null
        server.records = good
      }
      return { body: server.snapshot }
    }
    const { session } = await connect(server)

    expect(server.calls.slice(0, 4).map((c) => c.path)).toEqual([
      '/snapshot',
      '/history/events',
      '/snapshot',
      '/history/events',
    ])
    const transfers = session.getState().logs.accounts
    expect(transfers.map((e) => e.data?.transfer_id)).toEqual(['t1'])
    expect(eventSeqs(session, 'books')).toEqual([2])
    expect(notices(session).some((t) => /discarded/.test(t) && /generation 4/.test(t))).toBe(true)
    expect(session.getState().conn).toBe('live')
    expect(session.getState().resetCount).toBe(0)
    session.stop()
  })

  it('a world that restarted between the fill and the stream opening is read again, its history included', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 3 }), records: baseRecords() })
    const session = newSession(server)
    session.start()
    await settle()
    expect(eventSeqs(session, 'accounts')).toEqual([1])

    // Reload, then one tick of the new world, all before the stream is
    // accepted: no stream envelope will carry any of it. Seq 1 of the new
    // generation is `world_restarted`, which is never recorded.
    server.snapshot = makeSnapshot({ tick_id: 1, world_generation: 1, run_mode: 'paused', last_event_seq: 4 })
    server.records = [
      rec(2, 1, 'tick_intake_window_opened', { intake_window_ms: 0, tick_wall_clock_base_ms: 0 }),
      rec(3, 1, 'posting_entry_event', { posting_id: 'new-world-1' }),
      rec(4, 1, 'tick_committed', {}),
    ]
    const es = MockEventSource.last
    es.open()
    es.emit({ event: 'posting_entry_event', data: { tick_id: 2, posting_id: 'new-world-live' }, seq: 6 })
    await settle()

    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.worldGeneration).toBe(1)
    expect(st.tickId).toBe(1)
    expect(st.resetCount).toBe(1)
    // Nothing of the old world is left, and nothing of the new one is skipped.
    expect(st.logs.accounts).toEqual([])
    expect(st.logs.books.map((e) => e.data?.posting_id)).toEqual(['new-world-1', 'new-world-live'])
    expect(st.logs.logs.filter((e) => e.event === 'tick_committed').map((e) => e.tick)).toEqual([1])
    session.stop()
  })

  it('a snapshot read that fails after a discarded catch-up is logged and the session still goes live', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 3 }), records: baseRecords() })
    const session = newSession(server)
    session.start()
    await settle()
    // By the time the stream opens the history answers for another world and
    // the snapshot cannot be read.
    server.historyGeneration = 2
    server.handlers['GET /snapshot'] = () => ({ status: 503, body: {} })
    const es = MockEventSource.last
    es.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(notices(session).some((t) => /history join discarded/.test(t) && /generation 2/.test(t))).toBe(true)
    expect(notices(session).some((t) => /snapshot read failed/.test(t) && /503/.test(t))).toBe(true)
    // What the fill showed stays, and the live stream is applied.
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p4' }, seq: 4 })
    await settle()
    expect(eventSeqs(session, 'books')).toEqual([2, 4])
    session.stop()
  })

  it('still goes live after three mismatches, holding nothing of the other world', async () => {
    const server = createServer({
      snapshot: makeSnapshot({ last_event_seq: 3 }),
      records: [rec(1, 5, 'value_transfer_event', { transfer_id: 'other-world', status: 'executed' })],
    })
    server.historyGeneration = 9
    const session = newSession(server)
    session.start()
    await until(() => MockEventSource.instances.length === 1)

    // Three fill attempts, each on a fresh snapshot, then the stream.
    expect(server.calls.map((c) => c.path)).toEqual([
      '/snapshot',
      '/history/events',
      '/snapshot',
      '/history/events',
      '/snapshot',
      '/history/events',
    ])
    expect(MockEventSource.instances).toHaveLength(1)
    const es = MockEventSource.last
    es.open()
    await until(() => session.getState().conn === 'live')

    expect(session.getState().logs.accounts).toHaveLength(0)
    expect(notices(session).filter((t) => /discarded/.test(t)).length).toBeGreaterThanOrEqual(2)
    // The live stream still works.
    es.emit({ event: 'value_transfer_event', data: { tick_id: 5, transfer_id: 'live', status: 'executed' }, seq: 4 })
    await settle()
    expect(session.getState().logs.accounts.map((e) => e.data?.transfer_id)).toEqual(['live'])
    session.stop()
  })
})

describe('criterion 3: a failed history request', () => {
  beforeEach(() => MockEventSource.reset())

  it('is logged as a notice with its reason and the session still goes live', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    server.handlers['GET /history/events'] = () => ({
      status: 400,
      body: { detail: { rejection_reason: 'invalid_tick_range' } },
    })
    const { session, es } = await connect(server)

    expect(session.getState().conn).toBe('live')
    const failed = session.getState().logs.logs.find((e) => e.event === null && /history fill failed/.test(e.text))
    expect(failed).toBeDefined()
    expect(failed?.text).toMatch(/HTTP 400/)
    expect(failed?.text).toMatch(/invalid_tick_range/)
    expect(failed?.tone).toBe('alert')
    // The snapshot still gives current state.
    expect(session.getState().snapshot?.tick_id).toBe(5)

    es.emit({ event: 'posting_entry_event', data: { tick_id: 6, posting_id: 'p9' }, seq: 9 })
    await settle()
    expect(eventSeqs(session, 'books')).toEqual([9])
    session.stop()
  })

  it('a network failure of the fill is survived, and the catch-up fills what the fill could not', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    server.handlers['GET /history/events'] = () => {
      throw new TypeError('network down')
    }
    const session = newSession(server)
    session.start()
    await settle()
    expect(notices(session).some((t) => /history fill failed/.test(t) && /network down/.test(t))).toBe(true)
    expect(MockEventSource.instances).toHaveLength(1)

    delete server.handlers['GET /history/events']
    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(eventSeqs(session, 'accounts')).toEqual([1])
    expect(eventSeqs(session, 'books')).toEqual([2])
    session.stop()
  })

  it('a history request that never answers does not hold the attempt beyond the connect timeout', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    // A fetch that honours the abort signal, as the browser's does.
    const hanging = ((input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).startsWith('/history/events')) {
        server.calls.push({ method: 'GET', url: String(input), path: '/history/events', query: new URLSearchParams(), body: null })
        return new Promise<Response>((_, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
        })
      }
      return server.fetch(input, init)
    }) as typeof fetch
    const session = newSession(server, { fetch: hanging, connectTimeoutMs: 40 })
    session.start()
    // Spec 52 §Manual reconnect: the attempt has a bounded connect timeout.
    await until(() => MockEventSource.instances.length === 1)
    expect(notices(session).some((t) => /history fill failed/.test(t) && /timed out/.test(t))).toBe(true)
    // The catch-up after the stream opened is bounded in the same way.
    MockEventSource.last.open()
    await until(() => session.getState().conn === 'live')
    expect(notices(session).some((t) => /history join failed/.test(t) && /timed out/.test(t))).toBe(true)
    session.stop()
  })
})

describe('criterion 3: events that are never recorded are never taken for duplicates', () => {
  beforeEach(() => MockEventSource.reset())

  async function live() {
    const records = Array.from({ length: 40 }, (_, i) => rec(i + 1, 5, 'posting_entry_event', { posting_id: `p${i + 1}` }))
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 40 }), records })
    const connected = await connect(server)
    return { server, ...connected }
  }

  it('applies a state_snapshot whatever its own seq', async () => {
    const { session, es } = await live()
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 40 }), seq: 2 })
    await settle()
    expect(session.getState().tickId).toBe(6)
    session.stop()
  })

  it('applies server_shutdown and world_restart_failed with a seq at or below the last applied one', async () => {
    const { session, es } = await live()
    es.emit({ event: 'server_shutdown', data: { reason: 'config_reload_restart', reconnect_after_ms: 2000, will_restart: true }, seq: 40 })
    await settle()
    expect(session.getState().runMode).toBe('shutting_down')
    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_requested' }, seq: 12 })
    await settle()
    expect(session.getState().runMode).toBe('restarting')
    expect(session.getState().banner).not.toBeNull()
    es.emit({ event: 'world_restart_failed', data: { world_generation: 1, error_codes: ['E_X'], rejection_reason: 'bad' }, seq: 13 })
    await settle()
    expect(session.getState().banner).toBeNull()
    expect(session.getState().logs.logs.filter((e) => e.event === 'world_restart_failed')).toHaveLength(1)
    session.stop()
  })

  it('applies world_restarted (seq 1 of the new generation) and the low seqs that follow it', async () => {
    const { session, es } = await live()
    es.emit({ event: 'server_shutdown', data: { reason: 'config_reload_restart', reconnect_after_ms: 2000, will_restart: true }, seq: 41 })
    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_requested' }, seq: 42 })
    const fresh = makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0 })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: fresh }, seq: 1 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 1 }), seq: 2 })
    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 1, intake_window_ms: 0, tick_wall_clock_base_ms: 0 }, seq: 3 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 1, posting_id: 'new-world' }, seq: 4 })
    await settle()
    const st = session.getState()
    expect(st.worldGeneration).toBe(1)
    expect(st.resetCount).toBe(1)
    expect(st.logs.books.map((e) => e.data?.posting_id)).toEqual(['new-world'])
    expect(st.logs.logs.filter((e) => e.event === 'world_restarted')).toHaveLength(1)
    expect(st.logs.logs.some((e) => e.event === 'tick_intake_window_opened')).toBe(true)
    session.stop()
  })

  it('applies lifecycle events and newer snapshots that waited during the join; drops only an older snapshot', async () => {
    const records = Array.from({ length: 5 }, (_, i) => rec(i + 1, 5, 'posting_entry_event', { posting_id: `p${i + 1}` }))
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 5 }), records })
    const session = newSession(server)
    session.start()
    await settle()
    const es = MockEventSource.last
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    es.open()
    // Older than the snapshot already applied: adds nothing.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 4, last_event_seq: 2 }), seq: 3 })
    es.emit({ event: 'tick_committed', data: { tick_id: 6 }, seq: 6 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 6 }), seq: 7 })
    es.emit({ event: 'server_shutdown', data: { reason: 'manual_shutdown', reconnect_after_ms: 2000, will_restart: false }, seq: 2 })
    gate.resolve({ body: historyBody([]) })
    await settle()
    const st = session.getState()
    expect(st.resetCount).toBe(0)
    expect(st.tickId).toBe(6)
    expect(eventSeqs(session, 'books')).toEqual([1, 2, 3, 4, 5])
    expect(st.logs.logs.filter((e) => e.event === 'tick_committed')).toHaveLength(1)
    expect(st.logs.logs.filter((e) => e.event === 'server_shutdown')).toHaveLength(1)
    expect(st.runMode).toBe('shutting_down')
    session.stop()
  })

  // Audit "join-close-lifecycle-seq-skip". Lifecycle events are never recorded
  // (spec 52 §History store), so their `seq` is no mark of what was applied:
  // recorded events below it may still be missing (criterion 3: "No event
  // between the fill and the live stream is skipped").
  it('lifecycle events seen when a stream is lost during the join do not hide the recorded events below them', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    const session = newSession(server)
    session.start()
    await settle()
    const es = MockEventSource.last
    expect(eventSeqs(session, 'books')).toEqual([2])
    // Seq 4 is recorded before the stream is accepted: only the history has it.
    server.records.push(rec(4, 5, 'posting_entry_event', { posting_id: 'p4' }))
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    es.open()
    // While the catch-up is in flight: one more recorded event, then a reload
    // that is announced and fails, then the stream is lost.
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p5' }, seq: 5 })
    es.emit({ event: 'server_shutdown', data: { reason: 'config_reload_restart', reconnect_after_ms: 2000, will_restart: true }, seq: 6 })
    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_requested' }, seq: 7 })
    es.emit({ event: 'world_restart_failed', data: { world_generation: 1, error_codes: ['E_WORLD_MISSING_POP'], rejection_reason: 'no pops' }, seq: 8 })
    es.fail()
    await settle()
    expect(session.getState().conn).toBe('waiting')
    // The lifecycle events were applied: no later fill would carry them.
    for (const name of ['server_shutdown', 'world_restarting', 'world_restart_failed']) {
      expect(session.getState().logs.logs.filter((e) => e.event === name)).toHaveLength(1)
    }
    expect(eventSeqs(session, 'books')).toEqual([2])

    // The late catch-up answer belongs to a stream that is gone.
    gate.resolve({ body: historyBody([]) })
    delete server.handlers['GET /history/events']
    await settle()
    // The same world: the reload failed. Its history holds seq 1..5; seq 6..8
    // were emitted and not recorded.
    server.records.push(rec(5, 5, 'posting_entry_event', { posting_id: 'p5' }))
    server.snapshot = makeSnapshot({ last_event_seq: 8 })
    session.reconnect()
    await settle()
    const next = MockEventSource.last
    next.open()
    await settle()

    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(0)
    // Seq 4 and 5 are below the lifecycle seq 8 and were never applied.
    expect(eventSeqs(session, 'books')).toEqual([2, 4, 5])
    expect(st.logs.books.map((e) => e.data?.posting_id)).toEqual(['p1', 'p4', 'p5'])
    expect(eventSeqs(session, 'accounts')).toEqual([1])
    expect(st.logs.logs.filter((e) => e.event === 'tick_committed').map((e) => e.seq)).toEqual([3])
    // The join still holds: a repeat is skipped, the next event is applied.
    next.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p5' }, seq: 5 })
    next.emit({ event: 'posting_entry_event', data: { tick_id: 6, posting_id: 'p9' }, seq: 9 })
    await settle()
    expect(eventSeqs(session, 'books')).toEqual([2, 4, 5, 9])
    session.stop()
  })

  it('after world_restarted the new generation is joined from its seq 2, each event once, also across a reconnect', async () => {
    const { server, session, es } = await live()
    es.emit({ event: 'server_shutdown', data: { reason: 'config_reload_restart', reconnect_after_ms: 2000, will_restart: true }, seq: 41 })
    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_requested' }, seq: 42 })
    const fresh = makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0 })
    // Seq 1 of the new generation is `world_restarted`; its first recorded
    // event is seq 2.
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: fresh }, seq: 1 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 1, posting_id: 'n2' }, seq: 2 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 1, posting_id: 'n2' }, seq: 2 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 1, posting_id: 'n3' }, seq: 3 })
    await settle()
    expect(session.getState().resetCount).toBe(1)
    expect(session.getState().worldGeneration).toBe(1)
    expect(session.getState().logs.books.map((e) => e.data?.posting_id)).toEqual(['n2', 'n3'])

    // The stream is lost and found again in the same new world: seq 4 was
    // recorded meanwhile. Nothing resets, nothing repeats, nothing is skipped.
    es.fail()
    await settle()
    server.snapshot = makeSnapshot({ tick_id: 1, world_generation: 1, last_event_seq: 4 })
    server.records = [
      rec(2, 1, 'posting_entry_event', { posting_id: 'n2' }),
      rec(3, 1, 'posting_entry_event', { posting_id: 'n3' }),
      rec(4, 1, 'posting_entry_event', { posting_id: 'n4' }),
    ]
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(1)
    expect(st.logs.books.map((e) => e.data?.posting_id)).toEqual(['n2', 'n3', 'n4'])
    session.stop()
  })

  it('sees a server_shutdown that waited when the stream closes before the join finished', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    const session = newSession(server)
    session.start()
    await settle()
    const es = MockEventSource.last
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    es.open()
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p4' }, seq: 4 })
    es.emit({ event: 'server_shutdown', data: { reason: 'manual_shutdown', reconnect_after_ms: 60_000, will_restart: true }, seq: 5 })
    es.fail()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('waiting')
    // An expected close: the hint is used and nothing is reported as a failure.
    expect(st.banner?.tone).toBe('warning')
    expect(notices(session).some((t) => /unexpected/i.test(t))).toBe(false)
    // The late catch-up answer belongs to a stream that is gone.
    gate.resolve({ body: historyBody([rec(4, 5, 'posting_entry_event', { posting_id: 'p4' })]) })
    await settle()
    expect(session.getState().conn).toBe('waiting')
    expect(MockEventSource.instances).toHaveLength(1)
    session.stop()
  })
})
