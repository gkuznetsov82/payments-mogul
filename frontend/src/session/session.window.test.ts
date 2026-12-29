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

// Audit "older-stale-lookback-mark": `older[log].fetchedOldestTick` describes
// what Older fetched. It must not outlive those lines, or the next block is
// counted from a tick the list no longer reaches (spec 60 §TUI history window,
// Stage 3: "the block of N ticks before the oldest tick held by that section").
describe('criterion 13: the Older look-back mark does not outlive what it describes', () => {
  beforeEach(() => MockEventSource.reset())

  const NO_MARK = { fetchedLines: 0, fetchedOldestTick: null, busy: false }
  const lastOlderRange = (server: MockServer) => {
    const calls = olderCalls(server)
    const last = calls[calls.length - 1]
    return [last.query.get('from_tick'), last.query.get('to_tick')]
  }

  /**
   * A session at tick 10 on a server that retains ticks 0..10, without the
   * records `drop` names. `play` runs one tick on the stream and records it
   * on the server, as the real server does; lists in `skip` get no line.
   */
  async function world(drop: (r: HistoryRecord) => boolean = () => false) {
    const records = history(0, 10).filter((r) => !drop(r))
    const server = createServer({ snapshot: snapshotAt(10, 55), records })
    const { session, es } = await connect(server)
    let seq = 55
    const emit = (tick: number, event: string, data: Record<string, unknown> = {}) => {
      seq += 1
      server.records.push(rec(seq, tick, event, data))
      es.emit({ event, data: { tick_id: tick, ...data }, seq })
    }
    const open = (tick: number) => emit(tick, 'tick_intake_window_opened', { intake_window_ms: 0, tick_wall_clock_base_ms: 0 })
    const commit = (tick: number) => emit(tick, 'tick_committed', { inter_tick_wait_ms: 0 })
    const play = (tick: number, skip: readonly LogId[] = []) => {
      open(tick)
      for (const log of LOG_IDS) if (!skip.includes(log)) emit(tick, FEED[log], { n: `${log}-${tick}` })
      commit(tick)
    }
    return { server, session, es, emit, open, commit, play, nextSeq: () => ++seq }
  }

  const noAccounts = (from: number, to: number) => (r: HistoryRecord) =>
    r.event === FEED.accounts && r.tick_id >= from && r.tick_id <= to

  it('a block the line cap pushed out entirely leaves no mark: the next block is the one before the oldest line held', async () => {
    const { server, session, es, emit, open, commit, play, nextSeq } = await world()
    await session.older('books')
    expect(session.getState().older.books).toEqual({ fetchedLines: 3, fetchedOldestTick: 5, busy: false })

    // Tick 11 brings more Books lines than the list has room for. The list
    // holds 3 fetched lines and 3 of the window: 1994 more fill it. These
    // lines are on the stream only, so the block asked for below stays small.
    open(11)
    emit(11, FEED.books, { n: 'books-11' })
    for (let i = 0; i < LINE_CAP - 7; i++) es.emit({ event: FEED.books, data: { tick_id: 11, bulk: i }, seq: nextSeq() })
    await settle()
    expect(session.getState().logs.books).toHaveLength(LINE_CAP)
    expect(session.getState().older.books).toEqual({ fetchedLines: 3, fetchedOldestTick: 5, busy: false })
    // The cap takes the fetched lines first. While one is held the mark stays.
    es.emit({ event: FEED.books, data: { tick_id: 11, bulk: 'a' }, seq: nextSeq() })
    es.emit({ event: FEED.books, data: { tick_id: 11, bulk: 'b' }, seq: nextSeq() })
    await settle()
    expect(session.getState().older.books).toEqual({ fetchedLines: 1, fetchedOldestTick: 5, busy: false })
    es.emit({ event: FEED.books, data: { tick_id: 11, bulk: 'c' }, seq: nextSeq() })
    await settle()
    // The last fetched line left: the list is the plain window again.
    let st = session.getState()
    expect(st.older.books).toEqual(NO_MARK)
    expect(tickSet(session, 'books')).toEqual([8, 9, 10, 11])
    expect(olderState(st, 'books').note).toMatch(/^Older disabled: line cap 2000 reached/)
    expect(olderState(st, 'books').note).not.toMatch(/holding/)

    // The window trims this list again, and Older counts from its lines.
    commit(11)
    play(12)
    play(13)
    play(14)
    await settle()
    st = session.getState()
    expect(tickSet(session, 'books')).toEqual([12, 13, 14])
    expect(oldestHeldTick(st, 'books')).toBe(12)
    // Not ticks 2–4, the block before the mark of the block that is gone.
    expect(olderState(st, 'books')).toEqual({ enabled: true, note: 'Older fetches ticks 9–11' })

    await session.older('books')
    expect(lastOlderRange(server)).toEqual(['9', '11'])
    // No tick is missing between the block and the window.
    expect(tickSet(session, 'books')).toEqual([9, 10, 11, 12, 13, 14])
    expect(session.getState().older.books).toEqual({ fetchedLines: 3, fetchedOldestTick: 9, busy: false })
    session.stop()
  })

  it('a block the cap placed only in part keeps its mark until Live, and Live clears it', async () => {
    const server = createServer({ snapshot: snapshotAt(10, 0) })
    server.retainedFrom = 0
    const { session, es } = await connect(server)
    // 1500 lines of the current tick leave room for 500.
    for (let i = 0; i < 1500; i++) es.emit({ event: FEED.pipeline, data: { tick_id: 10, live: i }, seq: 1 + i })
    await settle()
    expect(oldestHeldTick(session.getState(), 'pipeline')).toBe(10)
    server.records = Array.from({ length: 800 }, (_, i) => rec(5000 + i, 7 + (i % 3), FEED.pipeline, { old: i }))
    await session.older('pipeline')
    let st = session.getState()
    // The block's 300 oldest lines were left out; the mark is still the tick
    // the list looked back to, and Older is disabled by the cap.
    expect(st.older.pipeline).toEqual({ fetchedLines: 500, fetchedOldestTick: 7, busy: false })
    expect(olderState(st, 'pipeline').enabled).toBe(false)
    expect(olderState(st, 'pipeline').note).toMatch(/line cap 2000 reached/)

    session.live('pipeline')
    st = session.getState()
    expect(st.older.pipeline).toEqual(NO_MARK)
    expect(st.logs.pipeline).toHaveLength(1500)
    // Counted from the list again: the same block, whole this time or not.
    expect(olderState(st, 'pipeline')).toEqual({ enabled: true, note: 'Older fetches ticks 7–9' })
    session.stop()
  })

  it('an Older that found no event: the mark holds while the tick it started from is held, and goes when the window has moved past it', async () => {
    const { server, session, open, emit, commit } = await world(noAccounts(5, 7))
    await session.older('accounts')
    expect(lastOlderRange(server)).toEqual(['5', '7'])
    expect(session.getState().older.accounts).toEqual({ fetchedLines: 0, fetchedOldestTick: 5, busy: false })
    // Tick 8, where the look-back started, is still held: also while tick 11
    // is in progress. The next block is the one before the empty one.
    open(11)
    emit(11, FEED.accounts, { n: 'accounts-11' })
    await settle()
    expect(tickSet(session, 'accounts')).toEqual([8, 9, 10, 11])
    expect(olderState(session.getState(), 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 2–4' })

    // T = 11, N = 3: tick 8 leaves. The list holds 9..11 and nothing above.
    commit(11)
    await settle()
    const st = session.getState()
    expect(tickSet(session, 'accounts')).toEqual([9, 10, 11])
    expect(st.older.accounts).toEqual(NO_MARK)
    expect(olderState(st, 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 6–8' })

    await session.older('accounts')
    expect(lastOlderRange(server)).toEqual(['6', '8'])
    // Tick 8 is back above tick 9: no hole between the block and the window.
    expect(tickSet(session, 'accounts')).toEqual([8, 9, 10, 11])
    session.stop()
  })

  it('an empty look-back does not disable Older later with a false "the server retains nothing"', async () => {
    const { server, session, play } = await world(noAccounts(5, 7))
    await session.older('accounts')
    expect(session.getState().older.accounts.fetchedOldestTick).toBe(5)
    for (let tick = 11; tick <= 16; tick++) play(tick)
    await settle()
    // The server keeps 10 ticks: at T = 16 it retains 7..16. The list holds
    // 14..16, so three retained ticks sit right before it.
    const st = session.getState()
    expect(retainedFromEstimate(st)).toBe(7)
    expect(tickSet(session, 'accounts')).toEqual([14, 15, 16])
    expect(st.older.accounts).toEqual(NO_MARK)
    expect(olderState(st, 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 11–13' })
    await session.older('accounts')
    expect(lastOlderRange(server)).toEqual(['11', '13'])
    expect(tickSet(session, 'accounts')).toEqual([11, 12, 13, 14, 15, 16])
    session.stop()
  })

  it('a second empty look-back is still anchored to the tick the first one started from', async () => {
    const { server, session, play } = await world(noAccounts(2, 7))
    await session.older('accounts')
    await session.older('accounts')
    expect(olderCalls(server).map((c) => [c.query.get('from_tick'), c.query.get('to_tick')])).toEqual([
      ['5', '7'],
      ['2', '4'],
    ])
    // Tick 8 is held, so both look-backs count: the next block is ticks 0..1.
    let st = session.getState()
    expect(st.older.accounts).toEqual({ fetchedLines: 0, fetchedOldestTick: 2, busy: false })
    expect(olderState(st, 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 0–1' })
    play(11)
    await settle()
    st = session.getState()
    expect(st.older.accounts).toEqual(NO_MARK)
    expect(olderState(st, 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 6–8' })
    session.stop()
  })

  it('ticks that commit while an Older is fetching: an answer with no event leaves no mark above the trimmed list', async () => {
    const { server, session, play } = await world(noAccounts(5, 7))
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    const fetching = session.older('accounts')
    await settle()
    expect(lastOlderRange(server)).toEqual(['5', '7'])
    play(11)
    play(12)
    await settle()
    // Not trimmed while the fetch is in flight.
    expect(tickSet(session, 'accounts')).toEqual([8, 9, 10, 11, 12])
    gate.resolve({ body: { world_generation: 0, retained_from_tick: 0, retained_to_tick: 12, events: [], next_after_seq: null } })
    await fetching
    delete server.handlers['GET /history/events']
    // Nothing was placed, so the list is back in the window (T = 12): ticks 8
    // and 9 left it. The look-back to tick 5 started from tick 8, which is
    // gone: counted from that mark, the next block would skip ticks 8 and 9.
    const st = session.getState()
    expect(tickSet(session, 'accounts')).toEqual([10, 11, 12])
    expect(st.older.accounts).toEqual(NO_MARK)
    expect(olderState(st, 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 7–9' })
    await session.older('accounts')
    expect(lastOlderRange(server)).toEqual(['7', '9'])
    expect(tickSet(session, 'accounts')).toEqual([8, 9, 10, 11, 12])
    session.stop()
  })

  it('ticks that commit while an Older is fetching: a failed fetch does not keep the mark of an earlier empty look-back', async () => {
    const { server, session, play } = await world(noAccounts(5, 7))
    await session.older('accounts')
    expect(session.getState().older.accounts.fetchedOldestTick).toBe(5)
    const gate = deferred<{ status?: number; body: unknown }>()
    server.handlers['GET /history/events'] = () => gate.promise
    const fetching = session.older('accounts')
    await settle()
    expect(lastOlderRange(server)).toEqual(['2', '4'])
    play(11)
    await settle()
    gate.resolve({ status: 400, body: { detail: { rejection_reason: 'invalid_tick_range' } } })
    await fetching
    const st = session.getState()
    expect(notices(session).some((t) => /Older failed \(Accounts\)/.test(t))).toBe(true)
    expect(tickSet(session, 'accounts')).toEqual([9, 10, 11])
    expect(st.older.accounts).toEqual(NO_MARK)
    expect(olderState(st, 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 6–8' })
    session.stop()
  })

  it('Live clears an empty look-back, so a later one is anchored where it started', async () => {
    // Accounts has no event in ticks 0..10: its list is empty at tick 10.
    const { server, session, open, emit, commit } = await world(noAccounts(0, 10))
    expect(session.getState().logs.accounts).toEqual([])
    await session.older('accounts')
    expect(lastOlderRange(server)).toEqual(['5', '7'])
    expect(session.getState().older.accounts).toEqual({ fetchedLines: 0, fetchedOldestTick: 5, busy: false })

    session.live('accounts')
    expect(session.getState().older.accounts).toEqual(NO_MARK)
    expect(olderState(session.getState(), 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 5–7' })

    // Tick 11 brings the list's first line. A look-back from it finds nothing.
    open(11)
    emit(11, FEED.accounts, { n: 'accounts-11' })
    await settle()
    await session.older('accounts')
    expect(lastOlderRange(server)).toEqual(['8', '10'])
    expect(session.getState().older.accounts).toEqual({ fetchedLines: 0, fetchedOldestTick: 8, busy: false })
    // T = 11 commits: tick 11, where that look-back started, is still held,
    // so its mark stays. An anchor left over from before Live (tick 8) would
    // have dropped it here.
    commit(11)
    await settle()
    expect(tickSet(session, 'accounts')).toEqual([11])
    expect(session.getState().older.accounts).toEqual({ fetchedLines: 0, fetchedOldestTick: 8, busy: false })
    expect(olderState(session.getState(), 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 5–7' })
    session.stop()
  })

  it('a world reset clears an empty look-back: the new world starts with no mark and no anchor', async () => {
    const { server, session, es } = await world(noAccounts(5, 7))
    await session.older('accounts')
    expect(session.getState().older.accounts.fetchedOldestTick).toBe(5)

    // Another world, at tick 5, with no history of Accounts.
    const other = makeSnapshot({ tick_id: 5, world_generation: 3, last_event_seq: 0 })
    server.snapshot = other
    server.records = []
    es.emit({ event: 'state_snapshot', data: other, seq: 1 })
    await settle()
    expect(session.getState().resetCount).toBe(1)
    for (const log of LOG_IDS) expect(session.getState().older[log]).toEqual(NO_MARK)
    es.emit({ event: 'tick_committed', data: { tick_id: 6, inter_tick_wait_ms: 0 }, seq: 2 })
    await settle()
    expect(olderState(session.getState(), 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 1–3' })
    await session.older('accounts')
    expect(lastOlderRange(server)).toEqual(['1', '3'])
    expect(session.getState().older.accounts).toEqual({ fetchedLines: 0, fetchedOldestTick: 1, busy: false })
    // T = 7: the window is 5..7 and tick 4, where the look-back started, left
    // it. The old world's anchor (tick 8) would have kept the mark here.
    es.emit({ event: 'tick_committed', data: { tick_id: 7, inter_tick_wait_ms: 0 }, seq: 3 })
    await settle()
    expect(session.getState().older.accounts).toEqual(NO_MARK)
    expect(olderState(session.getState(), 'accounts')).toEqual({ enabled: true, note: 'Older fetches ticks 2–4' })
    session.stop()
  })
})
