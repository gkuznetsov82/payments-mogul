// Handoff 93 criterion 15: current state comes from the snapshot, nothing is
// accumulated from events, and a world reset clears sections, selectors,
// fetched blocks and message read state (spec 60 §What the client holds,
// §Sub-tabs). The ids below are fixture data of an invented world.

import { beforeEach, describe, expect, it } from 'vitest'
import type { Session } from './session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, rec, settle } from '../test/harness'
import type { MockServer } from '../test/harness'
import type { HistoryRecord, LogId, SessionState, Snapshot } from '../types'

const LOGS: readonly LogId[] = ['pipeline', 'books', 'accounts', 'logs']
const money = (amount: string, currency = 'USD') => ({ amount, currency })
const notices = (session: Session) =>
  session
    .getState()
    .logs.logs.filter((e) => e.event === null)
    .map((e) => e.text)

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => {
    resolve = r
  })
  return { promise, resolve }
}

/** Ticks 0..5 with one line per list per tick, and one message per tick. */
function worldRecords(): HistoryRecord[] {
  const out: HistoryRecord[] = []
  let seq = 0
  for (let tick = 0; tick <= 5; tick++) {
    out.push(rec(++seq, tick, 'settlement_demand_event', { settlement_demand_id: `d${tick}`, amount: money('10.00') }))
    out.push(rec(++seq, tick, 'posting_entry_event', { posting_id: `p${tick}`, amount: money('10.00') }))
    out.push(rec(++seq, tick, 'value_transfer_event', { transfer_id: `t${tick}`, status: 'executed', amount: money('10.00') }))
    out.push(rec(++seq, tick, 'operator_message_event', { message_id: `m${tick}`, severity: 'warning', message_type: 'insufficient_funds', agent_id: 'v_issuer', invoice_id: 'inv_fee_1' }))
    out.push(rec(++seq, tick, 'tick_committed', {}))
  }
  return out
}

/**
 * A session with everything a reset must clear: lines in the four lists,
 * messages (one read), an Older block, selections, scope values, sub-tabs,
 * and a primary section other than the first.
 */
async function populated(): Promise<{ server: MockServer; session: Session; es: MockEventSource }> {
  const records = worldRecords()
  const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: records.length }), records })
  const { session, es } = await connect(server)
  await session.older('pipeline')
  const st = session.getState()
  expect(st.older.pipeline.fetchedLines).toBeGreaterThan(0)
  for (const log of LOGS) {
    expect(st.logs[log].length).toBeGreaterThan(0)
    session.select(log, st.logs[log][0].id)
  }
  expect(st.messages.length).toBeGreaterThan(1)
  // A commit was applied: the last tick block has something to clear.
  expect(st.lastTickSummary).toMatchObject({ tick_id: 5 })
  session.markRead(st.messages[0].id)
  session.select('message', st.messages[1].id)
  session.select('obligation', 'inv_fee_1')
  session.setSection('books')
  session.setSubtab('world', 'pops')
  session.setSubtab('books', 'movements')
  session.setSubtab('accounts', 'movements')
  session.setScope('booksProduct', 'p_card')
  session.setScope('worldPop', 'pop_a')
  return { server, session, es }
}

/** `lastTick`: the tick of the commit the new world's fill carried, or null
 *  when the client has seen no commit of the new world. */
function expectCleared(st: SessionState, resetCount: number, lastTick: number | null = null): void {
  expect(st.resetCount).toBe(resetCount)
  // The last tick block of the old world is gone (criterion 15).
  if (lastTick === null) expect(st.lastTickSummary).toBeNull()
  else expect(st.lastTickSummary).toMatchObject({ tick_id: lastTick })
  // Nothing of the old world is left in the four lists.
  for (const log of ['pipeline', 'books', 'accounts'] as const) {
    expect(st.logs[log].filter((e) => typeof e.data?.posting_id === 'string' && /^p[0-5]$/.test(e.data.posting_id))).toEqual([])
    expect(st.logs[log].filter((e) => /^[dt][0-5]$/.test(String(e.data?.settlement_demand_id ?? e.data?.transfer_id ?? '')))).toEqual([])
  }
  expect(st.logs.logs.filter((e) => e.event === 'operator_message_event')).toEqual([])
  expect(st.messages).toEqual([])
  for (const log of LOGS) {
    expect(st.older[log]).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
  }
  expect(st.ui.selected).toEqual({ pipeline: null, books: null, accounts: null, logs: null, obligation: null, message: null })
  expect(st.ui.scope).toEqual({})
  expect(st.ui.subtab).toEqual({ world: 'summary', books: 'ledgers', accounts: 'balances' })
  // The primary section stays where the operator left it.
  expect(st.ui.section).toBe('books')
  expect(st.logs.logs.some((e) => e.event === null && /world_state_reset/.test(e.text))).toBe(true)
}

describe('criterion 15: current state is the snapshot', () => {
  beforeEach(() => MockEventSource.reset())

  it('replaces state.snapshot with each state_snapshot', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 0 }) })
    const { session, es } = await connect(server)
    expect(session.getState().snapshot).toEqual(server.snapshot)

    const next = makeSnapshot({
      tick_id: 6,
      run_mode: 'running',
      simulation_date: '2030-03-07',
      default_currency: 'EUR',
      speed_multiplier: 3,
      last_event_seq: 9,
      obligations: [],
      ledgers: [],
      containers: [],
      pops: {},
    })
    next.config = { ...next.config, amount_scale_dp: 4 }
    es.emit({ event: 'state_snapshot', data: next, seq: 10 })
    await settle()
    const st = session.getState()
    expect(st.snapshot).toEqual(next)
    expect(st.tickId).toBe(6)
    expect(st.runMode).toBe('running')
    expect(st.simulationDate).toBe('2030-03-07')
    expect(st.defaultCurrency).toBe('EUR')
    expect(st.speed).toBe(3)
    expect(st.amountScaleDp).toBe(4)
    // Rows that left the snapshot are gone: nothing is merged with the old one.
    expect(st.snapshot?.obligations).toEqual([])
    expect(st.snapshot?.containers).toEqual([])
    session.stop()
  })

  it('adds no field the server did not send and invents no default for an absent one', async () => {
    const bare: Snapshot = { tick_id: 2, run_mode: 'paused', world_generation: 0, last_event_seq: 0 }
    const server = createServer({ snapshot: bare })
    const { session, es } = await connect(server)
    const st = session.getState()
    expect(st.snapshot).toEqual(bare)
    for (const key of ['obligations', 'ledgers', 'containers', 'vendors', 'pops', 'mal', 'config', 'default_currency']) {
      expect(key in (st.snapshot ?? {})).toBe(false)
    }
    expect(st.defaultCurrency).toBe('')
    expect(st.simulationDate).toBe('')
    expect(st.conn).toBe('live')
    // With no depth in the snapshot the window is the Stage 1 default of
    // spec 60 §Depth, and no maximum is assumed.
    expect(st.historyTicks).toBe(7)
    expect(st.historyMaxTicks).toBeNull()
    // A later snapshot that carries the fields shows them.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 3, last_event_seq: 1 }), seq: 2 })
    await settle()
    expect(session.getState().snapshot?.obligations).toHaveLength(2)
    expect(session.getState().defaultCurrency).toBe('USD')
    session.stop()
  })

  it('sums nothing from events: balances, ledger totals and obligations move only with a snapshot', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 0 }) })
    const { session, es } = await connect(server)
    const before = JSON.stringify(session.getState().snapshot)
    const held = session.getState().snapshot

    const amount = money('500.00')
    es.emit({ event: 'value_transfer_event', seq: 1, data: { tick_id: 6, transfer_id: 't1', status: 'executed', amount, source_container_path: '[Container][Own-Funds][v_issuer]', destination_container_path: '[Vault][p_scheme]' } })
    es.emit({ event: 'posting_entry_event', seq: 2, data: { tick_id: 6, posting_id: 'p1', amount, source_ledger_path: '[Payables][p_card][To-p_scheme]', destination_ledger_path: '[Receivables][p_scheme][From-p_card]' } })
    es.emit({ event: 'invoice_transaction_event', seq: 3, data: { tick_id: 6, invoice_id: 'inv_new', amount, payable: true, status: 'invoiced', creditor_agent_id: 'v_scheme', debtor_agent_id: 'v_issuer' } })
    es.emit({ event: 'settlement_resolution_event', seq: 4, data: { tick_id: 6, invoice_id: 'inv_fee_1', settled_amount: money('42.10'), residual_amount: money('0.00'), mode: 'autopay', final_status: 'paid' } })
    es.emit({ event: 'operator_action_ack_event', seq: 5, data: { tick_id: 6, action: 'hold', entity_type: 'invoice', entity_id: 'inv_fee_1', accepted: false, rejection_reason: 'unknown_entity' } })
    es.emit({ event: 'tick_committed', seq: 6, data: { tick_id: 6, transact_amount: money('500.00'), income_amount: money('9.00') } })
    await settle()

    const st = session.getState()
    // The lines are there; the state is untouched.
    expect(st.logs.accounts).toHaveLength(1)
    expect(st.logs.books).toHaveLength(2)
    expect(st.logs.pipeline).toHaveLength(1)
    expect(st.snapshot).toBe(held)
    expect(JSON.stringify(st.snapshot)).toBe(before)
    expect(st.snapshot?.obligations?.map((o) => o.invoice_id)).toEqual(['inv_fee_1', 'inv_sd_1'])
    expect(st.snapshot?.containers?.map((c) => c.current_balance)).toEqual([9000, 15100.25, 777])
    expect(st.snapshot?.ledgers?.map((l) => l.net_amount)).toEqual([money('42.10'), money('42.10')])
    expect(st.tickId).toBe(5)

    // Only the snapshot closes the obligation and moves the totals.
    const after = makeSnapshot({ tick_id: 6, last_event_seq: 6 })
    after.obligations = (after.obligations ?? []).filter((o) => o.invoice_id !== 'inv_fee_1')
    es.emit({ event: 'state_snapshot', data: after, seq: 7 })
    await settle()
    expect(session.getState().snapshot?.obligations?.map((o) => o.invoice_id)).toEqual(['inv_sd_1'])
    session.stop()
  })

  it('holds no accumulator beside the snapshot', async () => {
    const server = createServer()
    const { session } = await connect(server)
    // The whole client state: a new key here is a new thing to review against
    // criterion 15.
    expect(Object.keys(session.getState()).sort()).toEqual(
      [
        'amountScaleDp',
        'banner',
        // Handoff 94: what the closed-obligation read returned from retained
        // history. It is replaced by each read, never built up from events.
        'closed',
        'conn',
        'defaultCurrency',
        // Handoff 95: the Flows view state (focus, hop count, layers). The
        // operator sets it; no event adds to it.
        'flows',
        // Handoff 95: a mark, the lowest tick whose events are held in full.
        // It is set by a fill, a join or a tick opening, never summed. Flow
        // figures are computed from the held lines of one tick when drawn.
        'flowsHeldFrom',
        'historyMaxTicks',
        'historyTicks',
        'intakeOpen',
        'lastAck',
        'lastCommittedTick',
        'lastControl',
        'lastTickSummary',
        'lineCap',
        // Handoff 94: the sentence of a link that led nowhere.
        'linkNotice',
        'logs',
        'messages',
        'older',
        'reconnectAt',
        'resetCount',
        'retainedFromTick',
        'runMode',
        'simulationDate',
        'snapshot',
        'speed',
        'tickId',
        'timing',
        'ui',
        'worldGeneration',
      ].sort(),
    )
    // Neither holds an amount or a count of the world: the Flows state is
    // ids, an integer from 0 through 8 and four switches, the mark a tick id.
    // Handoff 103 added how the diagram is drawn, which is no figure of the
    // world either: two gaps, the Motion switch, the places of dropped
    // nodes, pan and zoom, and whether the view is still to be fitted.
    const st = session.getState()
    expect(st.flows).toEqual({
      focus: null,
      hops: 1,
      layers: { money: true, settlement: true, population: false, messages: false },
      gaps: { node: 48, layer: 160 },
      motion: true,
      dragged: {},
      view: { x: 0, y: 0, zoom: 1 },
      fitPending: true,
    })
    expect(st.flowsHeldFrom).toBe(3)
    session.stop()
  })

  it('clears the selected obligation when it leaves the snapshot, and keeps it while it stays', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 0 }) })
    const { session, es } = await connect(server)
    session.select('obligation', 'inv_sd_1')
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 1 }), seq: 2 })
    await settle()
    expect(session.getState().ui.selected.obligation).toBe('inv_sd_1')

    const closed = makeSnapshot({ tick_id: 7, last_event_seq: 2 })
    closed.obligations = (closed.obligations ?? []).filter((o) => o.invoice_id !== 'inv_sd_1')
    es.emit({ event: 'state_snapshot', data: closed, seq: 3 })
    await settle()
    expect(session.getState().ui.selected.obligation).toBeNull()
    session.stop()
  })

  it('getState is stable between changes and replaces only what changed', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 0 }) })
    const { session, es } = await connect(server)
    const a = session.getState()
    expect(session.getState()).toBe(a)
    let notified = 0
    const unsubscribe = session.subscribe(() => {
      notified += 1
    })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p1' }, seq: 1 })
    await settle()
    const b = session.getState()
    expect(notified).toBeGreaterThan(0)
    expect(b).not.toBe(a)
    expect(b.logs.books).not.toBe(a.logs.books)
    expect(a.logs.books).toHaveLength(0)
    expect(b.logs.books).toHaveLength(1)
    // Lists that did not change keep their identity, so their views do not re-render.
    expect(b.logs.pipeline).toBe(a.logs.pipeline)
    expect(b.messages).toBe(a.messages)
    unsubscribe()
    session.stop()
  })
})

describe('criterion 15: a stale read while the stream is live', () => {
  beforeEach(() => MockEventSource.reset())

  it('is dropped when the stream already delivered a newer snapshot, and resets nothing', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 3 }), records: [rec(1, 5, 'posting_entry_event', { posting_id: 'p1' })] })
    const { session, es } = await connect(server)
    session.select('books', session.getState().logs.books[0].id)

    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /snapshot'] = () => gate.promise
    const read = session.refreshSnapshot()
    await settle()
    // The stream moves on while the read is in flight.
    const newer = makeSnapshot({ tick_id: 7, last_event_seq: 20 })
    es.emit({ event: 'state_snapshot', data: newer, seq: 21 })
    await settle()
    // The read answers with what the server held when it was asked.
    gate.resolve({ body: makeSnapshot({ tick_id: 5, last_event_seq: 3 }) })
    await read
    await settle()

    const st = session.getState()
    expect(st.tickId).toBe(7)
    expect(st.snapshot).toEqual(newer)
    expect(st.resetCount).toBe(0)
    expect(st.logs.books).toHaveLength(1)
    expect(st.ui.selected.books).not.toBeNull()
    expect(notices(session).some((t) => /world_state_reset/.test(t))).toBe(false)
    session.stop()
  })

  it('is dropped when it is of the same tick but an older last_event_seq', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 3 }) })
    const { session, es } = await connect(server)
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /snapshot'] = () => gate.promise
    const read = session.refreshSnapshot()
    await settle()
    const newer = makeSnapshot({ tick_id: 5, run_mode: 'running', last_event_seq: 8 })
    es.emit({ event: 'state_snapshot', data: newer, seq: 9 })
    await settle()
    gate.resolve({ body: makeSnapshot({ tick_id: 5, run_mode: 'paused', last_event_seq: 3 }) })
    await read
    await settle()
    expect(session.getState().runMode).toBe('running')
    expect(session.getState().snapshot).toEqual(newer)
    expect(session.getState().resetCount).toBe(0)
    session.stop()
  })

  it('a read that is not stale is applied', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 3 }) })
    const { session } = await connect(server)
    const held = makeSnapshot({ tick_id: 5, last_event_seq: 3 })
    held.obligations = (held.obligations ?? []).map((o) => ({ ...o, on_hold: true }))
    server.snapshot = held
    await session.refreshSnapshot()
    expect(session.getState().snapshot?.obligations?.every((o) => o.on_hold)).toBe(true)
    expect(session.getState().resetCount).toBe(0)
    session.stop()
  })

  it('a failed read is logged and leaves the state as it was', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 3 }) })
    const { session } = await connect(server)
    const held = session.getState().snapshot
    server.handlers['GET /snapshot'] = () => ({ status: 503, body: {} })
    await session.refreshSnapshot()
    expect(session.getState().snapshot).toBe(held)
    expect(notices(session).some((t) => /snapshot read failed/.test(t) && /503/.test(t))).toBe(true)
    expect(session.getState().conn).toBe('live')
    session.stop()
  })

  it('folds reads asked for while one is in flight into one more read', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 3 }) })
    const { session } = await connect(server)
    const base = server.callsTo('GET', '/snapshot').length
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /snapshot'] = () => {
      delete server.handlers['GET /snapshot']
      return gate.promise
    }
    const first = session.refreshSnapshot()
    void session.refreshSnapshot()
    void session.refreshSnapshot()
    await settle()
    expect(server.callsTo('GET', '/snapshot')).toHaveLength(base + 1)
    server.snapshot = makeSnapshot({ tick_id: 5, speed_multiplier: 2, last_event_seq: 4 })
    gate.resolve({ body: makeSnapshot({ tick_id: 5, last_event_seq: 3 }) })
    await first
    await settle()
    expect(server.callsTo('GET', '/snapshot')).toHaveLength(base + 2)
    // The last word is the read made after the last request.
    expect(session.getState().speed).toBe(2)
    session.stop()
  })
})

describe('criterion 15: a stream snapshot that arrives after a newer read', () => {
  beforeEach(() => MockEventSource.reset())

  it('is not a new world: it is dropped and the stream catches up', async () => {
    // The read and the stream travel on different connections. In a fast run
    // the read can be answered by a later tick than the stream snapshot the
    // browser has not handled yet.
    const records = worldRecords()
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: records.length }), records })
    const { session, es } = await connect(server)
    session.select('books', session.getState().logs.books[0].id)
    const messages = session.getState().messages.length

    const ahead = makeSnapshot({ tick_id: 7, last_event_seq: 50 })
    server.snapshot = ahead
    await session.refreshSnapshot()
    expect(session.getState().tickId).toBe(7)

    // The stream now delivers the snapshot of tick 6, emitted before the read.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 40 }), seq: 41 })
    await settle()
    let st = session.getState()
    expect(st.resetCount).toBe(0)
    expect(st.tickId).toBe(7)
    expect(st.snapshot).toEqual(ahead)
    expect(st.messages).toHaveLength(messages)
    expect(st.ui.selected.books).not.toBeNull()
    expect(st.logs.books.length).toBeGreaterThan(0)

    // The events of the ticks in between are still applied, each once.
    es.emit({ event: 'posting_entry_event', data: { tick_id: 7, posting_id: 'late' }, seq: 45 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 7, last_event_seq: 50 }), seq: 51 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 8, last_event_seq: 60 }), seq: 61 })
    await settle()
    st = session.getState()
    expect(st.resetCount).toBe(0)
    expect(st.tickId).toBe(8)
    expect(st.logs.books.some((e) => e.data?.posting_id === 'late')).toBe(true)
    session.stop()
  })
})

describe('criterion 15: a world reset', () => {
  beforeEach(() => MockEventSource.reset())

  it('world_restarted clears lists, messages, fetched blocks, selections, scope and sub-tabs', async () => {
    const { session, es } = await populated()
    const fresh = makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0, obligations: [] })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: fresh }, seq: 1 })
    await settle()
    const st = session.getState()
    expectCleared(st, 1)
    expect(st.snapshot).toEqual(fresh)
    expect(st.worldGeneration).toBe(1)
    expect(st.tickId).toBe(0)
    expect(st.logs.pipeline).toEqual([])
    expect(st.logs.books).toEqual([])
    expect(st.logs.accounts).toEqual([])
    // The event that reset the world is the first thing the new Logs shows.
    expect(st.logs.logs.filter((e) => e.event !== null).map((e) => e.event)).toEqual(['world_restarted'])
    session.stop()
  })

  it('a whole reload (shutdown notice, restarting, restarted, snapshot) resets exactly once', async () => {
    const { session, es } = await populated()
    es.emit({ event: 'server_shutdown', data: { reason: 'config_reload_restart', reconnect_after_ms: 2000, will_restart: true }, seq: 31 })
    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_requested' }, seq: 32 })
    await settle()
    // Displayed world state is replaced only after the restart is confirmed.
    expect(session.getState().resetCount).toBe(0)
    expect(session.getState().logs.pipeline.length).toBeGreaterThan(0)
    expect(session.getState().snapshot?.tick_id).toBe(5)

    const fresh = makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0 })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: fresh }, seq: 1 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 1 }), seq: 2 })
    await settle()
    expectCleared(session.getState(), 1)
    expect(session.getState().banner).toBeNull()
    expect(session.getState().conn).toBe('live')
    session.stop()
  })

  it('a snapshot of another world_generation resets', async () => {
    const { session, es } = await populated()
    const other = makeSnapshot({ tick_id: 5, world_generation: 3, last_event_seq: 0 })
    es.emit({ event: 'state_snapshot', data: other, seq: 1 })
    await settle()
    const st = session.getState()
    expectCleared(st, 1)
    expect(st.snapshot).toEqual(other)
    expect(st.worldGeneration).toBe(3)
    // Events of the new world are applied from its first seq.
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'fresh' }, seq: 2 })
    await settle()
    expect(session.getState().logs.books.map((e) => e.data?.posting_id)).toEqual(['fresh'])
    session.stop()
  })

  it('a stream snapshot whose tick moved backwards, and which is not an older one, resets', async () => {
    const { session, es } = await populated()
    // Same generation, a lower tick, and a `last_event_seq` that is not behind
    // the one applied: this is not a late delivery, it is another world.
    const earlier = makeSnapshot({ tick_id: 2, world_generation: 0, last_event_seq: 31 })
    es.emit({ event: 'state_snapshot', data: earlier, seq: 32 })
    await settle()
    const st = session.getState()
    expectCleared(st, 1)
    expect(st.tickId).toBe(2)
    expect(st.snapshot).toEqual(earlier)
    session.stop()
  })

  it('a reconnect that finds the tick moved backwards resets: the server process was replaced', async () => {
    const { server, session, es } = await populated()
    // No server_shutdown was seen. The new process starts again at generation
    // 0 with its own seq, so only the tick tells the worlds apart.
    es.fail()
    await settle()
    server.snapshot = makeSnapshot({ tick_id: 1, world_generation: 0, last_event_seq: 2 })
    server.records = [
      rec(1, 1, 'posting_entry_event', { posting_id: 'new-process' }),
      rec(2, 1, 'tick_committed', {}),
    ]
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('live')
    // The fill of the new world carries its own commit of tick 1.
    expectCleared(st, 1, 1)
    expect(st.tickId).toBe(1)
    // The new world's events are applied from its first seq, not taken for
    // duplicates of the old world's.
    expect(st.logs.books.map((e) => e.data?.posting_id)).toEqual(['new-process'])
    session.stop()
  })

  it('a snapshot of the same world and a later tick does not reset', async () => {
    const { session, es } = await populated()
    const selected = { ...session.getState().ui.selected }
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 5, last_event_seq: 30 }), seq: 31 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 31 }), seq: 32 })
    await settle()
    const st = session.getState()
    expect(st.resetCount).toBe(0)
    expect(st.ui.selected).toEqual(selected)
    expect(st.ui.subtab).toEqual({ world: 'pops', books: 'movements', accounts: 'movements' })
    expect(st.ui.scope).toEqual({ booksProduct: 'p_card', worldPop: 'pop_a' })
    expect(st.messages.length).toBeGreaterThan(0)
    session.stop()
  })

  it('a reconnect after server_shutdown resets even when tick and generation show no change', async () => {
    const { server, session, es } = await populated()
    es.emit({ event: 'server_shutdown', data: { reason: 'manual_shutdown', reconnect_after_ms: 60_000, will_restart: true }, seq: 31 })
    es.fail()
    await settle()
    // Until the reconnect succeeds, what was shown stays.
    expect(session.getState().resetCount).toBe(0)
    expect(session.getState().messages.length).toBeGreaterThan(0)
    expect(session.getState().conn).toBe('waiting')

    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(1)
    expect(st.ui.selected).toEqual({ pipeline: null, books: null, accounts: null, logs: null, obligation: null, message: null })
    expect(st.ui.scope).toEqual({})
    expect(st.ui.subtab).toEqual({ world: 'summary', books: 'ledgers', accounts: 'balances' })
    expect(st.ui.section).toBe('books')
    expect(st.older.pipeline).toEqual({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
    // The window is rebuilt from the server: every message is unread again and
    // the block Older fetched is gone.
    expect(st.messages.map((m) => m.message.message_id)).toEqual(['m3', 'm4', 'm5'])
    expect(st.messages.every((m) => m.message.read === false)).toBe(true)
    expect(st.logs.pipeline.map((e) => e.data?.settlement_demand_id)).toEqual(['d3', 'd4', 'd5'])
    expect(st.snapshot).toEqual(server.snapshot)
    session.stop()
  })

  // Audit "reset-notice-tick-zero". Spec 60 §What the client holds: a client
  // notice belongs to the tick that was current when it was written. The reset
  // notice is written for the world it announces, so it is held for N ticks of
  // that world. N = 3 in the fixture; the worlds below are at tick >= N.
  const resetNotice = (session: Session) =>
    session.getState().logs.logs.find((e) => e.event === null && /world_state_reset/.test(e.text))
  const logTicks = (session: Session) => session.getState().logs.logs.map((e) => e.tick)
  const commit = (es: MockEventSource, tick: number, seq: number) =>
    es.emit({ event: 'tick_committed', data: { tick_id: tick, inter_tick_wait_ms: 0 }, seq })

  it('the reset notice of a reconnect after server_shutdown is still in Logs when the session is live, and leaves with its tick', async () => {
    const { session, es } = await populated()
    es.emit({ event: 'server_shutdown', data: { reason: 'manual_shutdown', reconnect_after_ms: 60_000, will_restart: true }, seq: 31 })
    es.fail()
    await settle()
    session.reconnect()
    await settle()
    const next = MockEventSource.last
    next.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().resetCount).toBe(1)
    // The server is at tick 5: the notice is of tick 5, not of tick 0.
    const notice = resetNotice(session)
    expect(notice?.text).toMatch(/reconnected_after_server_shutdown/)
    expect(notice?.tick).toBe(5)

    // The notice sits above the filled lines of ticks 3..5. The window still
    // trims them: T = 6, N = 3 leaves no entry of a tick <= 3.
    expect(Math.min(...logTicks(session))).toBe(3)
    commit(next, 6, 31)
    await settle()
    expect(resetNotice(session)).toBeDefined()
    expect(Math.min(...logTicks(session))).toBe(4)
    commit(next, 7, 32)
    await settle()
    expect(resetNotice(session)).toBeDefined()
    expect(Math.min(...logTicks(session))).toBe(5)
    // T = 8: tick 5 leaves, the notice with it.
    commit(next, 8, 33)
    await settle()
    expect(resetNotice(session)).toBeUndefined()
    expect(Math.min(...logTicks(session))).toBe(6)
    session.stop()
  })

  it('the reset notice of an "event sequence moved backwards" reconnect is still in Logs when the session is live', async () => {
    const { server, session, es } = await populated()
    es.fail()
    await settle()
    // A replaced server process that was not announced: generation 0, a tick
    // that is not lower, its own low seq, and no commit in the window yet.
    server.snapshot = makeSnapshot({ tick_id: 6, world_generation: 0, last_event_seq: 1 })
    server.records = [rec(1, 6, 'posting_entry_event', { posting_id: 'new-process' })]
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('live')
    expectCleared(st, 1)
    const notice = resetNotice(session)
    expect(notice?.text).toMatch(/event sequence moved backwards/)
    expect(notice?.tick).toBe(6)
    expect(st.logs.books.map((e) => e.data?.posting_id)).toEqual(['new-process'])
    session.stop()
  })

  it('the reset notice of a snapshot mismatch found by a reconnect is still in Logs when the session is live', async () => {
    const { server, session, es } = await populated()
    es.fail()
    await settle()
    // Another world generation at tick 7, with a seq that is not behind.
    server.snapshot = makeSnapshot({ tick_id: 7, world_generation: 2, last_event_seq: 40 })
    server.records = [rec(40, 7, 'posting_entry_event', { posting_id: 'other-world' })]
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('live')
    expectCleared(st, 1)
    const notice = resetNotice(session)
    expect(notice?.text).toMatch(/snapshot mismatch/)
    expect(notice?.tick).toBe(7)
    session.stop()
  })

  it('the reset notice of a snapshot mismatch on the stream is held past the next commit', async () => {
    const { session, es } = await populated()
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 5, world_generation: 3, last_event_seq: 0 }), seq: 1 })
    await settle()
    expect(resetNotice(session)?.tick).toBe(5)
    commit(es, 6, 2)
    await settle()
    // T = 6, N = 3: an entry of tick 5 stays.
    expect(resetNotice(session)).toBeDefined()
    expect(session.getState().lastTickSummary).toMatchObject({ tick_id: 6 })
    session.stop()
  })

  it('the reset notice of a world_restarted takes the tick of the snapshot it embeds', async () => {
    const { session, es } = await populated()
    const restored = makeSnapshot({ tick_id: 4, world_generation: 1, last_event_seq: 0 })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 4, snapshot: restored }, seq: 1 })
    await settle()
    expectCleared(session.getState(), 1)
    expect(resetNotice(session)?.tick).toBe(4)
    commit(es, 5, 2)
    await settle()
    expect(resetNotice(session)).toBeDefined()
    session.stop()
  })

  it('an unexpected close and a reconnect to the same world reset nothing and duplicate nothing', async () => {
    const { server, session, es } = await populated()
    const before = session.getState()
    const readId = before.messages[0].id
    es.fail()
    await settle()
    server.records.push(rec(31, 5, 'posting_entry_event', { posting_id: 'while-away' }))
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(0)
    expect(st.ui.selected).toEqual(before.ui.selected)
    expect(st.ui.scope).toEqual(before.ui.scope)
    expect(st.ui.subtab).toEqual(before.ui.subtab)
    expect(st.messages.map((m) => m.id)).toEqual(before.messages.map((m) => m.id))
    expect(st.messages.find((m) => m.id === readId)?.message.read).toBe(true)
    for (const log of ['pipeline', 'books', 'accounts'] as const) {
      const seqs = st.logs[log].map((e) => e.seq)
      expect(new Set(seqs).size).toBe(seqs.length)
    }
    expect(st.logs.books.map((e) => e.data?.posting_id)).toEqual(['p3', 'p4', 'p5', 'while-away'])
    expect(st.older.pipeline.fetchedLines).toBe(before.older.pipeline.fetchedLines)
    session.stop()
  })

  it('a world reset while a snapshot read is in flight does not bring the old world back', async () => {
    const { server, session, es } = await populated()
    const gate = deferred<{ body: unknown }>()
    server.handlers['GET /snapshot'] = () => gate.promise
    const read = session.refreshSnapshot()
    await settle()
    const fresh = makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0 })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: fresh }, seq: 1 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 1 }), seq: 2 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 1, posting_id: 'new-world' }, seq: 3 })
    await settle()
    // The read was answered by the world that is gone.
    gate.resolve({ body: makeSnapshot({ tick_id: 5, world_generation: 0, last_event_seq: 30 }) })
    await read
    await settle()
    const st = session.getState()
    expect(st.worldGeneration).toBe(1)
    expect(st.tickId).toBe(0)
    expect(st.resetCount).toBe(1)
    expect(st.logs.books.map((e) => e.data?.posting_id)).toEqual(['new-world'])
    session.stop()
  })
})

describe('criterion 15: client-local view state', () => {
  beforeEach(() => MockEventSource.reset())

  it('keeps sub-tab, scope and selection in the store and sends nothing for them', async () => {
    const server = createServer()
    const session = newSession(server)
    session.setSection('accounts')
    session.setSubtab('accounts', 'movements')
    session.setScope('accountsProduct', 'p_card')
    session.setScope('accountsProduct', undefined)
    session.select('obligation', 'inv_fee_1')
    const st = session.getState()
    expect(st.ui.section).toBe('accounts')
    expect(st.ui.subtab.accounts).toBe('movements')
    expect(st.ui.scope.accountsProduct).toBeUndefined()
    expect(st.ui.selected.obligation).toBe('inv_fee_1')
    expect(server.calls).toEqual([])
    expect(MockEventSource.instances).toHaveLength(0)
    // Leaving a section and returning shows the same sub-tab.
    session.setSection('world')
    session.setSection('accounts')
    expect(session.getState().ui.subtab.accounts).toBe('movements')
  })

  // Audit "selection-keys-lag-store-notify". Spec 60: "A filter change, a
  // selection and an operator action refresh the affected block at once."
  // Stream events are coalesced; the operator's own changes are not.
  describe('tells listeners at once', () => {
    /** A live session whose coalesced notification is 10 s away. No timer is
     *  advanced, so a listener call here did not come from that timer. */
    async function slow() {
      const server = createServer({
        snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 2 }),
        records: [
          rec(1, 5, 'posting_entry_event', { posting_id: 'p1' }),
          rec(2, 5, 'operator_message_event', { message_id: 'm1', severity: 'warning', message_type: 'insufficient_funds', agent_id: 'v_issuer', invoice_id: 'inv_fee_1' }),
        ],
      })
      const { session, es } = await connect(server, { notifyDelayMs: 10_000 })
      const seen: SessionState[] = []
      const unsubscribe = session.subscribe(() => seen.push(session.getState()))
      const end = () => {
        unsubscribe()
        session.stop()
        // Cancels the 10 s notification still pending.
        session.flush()
      }
      return { server, session, es, seen, end }
    }

    it('a stream event alone does not tell listeners before the delay', async () => {
      const { session, es, seen, end } = await slow()
      es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p2' }, seq: 3 })
      es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 5, last_event_seq: 3 }), seq: 4 })
      await settle()
      // The state has the line; the listener has not been called for it.
      expect(session.getState().logs.books.map((e) => e.data?.posting_id)).toEqual(['p1', 'p2'])
      expect(seen).toHaveLength(0)
      end()
    })

    const setters: [string, (session: Session) => void, (st: SessionState) => unknown, unknown][] = [
      ['select', (session) => session.select('books', session.getState().logs.books[0].id), (st) => st.ui.selected.books === st.logs.books[0].id, true],
      ['setScope', (session) => session.setScope('booksProduct', 'p_card'), (st) => st.ui.scope.booksProduct, 'p_card'],
      ['setSection', (session) => session.setSection('books'), (st) => st.ui.section, 'books'],
      ['setSubtab', (session) => session.setSubtab('books', 'movements'), (st) => st.ui.subtab.books, 'movements'],
      ['markRead', (session) => session.markRead(session.getState().messages[0].id), (st) => st.messages[0].message.read, true],
      ['drillToObligation', (session) => void session.drillToObligation(session.getState().messages[0].id), (st) => st.ui.selected.obligation, 'inv_fee_1'],
    ]

    for (const [name, act, read, expected] of setters) {
      it(`${name} tells listeners at once, with the new state`, async () => {
        const { session, seen, end } = await slow()
        expect(seen).toHaveLength(0)
        act(session)
        // Synchronously: before any timer or promise could run.
        expect(seen).toHaveLength(1)
        expect(read(seen[0])).toEqual(expected)
        // The same value again changes nothing and tells nobody.
        if (name !== 'drillToObligation') {
          act(session)
          expect(seen).toHaveLength(1)
        }
        end()
      })
    }
  })
})
