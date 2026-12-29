// Handoff 93 review follow-up 1, for the reads that take more than one page
// (spec 12 §Web client; spec 60 §Web client, Shell: while no stream is live,
// including after Exit, nothing is sent). A read of GET /history/events
// follows `next_after_seq` (spec 51 §Event history query). When the session
// has left the stream the read was sent on, the page in flight is the last
// request of that read: no further page is asked for, and the part that was
// read is written nowhere.
//
// The four paged reads: the closed-obligation read, an Older block, the fill
// of a connect attempt, and the catch-up of the join.
//
// The ids below are fixture data of an invented world.

import { beforeEach, describe, expect, it } from 'vitest'
import { HISTORY_PAGE_LIMIT, closedObligations, obligationStatus } from './session'
import type { Session } from './session'
import {
  MockEventSource,
  closedReads,
  createServer,
  historyResponse,
  holdClosedReads,
  invoiceRec,
  isClosedRead,
  makeSnapshot,
  newSession,
  rec,
  resolutionRec,
  settle,
} from '../test/harness'
import type { Call, HeldRead, MockServer } from '../test/harness'
import type { HistoryRecord } from '../types'

const notices = (session: Session): string[] =>
  session
    .getState()
    .logs.logs.filter((e) => e.event === null)
    .map((e) => e.text)

const historyCalls = (server: MockServer) => server.callsTo('GET', '/history/events')

/** Wait, in real time, until a condition holds. */
async function until(condition: () => boolean, timeoutMs = 4000): Promise<void> {
  const deadline = Date.now() + timeoutMs
  while (!condition() && Date.now() < deadline) await new Promise((r) => setTimeout(r, 5))
  expect(condition()).toBe(true)
}

/** Long enough for a page of `HISTORY_PAGE_LIMIT` records to be parsed and
 *  for the request that would follow it to be made. */
const afterAnswer = () => settle(40)

/** Hold every history request `pick` accepts until the test answers it. */
function holdHistory(server: MockServer, pick: (call: Call) => boolean): HeldRead[] {
  const held: HeldRead[] = []
  server.handlers['GET /history/events'] = (call) => {
    if (!pick(call)) return { body: historyResponse(server, call.query) }
    return new Promise((resolve) => {
      held.push({ call, answer: (response) => resolve(response ?? { body: historyResponse(server, call.query) }) })
    })
  }
  return held
}

/** More than one page of each of the two event names. */
const N = HISTORY_PAGE_LIMIT + 10

/**
 * Tick 5 of a world whose history holds `N` invoices of tick 1, each paid in
 * tick 2: three pages for the closed-obligation read, two for an Older block
 * of Pipeline. The window (ticks 3..5) holds the commit only.
 */
function deepWorld(): MockServer {
  const records: HistoryRecord[] = []
  for (let i = 1; i <= N; i++) records.push(invoiceRec(i, 1, `inv_${i}`))
  for (let i = 1; i <= N; i++) records.push(resolutionRec(N + i, 2, `inv_${i}`))
  records.push(rec(2 * N + 1, 5, 'tick_committed', {}))
  return createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 2 * N + 1, obligations: [] }), records })
}

/** A session joined to `deepWorld`, its connect read answered in full. */
async function joined(server: MockServer): Promise<{ session: Session; es: MockEventSource }> {
  const session = newSession(server)
  session.start()
  await until(() => MockEventSource.instances.length === 1)
  const es = MockEventSource.last
  es.open()
  await until(() => session.getState().closed.status === 'ok')
  expect(closedObligations(session.getState())).toHaveLength(N)
  return { session, es }
}

beforeEach(() => MockEventSource.reset())

describe('the closed-obligation read, given up between two pages', () => {
  it('needs three pages when nothing interrupts it', async () => {
    const server = deepWorld()
    const { session } = await joined(server)
    expect(closedReads(server).map((c) => c.query.get('after_seq'))).toEqual([
      null,
      String(HISTORY_PAGE_LIMIT),
      String(HISTORY_PAGE_LIMIT * 2),
    ])
    session.stop()
  })

  for (const leave of ['exit', 'stop'] as const) {
    it(`${leave}() while page 1 is in flight: no further page is asked for, and the rows read before stay`, async () => {
      const server = deepWorld()
      const { session } = await joined(server)
      const before = session.getState().closed
      const held = holdClosedReads(server)

      session.setObligationStatus('closed')
      await settle()
      expect(held).toHaveLength(1)
      expect(held[0].call.query.has('after_seq')).toBe(false)
      expect(session.getState().closed.status).toBe('loading')

      session[leave]()
      const calls = server.calls.length
      // Page 1 is answered: it says that more follow.
      const page = historyResponse(server, held[0].call.query)
      expect(page.next_after_seq).toBe(HISTORY_PAGE_LIMIT)
      held[0].answer({ body: page })
      await afterAnswer()

      expect(held).toHaveLength(1)
      expect(server.calls).toHaveLength(calls)
      const st = session.getState()
      expect(st.conn).toBe(leave === 'exit' ? 'exited' : 'idle')
      expect(st.closed).toEqual(before)
      expect(st.closed.records).toBe(before.records)
      expect(obligationStatus(st)).toBe('closed')
      expect(notices(session).some((t) => t.startsWith('closed obligations could not be read'))).toBe(false)
      session.stop()
    })
  }

  it('the stream fails while page 1 is in flight: no further page is asked for, and the rows read before stay', async () => {
    const server = deepWorld()
    const { session, es } = await joined(server)
    const before = session.getState().closed
    const held = holdClosedReads(server)

    session.setObligationStatus('closed')
    await settle()
    expect(held).toHaveLength(1)

    es.fail()
    expect(session.getState().conn).toBe('waiting')
    const calls = server.calls.length
    held[0].answer()
    await afterAnswer()

    expect(held).toHaveLength(1)
    expect(server.calls).toHaveLength(calls)
    expect(session.getState().closed).toEqual(before)
    expect(session.getState().closed.records).toBe(before.records)
    expect(notices(session).some((t) => t.startsWith('closed obligations could not be read'))).toBe(false)
    // `stop()` cancels the retry the lost stream scheduled.
    session.stop()
  })

  it('a world reset while page 1 is in flight: no further page of the old world is asked for', async () => {
    const server = deepWorld()
    const { session, es } = await joined(server)
    const held = holdClosedReads(server)
    session.setObligationStatus('closed')
    await settle()
    expect(held).toHaveLength(1)
    const page = historyResponse(server, held[0].call.query)

    server.snapshot = makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0, obligations: [] })
    server.records = []
    es.emit({ event: 'world_restarted', data: { world_generation: 1, snapshot: server.snapshot }, seq: 1 })
    await settle()
    held[0].answer({ body: page })
    await afterAnswer()

    expect(held).toHaveLength(1)
    expect(session.getState().closed).toEqual({ status: 'none', records: [], retainedFromTick: null, error: null })
    session.stop()
  })
})

describe('an Older block, given up between two pages', () => {
  const isOlder = (call: Call) => call.query.has('to_tick')

  /** Older for Pipeline asked, its first page held: ticks 0..2 hold `N` lines. */
  async function fetching() {
    const server = deepWorld()
    const { session, es } = await joined(server)
    expect(session.getState().logs.pipeline).toEqual([])
    const held = holdHistory(server, isOlder)
    const done = session.older('pipeline')
    await settle()
    expect(held).toHaveLength(1)
    expect(held[0].call.query.get('from_tick')).toBe('0')
    expect(held[0].call.query.get('to_tick')).toBe('2')
    expect(session.getState().older.pipeline.busy).toBe(true)
    return { server, session, es, held, done }
  }

  it('needs two pages when nothing interrupts it', async () => {
    const { server, session, held, done } = await fetching()
    held[0].answer()
    await until(() => held.length === 2)
    expect(held[1].call.query.get('after_seq')).toBe(String(HISTORY_PAGE_LIMIT))
    held[1].answer()
    await done
    expect(session.getState().older.pipeline.fetchedLines).toBeGreaterThan(0)
    expect(historyCalls(server).filter(isOlder)).toHaveLength(2)
    session.stop()
  })

  it('Exit while page 1 is in flight: no further page is asked for, and nothing is placed', async () => {
    const { server, session, held, done } = await fetching()
    session.exit()
    const calls = server.calls.length
    held[0].answer()
    await afterAnswer()

    expect(held).toHaveLength(1)
    expect(server.calls).toHaveLength(calls)
    await done
    const st = session.getState()
    expect(st.conn).toBe('exited')
    expect(st.logs.pipeline).toEqual([])
    expect(st.older.pipeline).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
    expect(notices(session)).toContain('Older (Pipeline): the stream ended while fetching; nothing placed')
    expect(notices(session).some((t) => t.startsWith('Older failed'))).toBe(false)
    session.stop()
  })

  it('the stream fails while page 1 is in flight: no further page is asked for, and nothing is placed', async () => {
    const { server, session, es, held, done } = await fetching()
    es.fail()
    const calls = server.calls.length
    held[0].answer()
    await afterAnswer()

    expect(held).toHaveLength(1)
    expect(server.calls).toHaveLength(calls)
    await done
    const st = session.getState()
    expect(st.conn).toBe('waiting')
    expect(st.logs.pipeline).toEqual([])
    expect(st.older.pipeline).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
    expect(notices(session)).toContain('Older (Pipeline): the stream ended while fetching; nothing placed')
    session.stop()
  })

  it('an answer for another world generation that arrives after Exit does not read the snapshot again', async () => {
    const { server, session, held, done } = await fetching()
    session.exit()
    const calls = server.calls.length
    held[0].answer({
      body: { world_generation: 4, retained_from_tick: 0, retained_to_tick: 5, events: [], next_after_seq: null },
    })
    await done
    await settle()
    expect(server.calls).toHaveLength(calls)
    expect(notices(session)).toContain(
      'Older (Pipeline) discarded: the response is for world generation 4, the snapshot for 0',
    )
    expect(session.getState().older.pipeline).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
    session.stop()
  })
})

describe('the fill of a connect attempt, given up between two pages', () => {
  /** Tick 5 of a world whose window (ticks 3..5) holds more than one page. */
  function wideWindow(): MockServer {
    const records: HistoryRecord[] = []
    for (let i = 1; i <= N; i++) records.push(rec(i, 4, 'fee_accrual_event', { fee_id: `fee_${i}`, product_id: 'p_scheme' }))
    return createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: N }), records })
  }

  for (const leave of ['exit', 'stop'] as const) {
    it(`${leave}() while page 1 is in flight: no further page, no stream, and no line of the part read`, async () => {
      const server = wideWindow()
      const held = holdHistory(server, () => true)
      const session = newSession(server)
      session.start()
      await settle()
      expect(held).toHaveLength(1)
      expect(held[0].call.query.get('from_tick')).toBe('3')

      session[leave]()
      const calls = server.calls.length
      const page = historyResponse(server, held[0].call.query)
      expect(page.next_after_seq).toBe(HISTORY_PAGE_LIMIT)
      held[0].answer({ body: page })
      await afterAnswer()

      expect(held).toHaveLength(1)
      expect(server.calls).toHaveLength(calls)
      expect(MockEventSource.instances).toHaveLength(0)
      const st = session.getState()
      expect(st.conn).toBe(leave === 'exit' ? 'exited' : 'idle')
      expect(st.logs.pipeline).toEqual([])
      expect(notices(session).some((t) => t.startsWith('history fill'))).toBe(false)
      session.stop()
    })
  }
})

describe('the catch-up of the join, given up between two pages', () => {
  /** A stream that has just opened: the gap between the fill and the stream
   *  holds more than one page, and its first page is in flight. */
  async function joining() {
    const server = createServer({
      snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 1 }),
      records: [rec(1, 5, 'fee_accrual_event', { fee_id: 'fee_0', product_id: 'p_scheme' })],
    })
    const session = newSession(server)
    session.start()
    await settle()
    expect(session.getState().logs.pipeline).toHaveLength(1)
    for (let i = 2; i <= N + 1; i++) {
      server.records.push(rec(i, 5, 'fee_accrual_event', { fee_id: `fee_${i}`, product_id: 'p_scheme' }))
    }
    const held = holdHistory(server, () => true)
    const es = MockEventSource.last
    es.open()
    await settle()
    expect(held).toHaveLength(1)
    expect(held[0].call.query.get('after_seq')).toBe('1')
    expect(session.getState().conn).toBe('connecting')
    return { server, session, es, held }
  }

  it('Exit while page 1 is in flight: no further page, no snapshot read, no closed-obligation read', async () => {
    const { server, session, es, held } = await joining()
    session.exit()
    const calls = server.calls.length
    held[0].answer()
    await afterAnswer()

    expect(held).toHaveLength(1)
    expect(server.calls).toHaveLength(calls)
    expect(es.closed).toBe(true)
    expect(session.getState().conn).toBe('exited')
    expect(session.getState().logs.pipeline).toHaveLength(1)
    expect(server.calls.filter(isClosedRead)).toHaveLength(0)
    session.stop()
  })

  it('the stream fails while page 1 is in flight: no further page until the next attempt', async () => {
    const { server, session, es, held } = await joining()
    es.fail()
    expect(session.getState().conn).toBe('waiting')
    const calls = server.calls.length
    held[0].answer()
    await afterAnswer()

    expect(held).toHaveLength(1)
    expect(server.calls).toHaveLength(calls)
    expect(session.getState().conn).toBe('waiting')
    expect(session.getState().logs.pipeline).toHaveLength(1)
    session.stop()
  })
})
