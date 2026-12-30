// Handoff 94 criterion 4, store side: closed obligations are read from
// retained history (spec 60 §Web client filters and World layout,
// Obligations; spec 51 §Event history query; spec 52 §Client use of history).
//
// Open rows are `obligations[]` of the snapshot. Closed rows are rebuilt from
// the retained `invoice_transaction_event` and `settlement_resolution_event`
// records. The read is a GET sent only while the stream is live.
//
// The ids below are fixture data of an invented world.

import { beforeEach, describe, expect, it } from 'vitest'
import { HISTORY_PAGE_LIMIT, Session, closedObligations, findObligation, obligationStatus } from './session'
import type { SessionDeps } from './session'
import {
  CLOSED_READ_EVENTS,
  MockEventSource,
  closedReads,
  connect,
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
import type { MockServer } from '../test/harness'
import type { HistoryRecord, Snapshot } from '../types'

const notices = (session: Session): string[] =>
  session
    .getState()
    .logs.logs.filter((e) => e.event === null)
    .map((e) => e.text)

const closedIds = (session: Session): string[] => closedObligations(session.getState()).map((o) => o.invoice_id)
const snapshotCalls = (server: MockServer) => server.callsTo('GET', '/snapshot')

/** Wait, in real time, until a condition holds. */
async function until(condition: () => boolean, timeoutMs = 2000): Promise<void> {
  const deadline = Date.now() + timeoutMs
  while (!condition() && Date.now() < deadline) await new Promise((r) => setTimeout(r, 5))
  expect(condition()).toBe(true)
}

/** History of a world at tick 5: one invoice paid, one not payable, one still
 *  unpaid, and a paid resolution whose invoice event is no longer retained. */
function closedRecords(): HistoryRecord[] {
  return [
    invoiceRec(1, 3, 'inv_paid'),
    invoiceRec(2, 3, 'inv_np', { payable: false, invoice_category: 'settlement_demand', settlement_demand_id: 'sd_clearing' }),
    invoiceRec(3, 4, 'inv_unpaid'),
    resolutionRec(4, 4, 'inv_unpaid', 'failed'),
    resolutionRec(5, 4, 'inv_paid', 'paid'),
    resolutionRec(6, 4, 'inv_ghost', 'paid'),
    rec(7, 5, 'tick_committed', {}),
  ]
}

function world(records: HistoryRecord[] = closedRecords(), snapshot: Partial<Snapshot> = {}): MockServer {
  const last = records.reduce((max, r) => Math.max(max, r.seq), 0)
  return createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: last, ...snapshot }), records })
}

/** A stream snapshot of the next tick; `drop` lists invoices that left `obligations[]`. */
function nextSnapshot(server: MockServer, tick: number, seq: number, drop: string[] = []): Snapshot {
  const snap = makeSnapshot({ tick_id: tick, last_event_seq: seq })
  snap.obligations = (snap.obligations ?? []).filter((o) => !drop.includes(o.invoice_id))
  server.snapshot = snap
  return snap
}

beforeEach(() => MockEventSource.reset())

describe('the closed-obligation read: the request', () => {
  it('follows every successful join: both event names, from tick 0, no product, no upper bound', async () => {
    const server = world()
    const session = newSession(server)
    session.start()
    await settle()
    // Nothing is read before the stream is live.
    expect(closedReads(server)).toHaveLength(0)
    expect(session.getState().closed).toEqual({ status: 'none', records: [], retainedFromTick: null, error: null })
    MockEventSource.last.open()
    await settle()

    expect(session.getState().conn).toBe('live')
    const reads = closedReads(server)
    expect(reads).toHaveLength(1)
    const { query } = reads[0]
    expect(query.getAll('event')).toEqual(CLOSED_READ_EVENTS)
    expect(query.get('from_tick')).toBe('0')
    expect(query.get('limit')).toBe(String(HISTORY_PAGE_LIMIT))
    expect(query.has('to_tick')).toBe(false)
    expect(query.has('product_id')).toBe(false)
    expect(query.has('after_seq')).toBe(false)
    // It is the last request of the connect: after the fill and the join.
    expect(server.calls[server.calls.length - 1]).toBe(reads[0])
    expect(server.calls.every((c) => c.method === 'GET')).toBe(true)
    expect(session.getState().closed.status).toBe('ok')
    session.stop()
  })

  it('is not limited to the client window', async () => {
    // The window is 3 ticks (3..5). The invoice of tick 0 is still retained.
    const server = world([invoiceRec(1, 0, 'inv_old'), resolutionRec(2, 1, 'inv_old'), rec(3, 5, 'tick_committed', {})])
    const { session } = await connect(server)
    expect(session.getState().historyTicks).toBe(3)
    expect(session.getState().logs.pipeline.some((e) => e.data?.invoice_id === 'inv_old')).toBe(false)
    expect(closedIds(session)).toEqual(['inv_old'])
    session.stop()
  })

  it('follows next_after_seq to the end, and every page repeats the query', async () => {
    // Three pages: each invoice is paid by a record two pages later.
    const n = HISTORY_PAGE_LIMIT + 10
    const records: HistoryRecord[] = []
    for (let i = 1; i <= n; i++) records.push(invoiceRec(i, 1, `inv_${i}`))
    for (let i = 1; i <= n; i++) records.push(resolutionRec(n + i, 2, `inv_${i}`))
    const server = world(records, { obligations: [] })
    const session = newSession(server)
    session.start()
    await until(() => MockEventSource.instances.length === 1)
    MockEventSource.last.open()
    await until(() => session.getState().closed.status === 'ok')

    const reads = closedReads(server)
    expect(reads.map((c) => c.query.get('after_seq'))).toEqual([
      null,
      String(HISTORY_PAGE_LIMIT),
      String(HISTORY_PAGE_LIMIT * 2),
    ])
    for (const read of reads) {
      expect(read.query.get('from_tick')).toBe('0')
      expect(read.query.getAll('event')).toEqual(CLOSED_READ_EVENTS)
      expect(read.query.has('product_id')).toBe(false)
    }
    expect(session.getState().closed.records).toHaveLength(n)
    expect(closedIds(session)).toHaveLength(n)
    session.stop()
  })

  it('stops when the cursor does not advance', async () => {
    const server = world()
    const { session } = await connect(server)
    let asked = 0
    server.handlers['GET /history/events'] = (call) => {
      if (!isClosedRead(call)) return { body: historyResponse(server, call.query) }
      asked += 1
      // A broken server: the same cursor for ever.
      return { body: { ...historyResponse(server, call.query), next_after_seq: 3 } }
    }
    await session.readClosedObligations()
    expect(asked).toBe(2)
    expect(session.getState().closed.status).toBe('ok')
    session.stop()
  })

  it('applies the records in seq order, whatever order they are read in', async () => {
    // `inv_a`: issued (1), paid (3), issued again (5), paid again (7).
    // `inv_b`: paid (2), then issued (4): that payment is not later than its
    // invoice event, so it is not closed.
    const amount = (value: string) => ({ amount: { amount: value, currency: 'USD' } })
    const inOrder = [
      invoiceRec(1, 3, 'inv_a', amount('1.00')),
      resolutionRec(2, 3, 'inv_b'),
      resolutionRec(3, 3, 'inv_a', 'paid', { mode: 'first' }),
      invoiceRec(4, 4, 'inv_b'),
      invoiceRec(5, 4, 'inv_a', amount('5.00')),
      resolutionRec(6, 4, 'inv_b', 'failed'),
      resolutionRec(7, 5, 'inv_a', 'paid', { mode: 'second' }),
    ]
    const server = world(inOrder, { obligations: [] })
    const { session } = await connect(server)
    const expected = session.getState().closed.records
    expect(expected).toEqual([
      { invoice: inOrder[3].data, invoiceSeq: 4, resolution: inOrder[5].data, paidSeq: 2 },
      { invoice: inOrder[4].data, invoiceSeq: 5, resolution: inOrder[6].data, paidSeq: 7 },
    ])
    expect(closedIds(session)).toEqual(['inv_a'])

    // The same records in two pages, the later page first and each reversed.
    server.handlers['GET /history/events'] = (call) => {
      if (!isClosedRead(call)) return { body: historyResponse(server, call.query) }
      const first = !call.query.has('after_seq')
      return {
        body: {
          world_generation: 0,
          retained_from_tick: 3,
          retained_to_tick: 5,
          events: first ? [inOrder[6], inOrder[5], inOrder[4], inOrder[3]] : [inOrder[2], inOrder[1], inOrder[0]],
          next_after_seq: first ? 7 : null,
        },
      }
    }
    await session.readClosedObligations()
    expect(closedReads(server).slice(-2).map((c) => c.query.get('after_seq'))).toEqual([null, '7'])
    expect(session.getState().closed.records).toEqual(expected)
    const [row] = closedObligations(session.getState())
    expect(row).toMatchObject({ invoice_id: 'inv_a', ...amount('5.00') })
    expect(row.last_resolution).toMatchObject({ mode: 'second' })
    session.stop()
  })

  it('each page is bounded by the connect timeout', async () => {
    const server = world()
    // From `hang` on, the server accepts the read and never answers; the
    // request honours its abort signal as the browser's fetch does.
    let hang = false
    const fetchOrHang = ((input: RequestInfo | URL, init?: RequestInit) => {
      if (!hang || !String(input).startsWith('/history/events')) return server.fetch(input, init)
      return new Promise<Response>((_, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
      })
    }) as typeof fetch
    // The short bound is set once the session is live, so a slow test run
    // cannot time the connect itself out.
    const deps: SessionDeps = { fetch: fetchOrHang, EventSource: MockEventSource, notifyDelayMs: 0 }
    const session = new Session(deps)
    session.start()
    await settle()
    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().closed.status).toBe('ok')
    const held = session.getState().closed.records

    deps.connectTimeoutMs = 40
    hang = true
    const reading = session.readClosedObligations()
    expect(session.getState().closed.status).toBe('loading')
    await reading
    const st = session.getState()
    expect(st.closed.status).toBe('failed')
    expect(st.closed.error).toBe('timed out')
    expect(st.closed.records).toEqual(held)
    expect(notices(session)).toContain('closed obligations could not be read: timed out')
    session.stop()
  })

  it('is never sent without a live stream', async () => {
    const server = world()
    const session = newSession(server)
    // Not started.
    await session.readClosedObligations()
    session.setObligationStatus('closed')
    expect(server.calls).toHaveLength(0)
    expect(session.getState().closed.status).toBe('none')
    session.setObligationStatus('open')

    // Connecting: the snapshot is read, the stream is not open yet.
    session.start()
    await settle()
    expect(session.getState().conn).toBe('connecting')
    await session.readClosedObligations()
    session.setObligationStatus('all')
    await settle()
    expect(closedReads(server)).toHaveLength(0)
    expect(session.getState().closed.status).toBe('none')
    // The switch itself is client-local and moved.
    expect(obligationStatus(session.getState())).toBe('all')

    MockEventSource.last.open()
    await settle()
    expect(closedReads(server)).toHaveLength(1)

    // After Exit and between retries: nothing is sent, what was read stays.
    session.exit()
    const read = session.getState().closed
    const calls = server.calls.length
    await session.readClosedObligations()
    session.setObligationStatus('closed')
    expect(await session.openInvoice('inv_nowhere')).toBe(false)
    await settle()
    expect(server.calls).toHaveLength(calls)
    expect(session.getState().closed).toBe(read)
    session.stop()
  })

  it('two triggers at once make one request', async () => {
    const server = world()
    const { session } = await connect(server)
    const held = holdClosedReads(server)
    const before = closedReads(server).length

    const first = session.readClosedObligations()
    const second = session.readClosedObligations()
    session.setObligationStatus('closed')
    session.setObligationStatus('all')
    // A link to a closed row of that read waits for it too.
    const link = session.openInvoice('inv_paid_late')
    await settle()
    expect(second).toBe(first)
    expect(held).toHaveLength(1)
    expect(closedReads(server)).toHaveLength(before + 1)
    expect(session.getState().closed.status).toBe('loading')

    server.records.push(invoiceRec(8, 5, 'inv_paid_late', { payable: false }))
    held[0].answer()
    await first
    expect(await link).toBe(true)
    await settle()
    expect(closedReads(server)).toHaveLength(before + 1)
    expect(session.getState().closed.status).toBe('ok')

    // Once it has answered, the next trigger is a new request.
    void session.readClosedObligations()
    await settle()
    expect(held).toHaveLength(2)
    held[1].answer()
    await settle()
    session.stop()
  })
})

describe('closed obligations: what retained history makes of an invoice', () => {
  it('closed: paid by a later resolution, or not payable; nothing else', async () => {
    const server = world()
    const { session } = await connect(server)
    const st = session.getState()

    // The invoice event is retained for three invoices; the ghost has none.
    expect(st.closed.records.map((r) => r.invoice.invoice_id)).toEqual(['inv_paid', 'inv_np', 'inv_unpaid'])
    const rows = closedObligations(st)
    expect(rows.map((o) => o.invoice_id)).toEqual(['inv_paid', 'inv_np'])

    // A paid invoice: the invoice fields, the latest resolution, never held.
    const paid = rows[0]
    expect(paid).toMatchObject({
      invoice_id: 'inv_paid',
      invoice_category: 'fee',
      creditor_agent_id: 'v_scheme',
      debtor_agent_id: 'v_issuer',
      payable: true,
      tick_id: 3,
      on_hold: false,
    })
    expect(paid.last_resolution).toMatchObject({ invoice_id: 'inv_paid', final_status: 'paid', tick_id: 4 })

    // Not payable: closed from its issue, with no resolution.
    expect(rows[1]).toMatchObject({ invoice_id: 'inv_np', payable: false, on_hold: false, last_resolution: null })

    // Unpaid and not in `obligations[]`: history does not say it closed.
    expect(findObligation(st, 'inv_unpaid')).toBeNull()
    // A paid resolution with no retained invoice event invents no row.
    expect(findObligation(st, 'inv_ghost')).toBeNull()
    expect(st.closed.records.some((r) => r.resolution?.invoice_id === 'inv_ghost')).toBe(false)

    expect(findObligation(st, 'inv_paid')).toEqual({ row: paid, closed: true })
    session.stop()
  })

  it('an invoice still in obligations[] stays open, whatever history says', async () => {
    // History holds a paid resolution for an invoice the snapshot still lists.
    const server = world([invoiceRec(1, 4, 'inv_fee_1'), resolutionRec(2, 5, 'inv_fee_1'), invoiceRec(3, 5, 'inv_sd_1', { payable: false })])
    const { session } = await connect(server)
    const st = session.getState()
    expect(st.closed.records).toHaveLength(2)
    expect(closedObligations(st)).toEqual([])
    const found = findObligation(st, 'inv_fee_1')
    expect(found?.closed).toBe(false)
    // The open row is the snapshot's own object, with its hold state.
    expect(found?.row).toBe(st.snapshot?.obligations?.[0])
    expect(findObligation(st, 'inv_sd_1')?.row.on_hold).toBe(true)
    session.stop()
  })

  it('an invoice event emitted again after a paid resolution is open until a later one is paid', async () => {
    const records = [
      invoiceRec(1, 2, 'inv_again', { amount: { amount: '10.00', currency: 'USD' } }),
      resolutionRec(2, 2, 'inv_again', 'paid'),
      invoiceRec(3, 3, 'inv_again', { amount: { amount: '20.00', currency: 'USD' } }),
    ]
    const server = world(records, { obligations: [] })
    const { session } = await connect(server)
    expect(closedIds(session)).toEqual([])
    // The latest invoice payload is the one kept; the earlier payment stays
    // the latest resolution.
    expect(session.getState().closed.records).toEqual([
      { invoice: records[2].data, invoiceSeq: 3, resolution: records[1].data, paidSeq: 2 },
    ])

    server.records.push(resolutionRec(4, 4, 'inv_again', 'failed'))
    await session.readClosedObligations()
    expect(closedIds(session)).toEqual([])

    server.records.push(resolutionRec(5, 5, 'inv_again', 'paid'))
    await session.readClosedObligations()
    const [row] = closedObligations(session.getState())
    expect(row.invoice_id).toBe('inv_again')
    expect(row.amount).toEqual({ amount: '20.00', currency: 'USD' })
    expect(row.last_resolution).toEqual(server.records[4].data)
    session.stop()
  })

  it('keeps the latest resolution: a paid invoice stays closed when a later attempt is recorded', async () => {
    const records = [
      invoiceRec(1, 2, 'inv_x'),
      resolutionRec(2, 2, 'inv_x', 'failed'),
      resolutionRec(3, 3, 'inv_x', 'paid'),
      resolutionRec(4, 4, 'inv_x', 'failed', { mode: 'late_attempt' }),
    ]
    const server = world(records, { obligations: [] })
    const { session } = await connect(server)
    const [row] = closedObligations(session.getState())
    expect(row.invoice_id).toBe('inv_x')
    expect(row.last_resolution).toEqual(records[3].data)
    expect(session.getState().closed.records[0]).toMatchObject({ invoiceSeq: 1, paidSeq: 3 })
    session.stop()
  })

  it('a closed row is never held, and rows are in issue order', async () => {
    const records = [
      // Paid first, issued last.
      invoiceRec(5, 3, 'inv_late', { on_hold: true }),
      resolutionRec(6, 4, 'inv_late'),
      invoiceRec(1, 1, 'inv_early', { on_hold: true, payable: false }),
      invoiceRec(3, 2, 'inv_mid'),
      resolutionRec(4, 2, 'inv_mid'),
    ]
    const server = world(records, { obligations: [] })
    const { session } = await connect(server)
    const rows = closedObligations(session.getState())
    expect(rows.map((o) => o.invoice_id)).toEqual(['inv_early', 'inv_mid', 'inv_late'])
    expect(rows.map((o) => o.on_hold)).toEqual([false, false, false])
    session.stop()
  })

  it('ignores a record with no invoice id, no payload or no seq', async () => {
    const server = world([invoiceRec(1, 3, 'inv_ok', { payable: false })], { obligations: [] })
    const { session } = await connect(server)
    const good = invoiceRec(1, 3, 'inv_ok', { payable: false })
    server.handlers['GET /history/events'] = (call) => {
      if (!isClosedRead(call)) return { body: historyResponse(server, call.query) }
      return {
        body: {
          world_generation: 0,
          retained_from_tick: 3,
          retained_to_tick: 3,
          events: [
            good,
            { seq: 2, tick_id: 3, event: 'invoice_transaction_event', data: { payable: false } },
            { seq: 3, tick_id: 3, event: 'invoice_transaction_event', data: { invoice_id: '', payable: false } },
            { seq: 4, tick_id: 3, event: 'invoice_transaction_event', data: null },
            { tick_id: 3, event: 'invoice_transaction_event', data: { invoice_id: 'inv_noseq', payable: false } },
            { seq: 6, tick_id: 3, event: 'posting_entry_event', data: { invoice_id: 'inv_other_event' } },
            null,
          ],
          next_after_seq: null,
        },
      }
    }
    await session.readClosedObligations()
    expect(session.getState().closed.status).toBe('ok')
    expect(closedIds(session)).toEqual(['inv_ok'])
    session.stop()
  })

  it('keeps retained_from_tick from the response', async () => {
    const server = world()
    server.retainedFrom = 2
    const { session } = await connect(server)
    expect(session.getState().closed.retainedFromTick).toBe(2)
    expect(session.getState().retainedFromTick).toBe(2)

    // Retention moved on: the invoice of tick 3 is gone with its tick.
    server.records = server.records.filter((r) => r.tick_id >= 4)
    server.retainedFrom = 4
    await session.readClosedObligations()
    const st = session.getState()
    expect(st.closed.retainedFromTick).toBe(4)
    // Closed rows outside retention are not shown.
    expect(closedObligations(st)).toEqual([])
    expect(st.closed.records.map((r) => r.invoice.invoice_id)).toEqual(['inv_unpaid'])
    session.stop()
  })

  it('an empty store reads as ok, with nothing retained', async () => {
    const server = world([])
    const { session } = await connect(server)
    expect(session.getState().closed).toEqual({ status: 'ok', records: [], retainedFromTick: null, error: null })
    session.stop()
  })

  it('changes nothing of the snapshot: open rows and totals are the snapshot own', async () => {
    const server = world()
    const { session } = await connect(server)
    const before = session.getState().snapshot
    await session.readClosedObligations()
    const st = session.getState()
    expect(st.snapshot).toBe(before)
    expect(st.snapshot?.obligations?.map((o) => o.invoice_id)).toEqual(['inv_fee_1', 'inv_sd_1'])
    expect(st.snapshot?.ledgers).toEqual(makeSnapshot().ledgers)
    expect(st.snapshot?.containers).toEqual(makeSnapshot().containers)
    session.stop()
  })
})

describe('closed obligations: a failed read', () => {
  it('is logged, says why, leaves the open rows and keeps the rows already read', async () => {
    const server = world()
    server.retainedFrom = 3
    const { session } = await connect(server)
    const read = session.getState().closed
    expect(read.status).toBe('ok')
    const snapshot = session.getState().snapshot

    server.handlers['GET /history/events'] = () => ({ status: 500, body: { detail: 'boom' } })
    await session.readClosedObligations()
    const st = session.getState()
    expect(st.closed.status).toBe('failed')
    expect(st.closed.error).toBe('GET /history/events returned HTTP 500')
    expect(st.closed.records).toBe(read.records)
    expect(st.closed.retainedFromTick).toBe(3)
    expect(closedIds(session)).toEqual(['inv_paid', 'inv_np'])
    // Open rows are the snapshot: untouched.
    expect(st.snapshot).toBe(snapshot)
    expect(st.snapshot?.obligations?.map((o) => o.invoice_id)).toEqual(['inv_fee_1', 'inv_sd_1'])
    // A client notice in Logs, with the reason.
    const line = st.logs.logs[st.logs.logs.length - 1]
    expect(line).toMatchObject({
      event: null,
      data: null,
      tone: 'alert',
      text: 'closed obligations could not be read: GET /history/events returned HTTP 500',
    })
    expect(st.conn).toBe('live')

    // The next read that succeeds clears the failure.
    delete server.handlers['GET /history/events']
    await session.readClosedObligations()
    expect(session.getState().closed).toMatchObject({ status: 'ok', error: null })
    session.stop()
  })

  it('a rejected query carries the rejection reason of the server', async () => {
    const server = world()
    const { session } = await connect(server)
    server.handlers['GET /history/events'] = () => ({ status: 400, body: { detail: { rejection_reason: 'invalid_tick_range' } } })
    await session.readClosedObligations()
    expect(session.getState().closed.error).toBe('GET /history/events returned HTTP 400 (invalid_tick_range)')
    session.stop()
  })

  it('a failed first read leaves no rows and the open rows visible', async () => {
    const server = world()
    server.handlers['GET /history/events'] = (call) => {
      if (isClosedRead(call)) throw new Error('network down')
      return { body: historyResponse(server, call.query) }
    }
    const { session } = await connect(server)
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.closed).toEqual({ status: 'failed', records: [], retainedFromTick: null, error: 'network down' })
    expect(st.snapshot?.obligations).toHaveLength(2)
    expect(notices(session)).toContain('closed obligations could not be read: network down')
    session.stop()
  })

  it('a response for another world generation is discarded and the snapshot read again', async () => {
    const server = world()
    const { session } = await connect(server)
    const read = session.getState().closed
    const snapshots = snapshotCalls(server).length

    // Records of another world, answered under its generation.
    server.records = [invoiceRec(1, 0, 'inv_other_world', { payable: false })]
    server.historyGeneration = 7
    await session.readClosedObligations()
    await settle()
    const st = session.getState()
    expect(st.closed.status).toBe('failed')
    expect(st.closed.error).toBe('history is for world generation 7, snapshot for 0')
    // Nothing of that response is written.
    expect(st.closed.records).toBe(read.records)
    expect(findObligation(st, 'inv_other_world')).toBeNull()
    expect(notices(session)).toContain(
      'closed obligations could not be read: history is for world generation 7, snapshot for 0; reading the snapshot again',
    )
    expect(snapshotCalls(server)).toHaveLength(snapshots + 1)
    session.stop()
  })
})

describe('closed obligations: a read in flight', () => {
  it('a world reset: the late answer is not written, and the new world reads at once', async () => {
    const server = world()
    const { session, es } = await connect(server)
    const held = holdClosedReads(server)
    session.setObligationStatus('closed')
    await settle()
    expect(held).toHaveLength(1)
    expect(session.getState().closed.status).toBe('loading')

    es.emit({
      event: 'world_restarted',
      data: { world_generation: 1, snapshot: makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0, obligations: [] }) },
      seq: 8,
    })
    await settle()
    // Status none, no records; the switch is back on Open.
    expect(session.getState().closed).toEqual({ status: 'none', records: [], retainedFromTick: null, error: null })
    expect(obligationStatus(session.getState())).toBe('open')
    expect(session.getState().worldGeneration).toBe(1)

    // The operator selects Closed in the new world: a new request goes out,
    // although the old one has not been answered.
    server.snapshot = makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0, obligations: [] })
    const oldRecords = server.records
    server.records = [invoiceRec(1, 0, 'inv_new_world', { payable: false })]
    session.setObligationStatus('closed')
    await settle()
    expect(held).toHaveLength(2)

    // The old world's answer arrives late.
    held[0].answer({ body: { world_generation: 0, retained_from_tick: 3, retained_to_tick: 5, events: oldRecords, next_after_seq: null } })
    await settle()
    expect(session.getState().closed.status).toBe('loading')
    expect(session.getState().closed.records).toEqual([])

    held[1].answer()
    await settle()
    expect(session.getState().closed.status).toBe('ok')
    expect(closedIds(session)).toEqual(['inv_new_world'])
    expect(notices(session).some((t) => t.startsWith('closed obligations could not be read'))).toBe(false)
    session.stop()
  })

  it('the stream drops: the read is given up, and the next join reads again', async () => {
    const server = world()
    const { session, es } = await connect(server)
    const read = session.getState().closed
    expect(read.status).toBe('ok')
    const held = holdClosedReads(server)
    const reading = session.readClosedObligations()
    await settle()
    expect(session.getState().closed.status).toBe('loading')

    es.fail()
    // Whoever waits for the read goes on at once.
    await reading
    let st = session.getState()
    expect(st.conn).toBe('waiting')
    // Back to what it was before the read; the rows read earlier stay.
    expect(st.closed).toEqual(read)

    // Reconnect while the old request is still unanswered: the join reads.
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(held).toHaveLength(2)

    // The answer of the stream that ended is not written.
    held[0].answer({
      body: { world_generation: 0, retained_from_tick: 0, retained_to_tick: 5, events: [invoiceRec(1, 0, 'inv_stale', { payable: false })], next_after_seq: null },
    })
    await settle()
    expect(session.getState().closed.status).toBe('loading')
    expect(findObligation(session.getState(), 'inv_stale')).toBeNull()

    held[1].answer()
    await settle()
    st = session.getState()
    expect(st.closed.status).toBe('ok')
    expect(closedIds(session)).toEqual(['inv_paid', 'inv_np'])
    expect(notices(session).some((t) => t.startsWith('closed obligations could not be read'))).toBe(false)
    session.stop()
  })

  for (const leave of ['exit', 'stop'] as const) {
    it(`${leave}(): the read is given up, nothing is written late and nothing is left on "loading"`, async () => {
      const server = world()
      const held = holdClosedReads(server)
      // The first read of the session is the one in flight.
      const { session } = await connect(server)
      expect(held).toHaveLength(1)
      expect(session.getState().closed.status).toBe('loading')
      const reading = session.readClosedObligations()

      session[leave]()
      await reading
      expect(session.getState().closed).toEqual({ status: 'none', records: [], retainedFromTick: null, error: null })

      held[0].answer()
      await settle()
      expect(session.getState().closed).toEqual({ status: 'none', records: [], retainedFromTick: null, error: null })
      expect(closedIds(session)).toEqual([])
      expect(notices(session).some((t) => t.startsWith('closed obligations could not be read'))).toBe(false)
      expect(held).toHaveLength(1)

      // The next connect reads again, with a request of its own.
      if (leave === 'exit') session.reconnect()
      else session.start()
      await settle()
      MockEventSource.last.open()
      await settle()
      expect(held).toHaveLength(2)
      held[1].answer()
      await settle()
      expect(session.getState().closed.status).toBe('ok')
      expect(closedIds(session)).toEqual(['inv_paid', 'inv_np'])
      session.stop()
    })
  }

  it('a failure that arrives after Exit is not reported', async () => {
    const server = world()
    const { session } = await connect(server)
    const read = session.getState().closed
    const held = holdClosedReads(server)
    void session.readClosedObligations()
    await settle()
    session.exit()
    held[0].answer({ status: 500, body: {} })
    await settle()
    expect(session.getState().closed).toEqual(read)
    expect(notices(session).some((t) => t.startsWith('closed obligations could not be read'))).toBe(false)
    session.stop()
  })
})

describe('closed obligations: when the read runs', () => {
  it('on connect and on every reconnect', async () => {
    const server = world()
    const { session, es } = await connect(server)
    expect(closedReads(server)).toHaveLength(1)

    // Manual reconnect after a lost stream.
    es.fail()
    await settle()
    expect(closedReads(server)).toHaveLength(1)
    session.reconnect()
    await settle()
    expect(closedReads(server)).toHaveLength(1)
    MockEventSource.last.open()
    await settle()
    expect(closedReads(server)).toHaveLength(2)

    // Reconnect after Exit.
    session.exit()
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    expect(closedReads(server)).toHaveLength(3)
    expect(session.getState().closed.status).toBe('ok')
    session.stop()
  })

  it('on a reconnect after server_shutdown, for the new session', async () => {
    const server = world()
    const { session, es } = await connect(server)
    expect(closedIds(session)).toEqual(['inv_paid', 'inv_np'])
    es.emit({ event: 'server_shutdown', data: { reason: 'manual_shutdown', will_restart: true, reconnect_after_ms: 60_000 }, seq: 8 })
    es.fail()
    await settle()

    // The restarted server holds another history.
    server.snapshot = makeSnapshot({ tick_id: 0, last_event_seq: 1, obligations: [] })
    server.records = [invoiceRec(1, 0, 'inv_restarted', { payable: false })]
    session.reconnect()
    await settle()
    // The world was reset on connect: nothing of the old one is shown.
    expect(session.getState().closed).toEqual({ status: 'none', records: [], retainedFromTick: null, error: null })
    MockEventSource.last.open()
    await settle()
    expect(closedReads(server)).toHaveLength(2)
    expect(closedIds(session)).toEqual(['inv_restarted'])
    session.stop()
  })

  it('when the operator selects Closed or All, and not for Open', async () => {
    const server = world()
    const { session } = await connect(server)
    expect(obligationStatus(session.getState())).toBe('open')
    expect(session.getState().ui.scope).toEqual({})
    const reads = () => closedReads(server).length
    expect(reads()).toBe(1)

    session.setObligationStatus('closed')
    expect(obligationStatus(session.getState())).toBe('closed')
    await settle()
    expect(reads()).toBe(2)

    session.setObligationStatus('all')
    expect(obligationStatus(session.getState())).toBe('all')
    await settle()
    expect(reads()).toBe(3)

    // Selecting the same value again is the operator asking again.
    session.setObligationStatus('all')
    await settle()
    expect(reads()).toBe(4)

    session.setObligationStatus('open')
    await settle()
    expect(reads()).toBe(4)
    // Open is the default: the key is absent.
    expect(session.getState().ui.scope).toEqual({})
    expect(obligationStatus(session.getState())).toBe('open')
    // An unknown stored value reads as Open.
    session.setScope('obligationsStatus', 'everything')
    expect(obligationStatus(session.getState())).toBe('open')
    session.stop()
  })

  it('after each stream snapshot while Closed or All is shown; never while Open', async () => {
    const server = world()
    const { session, es } = await connect(server)
    const reads = () => closedReads(server).length
    expect(reads()).toBe(1)

    // Open: ticks pass, nothing is read.
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 6, 8), seq: 9 })
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 7, 10), seq: 11 })
    await settle()
    expect(reads()).toBe(1)

    session.setObligationStatus('all')
    await settle()
    expect(reads()).toBe(2)
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 8, 12), seq: 13 })
    await settle()
    expect(reads()).toBe(3)
    // A snapshot older than the one applied is dropped, and reads nothing.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 7, last_event_seq: 10 }), seq: 14 })
    await settle()
    expect(reads()).toBe(3)
    // A snapshot read by GET /snapshot is not a stream snapshot.
    await session.refreshSnapshot()
    await settle()
    expect(reads()).toBe(3)

    session.setObligationStatus('closed')
    await settle()
    expect(reads()).toBe(4)
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 9, 15), seq: 16 })
    await settle()
    expect(reads()).toBe(5)

    session.setObligationStatus('open')
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 10, 17), seq: 18 })
    await settle()
    expect(reads()).toBe(5)
    session.stop()
  })

  it('the read that follows a tick refreshes the rows without showing "loading"', async () => {
    const server = world()
    const { session, es } = await connect(server)
    const held = holdClosedReads(server)

    // The operator's own selection shows that a read is in flight.
    session.setObligationStatus('closed')
    await settle()
    expect(session.getState().closed.status).toBe('loading')
    held[0].answer()
    await settle()
    const read = session.getState().closed
    expect(read.status).toBe('ok')

    // A tick: the rows of the last read stay as they are while it is read again.
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 6, 8), seq: 9 })
    await settle()
    expect(held).toHaveLength(2)
    expect(session.getState().closed).toBe(read)
    server.records.push(invoiceRec(9, 6, 'inv_t6', { payable: false }))
    held[1].answer()
    await settle()
    expect(session.getState().closed.status).toBe('ok')
    expect(closedIds(session)).toEqual(['inv_paid', 'inv_np', 'inv_t6'])

    // After a failure the next tick's read is a visible retry.
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 7, 9), seq: 10 })
    await settle()
    held[2].answer({ status: 500, body: {} })
    await settle()
    expect(session.getState().closed.status).toBe('failed')
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 8, 10), seq: 11 })
    await settle()
    expect(session.getState().closed.status).toBe('loading')
    // Exit gives it up: back to the failure it was retrying.
    session.exit()
    expect(session.getState().closed).toMatchObject({ status: 'failed', error: 'GET /history/events returned HTTP 500' })
    session.stop()
  })

  it('an invoice that leaves obligations[] while All is shown appears as closed, still selected', async () => {
    const server = world([...closedRecords(), invoiceRec(8, 5, 'inv_fee_1')])
    const { session, es } = await connect(server)
    session.setObligationStatus('all')
    session.select('obligation', 'inv_fee_1')
    await settle()
    expect(findObligation(session.getState(), 'inv_fee_1')?.closed).toBe(false)

    // Tick 6 pays it: the resolution is recorded, the snapshot drops the row.
    server.records.push(resolutionRec(9, 6, 'inv_fee_1'))
    es.emit({ event: 'settlement_resolution_event', data: server.records[server.records.length - 1].data, seq: 9 })
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 6, 9, ['inv_fee_1']), seq: 10 })
    await settle()

    const st = session.getState()
    expect(st.snapshot?.obligations?.map((o) => o.invoice_id)).toEqual(['inv_sd_1'])
    const found = findObligation(st, 'inv_fee_1')
    expect(found?.closed).toBe(true)
    expect(found?.row.on_hold).toBe(false)
    expect(found?.row.last_resolution).toMatchObject({ final_status: 'paid', tick_id: 6 })
    expect(st.ui.selected.obligation).toBe('inv_fee_1')
    session.stop()
  })

  it('a snapshot that arrives while a read is in flight is followed by one more read', async () => {
    const server = world([...closedRecords(), invoiceRec(8, 5, 'inv_fee_1')])
    const { session, es } = await connect(server)
    const held = holdClosedReads(server)
    session.setObligationStatus('all')
    await settle()
    expect(held).toHaveLength(1)

    // Two ticks commit before the read answers. The answer was built before
    // their events, so it does not know the invoice was paid.
    const answerBeforeTicks = { body: historyResponse(server, held[0].call.query) }
    server.records.push(resolutionRec(9, 6, 'inv_fee_1'))
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 6, 9, ['inv_fee_1']), seq: 10 })
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 7, 10, ['inv_fee_1']), seq: 11 })
    await settle()
    // Still one request: the triggers folded into the read in flight.
    expect(held).toHaveLength(1)

    held[0].answer(answerBeforeTicks)
    await settle()
    // One follow-up, not one per snapshot.
    expect(held).toHaveLength(2)
    expect(findObligation(session.getState(), 'inv_fee_1')).toBeNull()
    held[1].answer()
    await settle()
    expect(held).toHaveLength(2)
    expect(findObligation(session.getState(), 'inv_fee_1')?.closed).toBe(true)
    expect(session.getState().closed.status).toBe('ok')
    session.stop()
  })

  it('no follow-up is owed once the switch is back on Open or the stream ended', async () => {
    const server = world()
    const { session, es } = await connect(server)
    const held = holdClosedReads(server)

    // A follow-up is owed, and the operator returns to Open before the read
    // answers: nothing is read per tick while Open is shown.
    session.setObligationStatus('all')
    await settle()
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 6, 8), seq: 9 })
    await settle()
    session.setObligationStatus('open')
    held[0].answer()
    await settle()
    expect(held).toHaveLength(1)
    expect(session.getState().closed.status).toBe('ok')
    // The debt does not come back with the next read.
    session.setObligationStatus('closed')
    await settle()
    expect(held).toHaveLength(2)
    held[1].answer()
    await settle()
    expect(held).toHaveLength(2)

    session.setObligationStatus('closed')
    await settle()
    expect(held).toHaveLength(3)
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 7, 9), seq: 10 })
    await settle()
    // The stream ends with a follow-up owed: it is dropped with the read.
    es.fail()
    await settle()
    held[2].answer()
    await settle()
    expect(held).toHaveLength(3)
    session.stop()
  })
})

describe('closed obligations and the Obligations selection', () => {
  it('a snapshot keeps the selection of an invoice history holds, and clears one held nowhere', async () => {
    const server = world([...closedRecords(), invoiceRec(8, 5, 'inv_fee_1')])
    const { session, es } = await connect(server)

    // A closed row stays selected through snapshots.
    session.select('obligation', 'inv_paid')
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 6, 8), seq: 9 })
    await settle()
    expect(session.getState().ui.selected.obligation).toBe('inv_paid')

    // An open row whose invoice event is retained left `obligations[]`: it is
    // a closed obligation of history, read or about to be.
    session.select('obligation', 'inv_fee_1')
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 7, 9, ['inv_fee_1']), seq: 10 })
    await settle()
    expect(session.getState().ui.selected.obligation).toBe('inv_fee_1')

    // An open row history does not hold left `obligations[]`: gone for real.
    session.select('obligation', 'inv_sd_1')
    es.emit({ event: 'state_snapshot', data: nextSnapshot(server, 8, 10, ['inv_fee_1', 'inv_sd_1']), seq: 11 })
    await settle()
    expect(session.getState().ui.selected.obligation).toBeNull()
    session.stop()
  })

  it('a read clears the selection of a closed row the server no longer retains', async () => {
    const server = world()
    const { session } = await connect(server)
    session.select('obligation', 'inv_paid')
    await session.readClosedObligations()
    expect(session.getState().ui.selected.obligation).toBe('inv_paid')

    // A failed read removes nothing.
    server.handlers['GET /history/events'] = () => ({ status: 500, body: {} })
    await session.readClosedObligations()
    expect(session.getState().ui.selected.obligation).toBe('inv_paid')
    delete server.handlers['GET /history/events']

    server.records = server.records.filter((r) => r.tick_id >= 4)
    await session.readClosedObligations()
    expect(session.getState().ui.selected.obligation).toBeNull()

    // An open row is the snapshot's: a read never clears it.
    session.select('obligation', 'inv_sd_1')
    await session.readClosedObligations()
    expect(session.getState().ui.selected.obligation).toBe('inv_sd_1')
    session.stop()
  })
})
