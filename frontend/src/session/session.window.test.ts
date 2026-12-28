// Handoff 93 criterion 13: the history window, the line cap, Older and Live
// (spec 60 §TUI history window, incl. Stage 3; §Web client, Session and
// history). The ids below are fixture data of an invented world.

import { beforeEach, describe, expect, it } from 'vitest'
import { SECTION_EVENTS } from '../format'
import { LINE_CAP, LOG_IDS, oldestHeldTick, olderState, retainedFromEstimate } from './session'
import type { Session } from './session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, rec, settle } from '../test/harness'
import type { MockServer } from '../test/harness'
import type { HistoryRecord, LogId, Snapshot } from '../types'

/** The event each list is fed with in these tests. */
const FEED: Record<LogId, string> = {
  pipeline: 'settlement_demand_event',
  books: 'posting_entry_event',
  accounts: 'value_transfer_event',
  logs: 'action_outcome',
}

const ticksOf = (session: Session, log: LogId) => session.getState().logs[log].map((e) => e.tick)
const tickSet = (session: Session, log: LogId) => [...new Set(ticksOf(session, log))].sort((a, b) => a - b)
const eventTicks = (session: Session, log: LogId) => [
  ...new Set(
    session
      .getState()
      .logs[log].filter((e) => e.event === FEED[log])
      .map((e) => e.tick),
  ),
]
const notices = (session: Session) =>
  session
    .getState()
    .logs.logs.filter((e) => e.event === null)
    .map((e) => e.text)
const olderCalls = (server: MockServer) => server.callsTo('GET', '/history/events').filter((c) => c.query.has('to_tick'))

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => {
    resolve = r
  })
  return { promise, resolve }
}

/** One line per list per tick for ticks `from..to`, then the commit. */
function history(from: number, to: number): HistoryRecord[] {
  const out: HistoryRecord[] = []
  let seq = 0
  for (let tick = from; tick <= to; tick++) {
    for (const log of LOG_IDS) out.push(rec(++seq, tick, FEED[log], { n: `${log}-${tick}` }))
    out.push(rec(++seq, tick, 'tick_committed', {}))
  }
  return out
}

function snapshotAt(tick: number, lastSeq: number, config: Snapshot['config'] = {}): Snapshot {
  const snap = makeSnapshot({ tick_id: tick, last_event_seq: lastSeq })
  snap.config = { ...snap.config, ...config }
  return snap
}

/** A session at tick 10 on a server that retains ticks 0..10. N = 3. */
async function atTick10(config: Snapshot['config'] = {}) {
  const records = history(0, 10)
  const server = createServer({ snapshot: snapshotAt(10, records.length, config), records })
  const { session, es } = await connect(server)
  let seq = records.length
  /** Emit one line per list for a tick, then its commit, on the stream. */
  const liveTick = (tick: number) => {
    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: tick, intake_window_ms: 0, tick_wall_clock_base_ms: 0 }, seq: ++seq })
    for (const log of LOG_IDS) es.emit({ event: FEED[log], data: { tick_id: tick, n: `${log}-${tick}` }, seq: ++seq })
    es.emit({ event: 'tick_committed', data: { tick_id: tick, inter_tick_wait_ms: 0 }, seq: ++seq })
  }
  return { server, session, es, liveTick, nextSeq: () => ++seq }
}

describe('criterion 13: the window', () => {
  beforeEach(() => MockEventSource.reset())

  it('takes its depth from debug_history_default_ticks, clamped to debug_history_max_ticks', async () => {
    const plain = await atTick10()
    expect(plain.session.getState().historyTicks).toBe(3)
    expect(plain.session.getState().historyMaxTicks).toBe(10)
    plain.session.stop()

    MockEventSource.reset()
    const clamped = await atTick10({ debug_history_default_ticks: 9, debug_history_max_ticks: 2 })
    expect(clamped.session.getState().historyTicks).toBe(2)
    for (const log of LOG_IDS) expect(eventTicks(clamped.session, log)).toEqual([9, 10])
    clamped.session.stop()
  })

  it('holds the last N ticks after the fill', async () => {
    const { session } = await atTick10()
    for (const log of LOG_IDS) expect(eventTicks(session, log)).toEqual([8, 9, 10])
    session.stop()
  })

  it('when tick T commits, entries of ticks <= T - N leave every list', async () => {
    const { session, liveTick } = await atTick10()
    liveTick(11)
    await settle()
    // T = 11, N = 3: ticks <= 8 leave; 9, 10, 11 stay.
    for (const log of LOG_IDS) {
      expect(eventTicks(session, log)).toEqual([9, 10, 11])
      expect(Math.min(...ticksOf(session, log))).toBe(9)
    }
    liveTick(12)
    liveTick(13)
    await settle()
    for (const log of LOG_IDS) {
      expect(eventTicks(session, log)).toEqual([11, 12, 13])
      expect(Math.min(...ticksOf(session, log))).toBe(11)
    }
    expect(session.getState().lastCommittedTick).toBe(13)
    session.stop()
  })

  it('does not trim before the commit: a tick in progress drops nothing', async () => {
    const { session, es, nextSeq } = await atTick10()
    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 11, intake_window_ms: 0, tick_wall_clock_base_ms: 0 }, seq: nextSeq() })
    es.emit({ event: FEED.pipeline, data: { tick_id: 11 }, seq: nextSeq() })
    await settle()
    expect(eventTicks(session, 'pipeline')).toEqual([8, 9, 10, 11])
    session.stop()
  })

  it('keeps the work bounded: the lists do not grow with the ticks received', async () => {
    const { session, liveTick } = await atTick10()
    for (let tick = 11; tick <= 60; tick++) liveTick(tick)
    await settle()
    for (const log of ['pipeline', 'books', 'accounts'] as const) {
      expect(session.getState().logs[log]).toHaveLength(3)
      expect(tickSet(session, log)).toEqual([58, 59, 60])
    }
    expect(tickSet(session, 'logs')).toEqual([58, 59, 60])
    session.stop()
  })

  it('a client notice belongs to the tick that was current when it was written', async () => {
    const { session, es, liveTick, nextSeq } = await atTick10()
    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 11, intake_window_ms: 0, tick_wall_clock_base_ms: 0 }, seq: nextSeq() })
    await settle()
    // A control writes a client notice; tick 11 is in progress.
    await session.control('pause')
    const notice = session.getState().logs.logs.find((e) => e.event === null && e.text.startsWith('pause:'))
    expect(notice).toBeDefined()
    expect(notice?.seq).toBeNull()
    expect(notice?.data).toBeNull()
    expect(notice?.tick).toBe(11)
    const has = () => session.getState().logs.logs.some((e) => e.id === notice?.id)

    es.emit({ event: 'tick_committed', data: { tick_id: 11, inter_tick_wait_ms: 0 }, seq: nextSeq() })
    liveTick(12)
    liveTick(13)
    await settle()
    // T = 13: ticks <= 10 left; the notice of tick 11 is still in the window.
    expect(has()).toBe(true)
    liveTick(14)
    await settle()
    // T = 14: ticks <= 11 leave, the notice with them.
    expect(has()).toBe(false)
    session.stop()
  })

  it('the connection notices written at connect belong to the snapshot tick', async () => {
    const { session } = await atTick10()
    const client = session.getState().logs.logs.filter((e) => e.event === null)
    expect(client.length).toBeGreaterThan(0)
    expect(client.every((e) => e.tick === 10)).toBe(true)
    session.stop()
  })

  it('connecting while a tick is in progress leaves no entry behind when its window passes', async () => {
    // The snapshot is of tick 10; tick 11 is in progress and its first
    // events are already recorded, so the fill carries them.
    const records = history(8, 10)
    let seq = records.length
    records.push(rec(++seq, 11, 'tick_intake_window_opened', { intake_window_ms: 0, tick_wall_clock_base_ms: 0 }))
    records.push(rec(++seq, 11, FEED.logs, { n: 'logs-11' }))
    const server = createServer({ snapshot: snapshotAt(10, 15), records })
    const { session, es } = await connect(server)
    // The notices written at connect belong to the tick in progress.
    const client = session.getState().logs.logs.filter((e) => e.event === null)
    expect(client.length).toBeGreaterThan(0)
    expect(client.every((e) => e.tick === 11)).toBe(true)

    es.emit({ event: 'tick_committed', data: { tick_id: 11, inter_tick_wait_ms: 0 }, seq: ++seq })
    for (const tick of [12, 13, 14]) {
      es.emit({ event: 'tick_intake_window_opened', data: { tick_id: tick, intake_window_ms: 0, tick_wall_clock_base_ms: 0 }, seq: ++seq })
      es.emit({ event: 'tick_committed', data: { tick_id: tick, inter_tick_wait_ms: 0 }, seq: ++seq })
      await settle()
      // T commits: no entry of a tick <= T - N is left, wherever it sits.
      expect(Math.min(...ticksOf(session, 'logs'))).toBe(tick - 2)
    }
    session.stop()
  })

  it('after a reconnect to the same world, lines that left the window while away leave at once', async () => {
    const { server, session, es } = await atTick10()
    es.fail()
    await settle()
    expect(session.getState().conn).toBe('waiting')
    // The server ran on to tick 14 while this session had no stream.
    const records = history(0, 14)
    server.records = records
    server.snapshot = snapshotAt(14, records.length)
    session.reconnect()
    await settle()
    // The fill is applied; the stream is not accepted yet and no commit has
    // arrived on it. T = 14, N = 3: nothing of a tick <= 11 is left.
    expect(session.getState().conn).toBe('connecting')
    expect(session.getState().resetCount).toBe(0)
    for (const log of LOG_IDS) {
      expect(eventTicks(session, log)).toEqual([12, 13, 14])
      expect(Math.min(...ticksOf(session, log))).toBe(12)
    }
    session.stop()
  })

  it('a dropped selected line clears its selection; a kept one stays selected', async () => {
    const { session, liveTick } = await atTick10()
    const pipeline = session.getState().logs.pipeline
    const leaving = pipeline.find((e) => e.tick === 8)
    const staying = session.getState().logs.books.find((e) => e.tick === 10)
    expect(leaving && staying).toBeTruthy()
    session.select('pipeline', leaving?.id ?? null)
    session.select('books', staying?.id ?? null)
    liveTick(11)
    await settle()
    expect(session.getState().ui.selected.pipeline).toBeNull()
    expect(session.getState().ui.selected.books).toBe(staying?.id)
    // The selection still names the same line, with its payload.
    const still = session.getState().logs.books.find((e) => e.id === staying?.id)
    expect(still?.data).toMatchObject({ n: 'books-10' })
    session.stop()
  })
})

describe('criterion 13: the line cap', () => {
  beforeEach(() => MockEventSource.reset())

  it('is 2000 per list', async () => {
    const { session } = await atTick10()
    expect(LINE_CAP).toBe(2000)
    expect(session.getState().lineCap).toBe(2000)
    session.stop()
  })

  it('drops the oldest lines first, even inside the window', async () => {
    const server = createServer({ snapshot: snapshotAt(10, 0) })
    const { session, es } = await connect(server)
    const total = LINE_CAP + 5
    for (let i = 1; i <= total; i++) es.emit({ event: FEED.pipeline, data: { tick_id: 10, n: i }, seq: i })
    es.emit({ event: FEED.books, data: { tick_id: 10 }, seq: total + 1 })
    await settle()
    const pipeline = session.getState().logs.pipeline
    expect(pipeline).toHaveLength(LINE_CAP)
    // All of one tick, all inside the window: the five oldest still went.
    expect(pipeline[0].seq).toBe(6)
    expect(pipeline[LINE_CAP - 1].seq).toBe(total)
    expect(pipeline.every((e) => e.tick === 10)).toBe(true)
    // The cap is per list.
    expect(session.getState().logs.books).toHaveLength(1)
    session.stop()
  })

  it('a selected line that the cap drops clears its selection', async () => {
    const server = createServer({ snapshot: snapshotAt(10, 0) })
    const { session, es } = await connect(server)
    es.emit({ event: FEED.accounts, data: { tick_id: 10, n: 1 }, seq: 1 })
    es.emit({ event: FEED.accounts, data: { tick_id: 10, n: 2 }, seq: 2 })
    await settle()
    const [first, second] = session.getState().logs.accounts
    session.select('accounts', first.id)
    for (let i = 3; i <= LINE_CAP; i++) es.emit({ event: FEED.accounts, data: { tick_id: 10, n: i }, seq: i })
    await settle()
    expect(session.getState().ui.selected.accounts).toBe(first.id)
    es.emit({ event: FEED.accounts, data: { tick_id: 10 }, seq: LINE_CAP + 1 })
    await settle()
    expect(session.getState().ui.selected.accounts).toBeNull()
    session.select('accounts', second.id)
    es.emit({ event: FEED.accounts, data: { tick_id: 10 }, seq: LINE_CAP + 2 })
    await settle()
    expect(session.getState().ui.selected.accounts).toBeNull()
    session.stop()
  })
})

describe('criterion 13: Older', () => {
  beforeEach(() => MockEventSource.reset())

  for (const log of LOG_IDS) {
    it(`${log}: fetches the N ticks before the oldest held tick, with that list's event names only, and places them above`, async () => {
      const { server, session } = await atTick10()
      const before = session.getState().logs[log].map((e) => e.id)
      expect(oldestHeldTick(session.getState(), log)).toBe(8)
      expect(olderState(session.getState(), log)).toEqual({ enabled: true, note: 'Older fetches ticks 5–7' })

      await session.older(log)
      const calls = olderCalls(server)
      expect(calls).toHaveLength(1)
      expect(calls[0].query.get('from_tick')).toBe('5')
      expect(calls[0].query.get('to_tick')).toBe('7')
      expect(calls[0].query.getAll('event')).toEqual([...SECTION_EVENTS[log]])

      const st = session.getState()
      const list = st.logs[log]
      const fetched = st.older[log].fetchedLines
      expect(fetched).toBeGreaterThan(0)
      expect(st.older[log].fetchedOldestTick).toBe(5)
      expect(st.older[log].busy).toBe(false)
      // The block sits above the lines the list already had, in seq order.
      const block = list.slice(0, fetched)
      expect([...new Set(block.map((e) => e.tick))]).toEqual([5, 6, 7])
      expect(block.map((e) => e.seq)).toEqual([...block.map((e) => e.seq)].sort((a, b) => Number(a) - Number(b)))
      const rest = list.slice(fetched).map((e) => e.id)
      expect(rest.slice(0, before.length)).toEqual(before)
      // Fetched lines carry their payload for the detail pane, like live lines.
      expect(block.every((e) => e.event !== null && e.data !== null && e.text.length > 0)).toBe(true)
      expect(block.some((e) => e.data?.n === `${log}-6`)).toBe(true)
      expect(new Set(list.map((e) => e.id)).size).toBe(list.length)
      // Only this list was touched.
      for (const other of LOG_IDS) {
        if (other !== log) expect(st.older[other]).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
      }
      session.stop()
    })
  }

  it('leaves out records of other lists even when the server returns them', async () => {
    const { server, session } = await atTick10()
    server.handlers['GET /history/events'] = () => ({
      body: {
        world_generation: 0,
        retained_from_tick: 0,
        retained_to_tick: 10,
        events: [rec(900, 6, FEED.books, { n: 'stray' }), rec(901, 6, FEED.accounts, { n: 'wanted' })],
        next_after_seq: null,
      },
    })
    await session.older('accounts')
    const st = session.getState()
    expect(st.older.accounts.fetchedLines).toBe(1)
    expect(st.logs.accounts[0].data).toMatchObject({ n: 'wanted' })
    expect(st.logs.books.some((e) => e.data?.n === 'stray')).toBe(false)
    session.stop()
  })

  it('a second Older goes one block further back', async () => {
    const { server, session } = await atTick10()
    await session.older('books')
    expect(olderState(session.getState(), 'books').note).toMatch(/^Older fetches ticks 2–4/)
    await session.older('books')
    const calls = olderCalls(server)
    expect(calls.map((c) => [c.query.get('from_tick'), c.query.get('to_tick')])).toEqual([
      ['5', '7'],
      ['2', '4'],
    ])
    expect(eventTicks(session, 'books')).toEqual([2, 3, 4, 5, 6, 7, 8, 9, 10])
    expect(session.getState().older.books.fetchedLines).toBe(6)
    expect(session.getState().older.books.fetchedOldestTick).toBe(2)
    // The last block reaches no further than tick 0.
    await session.older('books')
    expect(olderCalls(server)[2].query.get('from_tick')).toBe('0')
    expect(olderCalls(server)[2].query.get('to_tick')).toBe('1')
    expect(eventTicks(session, 'books')).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
    session.stop()
  })

  it('a list holding a fetched block is not trimmed by the window; the other lists are', async () => {
    const { session, liveTick } = await atTick10()
    await session.older('pipeline')
    liveTick(11)
    liveTick(12)
    await settle()
    expect(eventTicks(session, 'pipeline')).toEqual([5, 6, 7, 8, 9, 10, 11, 12])
    expect(eventTicks(session, 'books')).toEqual([10, 11, 12])
    expect(eventTicks(session, 'accounts')).toEqual([10, 11, 12])
    expect(session.getState().older.pipeline.fetchedLines).toBe(3)
    session.stop()
  })

  it('Live drops the block and returns the list to the window', async () => {
    const { session, liveTick } = await atTick10()
    await session.older('pipeline')
    const fetchedLine = session.getState().logs.pipeline[0]
    session.select('pipeline', fetchedLine.id)
    liveTick(11)
    liveTick(12)
    await settle()

    session.live('pipeline')
    const st = session.getState()
    // Back to the window of the last commit: T = 12, N = 3.
    expect(eventTicks(session, 'pipeline')).toEqual([10, 11, 12])
    expect(st.older.pipeline).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
    // The selected fetched line went with the block.
    expect(st.ui.selected.pipeline).toBeNull()
    expect(olderState(st, 'pipeline')).toEqual({ enabled: true, note: 'Older fetches ticks 7–9' })
    // The window trims again from now on.
    liveTick(13)
    await settle()
    expect(eventTicks(session, 'pipeline')).toEqual([11, 12, 13])
    session.stop()
  })

  it('Live with nothing fetched changes nothing', async () => {
    const { server, session } = await atTick10()
    const before = session.getState().logs.books.map((e) => e.id)
    const calls = server.calls.length
    session.live('books')
    expect(session.getState().logs.books.map((e) => e.id)).toEqual(before)
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a block with no event of the list is logged, and the next Older looks further back', async () => {
    const records = history(0, 10).filter((r) => !(r.event === FEED.accounts && r.tick_id >= 5 && r.tick_id <= 7))
    const server = createServer({ snapshot: snapshotAt(10, 55), records })
    const { session } = await connect(server)
    const before = session.getState().logs.accounts.map((e) => e.id)
    await session.older('accounts')
    let st = session.getState()
    expect(st.logs.accounts.map((e) => e.id)).toEqual(before)
    expect(st.older.accounts).toEqual({ fetchedLines: 0, fetchedOldestTick: 5, busy: false })
    expect(notices(session).some((t) => /Older \(Accounts\)/.test(t) && /no events/.test(t) && /5–7/.test(t))).toBe(true)
    await session.older('accounts')
    st = session.getState()
    expect(olderCalls(server)[1].query.get('from_tick')).toBe('2')
    expect(olderCalls(server)[1].query.get('to_tick')).toBe('4')
    expect(st.older.accounts.fetchedLines).toBe(3)
    session.stop()
  })

  it('is busy while fetching and does not fetch twice', async () => {
    const { server, session } = await atTick10()
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    const first = session.older('logs')
    await settle()
    expect(session.getState().older.logs.busy).toBe(true)
    expect(olderState(session.getState(), 'logs').enabled).toBe(false)
    expect(olderState(session.getState(), 'logs').note).toMatch(/fetching/)
    await session.older('logs')
    expect(olderCalls(server)).toHaveLength(1)
    gate.resolve({
      body: { world_generation: 0, retained_from_tick: 0, retained_to_tick: 10, events: [rec(500, 6, FEED.logs, { n: 'x' })], next_after_seq: null },
    })
    await first
    expect(session.getState().older.logs.busy).toBe(false)
    expect(session.getState().older.logs.fetchedLines).toBe(1)
    session.stop()
  })

  it('a failed fetch is logged with its reason and the list keeps what it showed', async () => {
    const { server, session } = await atTick10()
    const before = session.getState()
    server.handlers['GET /history/events'] = () => ({ status: 400, body: { detail: { rejection_reason: 'invalid_tick_range' } } })
    await session.older('books')
    let st = session.getState()
    expect(st.logs.books.map((e) => e.id)).toEqual(before.logs.books.map((e) => e.id))
    expect(st.older.books).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
    const failure = st.logs.logs.find((e) => e.event === null && /Older failed/.test(e.text))
    expect(failure?.text).toMatch(/Books/)
    expect(failure?.text).toMatch(/invalid_tick_range/)
    expect(failure?.tone).toBe('alert')
    expect(st.conn).toBe('live')

    // A transport failure too. Older stays available for another try.
    server.handlers['GET /history/events'] = () => {
      throw new TypeError('connection refused')
    }
    await session.older('books')
    st = session.getState()
    expect(notices(session).some((t) => /Older failed \(Books\): connection refused/.test(t))).toBe(true)
    expect(st.logs.books.map((e) => e.id)).toEqual(before.logs.books.map((e) => e.id))
    expect(olderState(st, 'books').enabled).toBe(true)
    delete server.handlers['GET /history/events']
    await session.older('books')
    expect(session.getState().older.books.fetchedLines).toBe(3)
    session.stop()
  })

  it('a response for another world generation is discarded and the snapshot is read again', async () => {
    const { server, session } = await atTick10()
    const before = session.getState().logs.pipeline.map((e) => e.id)
    const reads = server.callsTo('GET', '/snapshot').length
    server.historyGeneration = 6
    await session.older('pipeline')
    const st = session.getState()
    expect(st.logs.pipeline.map((e) => e.id)).toEqual(before)
    expect(st.older.pipeline).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
    expect(notices(session).some((t) => /Older \(Pipeline\) discarded/.test(t) && /generation 6/.test(t))).toBe(true)
    expect(server.callsTo('GET', '/snapshot')).toHaveLength(reads + 1)
    session.stop()
  })

  it('a block that arrives after a world reset is not placed', async () => {
    const { server, session, es } = await atTick10()
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    const fetching = session.older('accounts')
    await settle()
    const fresh = makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0 })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: fresh }, seq: 1 })
    await settle()
    gate.resolve({
      body: { world_generation: 0, retained_from_tick: 0, retained_to_tick: 10, events: [rec(30, 6, FEED.accounts, { n: 'old-world' })], next_after_seq: null },
    })
    await fetching
    await settle()
    const st = session.getState()
    expect(st.logs.accounts).toEqual([])
    expect(st.older.accounts).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
    session.stop()
  })

  /** The records Older asks for: one list's events of ticks `from..to`. */
  const blockBody = (log: LogId, from: number, to: number) => ({
    world_generation: 0,
    retained_from_tick: 0,
    retained_to_tick: 10,
    events: history(0, 10).filter((r) => r.event === FEED[log] && r.tick_id >= from && r.tick_id <= to),
    next_after_seq: null,
  })

  it('a tick that commits while Older is fetching leaves no gap between the block and the window', async () => {
    const { server, session, liveTick } = await atTick10()
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    // Oldest held tick is 8: the block asked for is ticks 5..7.
    const fetching = session.older('pipeline')
    await settle()
    expect(olderCalls(server)[0].query.get('to_tick')).toBe('7')
    // T = 11 commits before the answer: the window alone would drop tick 8,
    // and the block would no longer be the ticks before the oldest tick held.
    liveTick(11)
    await settle()
    expect(eventTicks(session, 'books')).toEqual([9, 10, 11])

    gate.resolve({ body: blockBody('pipeline', 5, 7) })
    await fetching
    expect(eventTicks(session, 'pipeline')).toEqual([5, 6, 7, 8, 9, 10, 11])
    expect(session.getState().older.pipeline).toEqual({ fetchedLines: 3, fetchedOldestTick: 5, busy: false })
    session.stop()
  })

  it('a fetch that places nothing returns the list to the window when it ends', async () => {
    const { server, session, liveTick } = await atTick10()
    const gate = deferred<{ status?: number; body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    const fetching = session.older('accounts')
    await settle()
    liveTick(11)
    liveTick(12)
    await settle()
    gate.resolve({ status: 400, body: { detail: { rejection_reason: 'invalid_tick_range' } } })
    await fetching
    // No block is held, so the ticks that left the window while the fetch
    // was in flight leave the list too: T = 12, N = 3.
    expect(notices(session).some((t) => /Older failed \(Accounts\)/.test(t))).toBe(true)
    expect(eventTicks(session, 'accounts')).toEqual([10, 11, 12])
    expect(session.getState().older.accounts).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
    session.stop()
  })

  it('Live pressed while Older is fetching wins: the late block is not placed', async () => {
    const { server, session } = await atTick10()
    await session.older('books')
    expect(eventTicks(session, 'books')).toEqual([5, 6, 7, 8, 9, 10])
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    // The second block asked for is ticks 2..4, above the first.
    const fetching = session.older('books')
    await settle()
    expect(olderCalls(server)[1].query.get('to_tick')).toBe('4')

    session.live('books')
    expect(eventTicks(session, 'books')).toEqual([8, 9, 10])
    gate.resolve({ body: blockBody('books', 2, 4) })
    await fetching
    // Placed now, ticks 2..4 would sit above tick 8 with ticks 5..7 missing.
    const st = session.getState()
    expect(eventTicks(session, 'books')).toEqual([8, 9, 10])
    expect(st.older.books).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
    expect(olderState(st, 'books')).toEqual({ enabled: true, note: 'Older fetches ticks 5–7' })
    session.stop()
  })

  it('the line cap takes the oldest lines of a block, and then Older is disabled until Live', async () => {
    const server = createServer({ snapshot: snapshotAt(10, 0) })
    // The server retains more of ticks 7..9 than the list has room for.
    const big = Array.from({ length: 900 }, (_, i) => rec(i + 1, 7 + (i % 3), FEED.books, { n: i + 1 }))
    server.records = big.sort((a, b) => a.seq - b.seq)
    server.retainedFrom = 0
    const { session, es } = await connect(server)
    expect(session.getState().logs.books).toHaveLength(600)
    // Fill the list to 1500 lines of the current tick.
    for (let i = 0; i < 900; i++) es.emit({ event: FEED.books, data: { tick_id: 10, live: i }, seq: 1000 + i })
    await settle()
    expect(session.getState().logs.books).toHaveLength(1500)
    expect(oldestHeldTick(session.getState(), 'books')).toBe(8)

    server.records = Array.from({ length: 800 }, (_, i) => rec(2000 + i, 5 + (i % 3), FEED.books, { old: i }))
    await session.older('books')
    let st = session.getState()
    expect(st.logs.books).toHaveLength(LINE_CAP)
    // Room was 500: the block's 300 oldest lines were left out.
    expect(st.older.books.fetchedLines).toBe(500)
    expect(st.logs.books[0].data).toMatchObject({ old: 300 })
    expect(st.logs.books[499].data).toMatchObject({ old: 799 })
    const state = olderState(st, 'books')
    expect(state.enabled).toBe(false)
    expect(state.note).toMatch(/line cap 2000 reached/)
    expect(state.note).toMatch(/Live/)

    // A press while disabled fetches nothing and says why.
    const calls = server.calls.length
    await session.older('books')
    expect(server.calls).toHaveLength(calls)
    expect(notices(session).some((t) => /Older \(Books\) not available/.test(t) && /line cap/.test(t))).toBe(true)

    // The cap still applies to a list holding a block: the oldest lines, the
    // fetched ones, go first.
    es.emit({ event: FEED.books, data: { tick_id: 10, live: 'one-more' }, seq: 5000 })
    await settle()
    st = session.getState()
    expect(st.logs.books).toHaveLength(LINE_CAP)
    expect(st.older.books.fetchedLines).toBe(499)
    expect(st.logs.books[0].data).toMatchObject({ old: 301 })

    session.live('books')
    st = session.getState()
    expect(st.logs.books).toHaveLength(1501)
    expect(st.logs.books.every((e) => e.data?.old === undefined)).toBe(true)
    expect(olderState(st, 'books').enabled).toBe(true)
    session.stop()
  })
})

describe('criterion 13: when Older is disabled, the reason is stated', () => {
  beforeEach(() => MockEventSource.reset())

  it('not connected: no snapshot yet', async () => {
    const server = createServer()
    const session = newSession(server)
    for (const log of LOG_IDS) {
      const state = olderState(session.getState(), log)
      expect(state.enabled).toBe(false)
      expect(state.note).toMatch(/not connected/)
    }
    await session.older('pipeline')
    expect(server.calls).toEqual([])
    expect(notices(session).some((t) => /Older \(Pipeline\) not available/.test(t) && /not connected/.test(t))).toBe(true)
  })

  it('tick 0 is held: nothing older exists', async () => {
    const records = history(0, 2)
    const server = createServer({ snapshot: snapshotAt(2, records.length), records })
    const { session } = await connect(server)
    for (const log of LOG_IDS) {
      expect(oldestHeldTick(session.getState(), log)).toBe(0)
      const state = olderState(session.getState(), log)
      expect(state.enabled).toBe(false)
      // The reason is that tick 0 is held, not what the server retains.
      expect(state.note).toMatch(/tick 0 is held, nothing older exists/)
    }
    const calls = server.calls.length
    await session.older('accounts')
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('the server retains nothing older', async () => {
    // The server only has ticks 8..10: exactly what the window holds.
    const records = history(8, 10)
    const server = createServer({ snapshot: snapshotAt(10, records.length), records })
    const { session } = await connect(server)
    expect(session.getState().retainedFromTick).toBe(8)
    for (const log of LOG_IDS) {
      const state = olderState(session.getState(), log)
      expect(state.enabled).toBe(false)
      expect(state.note).toMatch(/retains nothing before tick 8/)
    }
    const calls = server.calls.length
    await session.older('logs')
    expect(server.calls).toHaveLength(calls)
    expect(notices(session).some((t) => /Older \(Logs\) not available/.test(t) && /retains nothing/.test(t))).toBe(true)
    session.stop()
  })

  it('becomes disabled once Older has reached the oldest retained tick', async () => {
    const records = history(6, 10)
    const server = createServer({ snapshot: snapshotAt(10, records.length), records })
    const { session } = await connect(server)
    expect(olderState(session.getState(), 'pipeline')).toEqual({ enabled: true, note: 'Older fetches ticks 5–7' })
    await session.older('pipeline')
    const state = olderState(session.getState(), 'pipeline')
    expect(state.enabled).toBe(false)
    expect(state.note).toMatch(/retains nothing before tick 6/)
    expect(state.note).toMatch(/holding 2 older lines/)
    // Live returns to the window and Older is available again.
    session.live('pipeline')
    expect(olderState(session.getState(), 'pipeline').enabled).toBe(true)
    session.stop()
  })

  it('follows the retention of the server as ticks commit', async () => {
    // The server keeps debug_history_max_ticks = 4 committed ticks.
    const { session, liveTick } = await atTick10({ debug_history_max_ticks: 4 })
    // What the last response said (tick 0) is overtaken: at T = 10 the server
    // has removed ticks <= 6.
    expect(retainedFromEstimate(session.getState())).toBe(7)
    expect(olderState(session.getState(), 'books')).toEqual({ enabled: true, note: 'Older fetches ticks 5–7' })
    liveTick(11)
    await settle()
    // T = 11: the server retains 8..11; the window holds 9..11.
    expect(retainedFromEstimate(session.getState())).toBe(8)
    expect(olderState(session.getState(), 'books').enabled).toBe(true)
    await session.older('books')
    // The list has looked back to tick 6, below what is retained.
    const state = olderState(session.getState(), 'books')
    expect(state.enabled).toBe(false)
    expect(state.note).toMatch(/retains nothing before tick 8/)
    session.stop()
  })

  it('an empty list counts from the start of the window', async () => {
    const records = history(0, 10).filter((r) => r.event !== FEED.accounts)
    const server = createServer({ snapshot: snapshotAt(10, 55), records })
    const { session } = await connect(server)
    expect(session.getState().logs.accounts).toEqual([])
    expect(oldestHeldTick(session.getState(), 'accounts')).toBe(8)
    expect(olderState(session.getState(), 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 5–7' })
    session.stop()
  })
})
