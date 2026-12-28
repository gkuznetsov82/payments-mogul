// Handoff 93 criteria 5 and 6: pause pending, world restart, server shutdown,
// retry policy, manual Reconnect and Exit (spec 52 §Shutdown and reconnect
// contract, §Manual reconnect; spec 12 §Realtime robustness). The ids below
// are fixture data of an invented world.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Session, canReconnect, countdownText } from './session'
import { MockEventSource, createServer, makeSnapshot, newSession, rec } from '../test/harness'
import type { MockServer } from '../test/harness'
import type { HistoryRecord, LogEntry, Payload } from '../types'

// Every test here runs on fake timers: retry delays are advanced, not waited.

/** Let promise chains and zero-delay timers run without moving the clock. */
async function drain(rounds = 12): Promise<void> {
  for (let i = 0; i < rounds; i++) await vi.advanceTimersByTimeAsync(0)
}

async function advance(ms: number): Promise<void> {
  await vi.advanceTimersByTimeAsync(ms)
  await drain()
}

const clientLines = (session: Session): LogEntry[] => session.getState().logs.logs.filter((e) => e.event === null)
const notices = (session: Session): string[] => clientLines(session).map((e) => e.text)
const snapshotReads = (server: MockServer): number => server.callsTo('GET', '/snapshot').length
const openStreams = (): MockEventSource[] => MockEventSource.instances.filter((es) => !es.closed)

function baseRecords(): HistoryRecord[] {
  return [
    rec(1, 4, 'value_transfer_event', { transfer_id: 't1', status: 'executed' }),
    rec(2, 5, 'posting_entry_event', { posting_id: 'p1' }),
    rec(3, 5, 'tick_committed', {}),
  ]
}

async function connected(deps: Parameters<typeof newSession>[1] = {}, snapshot: Payload = {}) {
  const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3, run_mode: 'running', ...snapshot }), records: baseRecords() })
  const session = newSession(server, deps)
  session.start()
  await drain()
  const es = MockEventSource.last
  es.open()
  await drain()
  expect(session.getState().conn).toBe('live')
  return { server, session, es }
}

const SHUTDOWN = { reason: 'manual_shutdown', grace_period_ms: 500, reconnect_after_ms: 3000 }

beforeEach(() => {
  MockEventSource.reset()
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('criterion 5: pause pending and pause_cancelled', () => {
  it('pause_requested shows pause pending; the post-commit snapshot shows paused', async () => {
    const { session, es } = await connected()
    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 6, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }, seq: 4 })
    es.emit({ event: 'pause_requested', data: { tick_id: 6 }, seq: 5 })
    await drain()
    expect(session.getState().runMode).toBe('pause_pending')
    // Intake continues during a pending pause (ADR-0004): the countdown goes on.
    expect(session.getState().intakeOpen).toBe(true)
    expect(countdownText(session.getState(), Date.now())).toMatch(/^Intake closes: /)

    es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 6 })
    es.emit({ event: 'tick_committed', data: { tick_id: 6, inter_tick_wait_ms: 0 }, seq: 7 })
    await drain()
    expect(session.getState().runMode).toBe('pause_pending')
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, run_mode: 'paused', last_event_seq: 7 }), seq: 8 })
    await drain()
    expect(session.getState().runMode).toBe('paused')
    session.stop()
  })

  it('pause_cancelled returns to running on receipt, without a snapshot', async () => {
    const { server, session, es } = await connected()
    const held = session.getState().snapshot
    const reads = snapshotReads(server)
    es.emit({ event: 'pause_requested', data: { tick_id: 6 }, seq: 4 })
    await drain()
    expect(session.getState().runMode).toBe('pause_pending')
    es.emit({ event: 'pause_cancelled', data: { tick_id: 6 }, seq: 5 })
    await drain()
    expect(session.getState().runMode).toBe('running')
    expect(session.getState().snapshot).toBe(held)
    expect(snapshotReads(server)).toBe(reads)
    expect(session.getState().logs.logs.filter((e) => e.event === 'pause_cancelled')).toHaveLength(1)
    session.stop()
  })
})

describe('criterion 5: world restart', () => {
  it('world_restarting shows restarting and a banner; world_restarted clears the banner and resets', async () => {
    const { session, es } = await connected()
    es.emit({ event: 'server_shutdown', data: { reason: 'config_reload_restart', reconnect_after_ms: 2000, will_restart: true }, seq: 4 })
    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_requested' }, seq: 5 })
    await drain()
    let st = session.getState()
    expect(st.runMode).toBe('restarting')
    expect(st.banner).not.toBeNull()
    expect(st.banner?.tone).not.toBe('alert')
    expect(st.banner?.text).toMatch(/restarting/i)
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(0)

    const fresh = makeSnapshot({ tick_id: 0, world_generation: 1, run_mode: 'paused', last_event_seq: 0 })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: fresh }, seq: 1 })
    await drain()
    st = session.getState()
    expect(st.banner).toBeNull()
    expect(st.resetCount).toBe(1)
    expect(st.runMode).toBe('paused')
    expect(st.snapshot).toEqual(fresh)
    session.stop()
  })

  it('after a reload inside the stream, a later close is not the announced shutdown any more', async () => {
    const { session, es } = await connected()
    es.emit({ event: 'server_shutdown', data: { reason: 'config_reload_restart', reconnect_after_ms: 2000, will_restart: true }, seq: 4 })
    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_requested' }, seq: 5 })
    const fresh = makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0 })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: fresh }, seq: 1 })
    await drain()
    es.fail()
    await drain()
    expect(notices(session).some((t) => /unexpected stream close/i.test(t))).toBe(true)
    expect(session.getState().banner?.tone).toBe('alert')
    // Exponential backoff, not the shutdown hint.
    expect((session.getState().reconnectAt ?? 0) - Date.now()).toBe(1000)
    session.stop()
  })

  it('world_restart_failed clears the banner, keeps the world, and the next snapshot gives the run mode', async () => {
    const { server, session, es } = await connected()
    es.emit({ event: 'server_shutdown', data: { reason: 'config_reload_restart', reconnect_after_ms: 2000, will_restart: true }, seq: 4 })
    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_requested' }, seq: 5 })
    es.emit({ event: 'world_restart_failed', data: { world_generation: 1, error_codes: ['E_WORLD_MISSING_POP'], rejection_reason: 'no pops' }, seq: 6 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 5, run_mode: 'paused', last_event_seq: 6 }), seq: 7 })
    await drain()
    const st = session.getState()
    expect(st.banner).toBeNull()
    expect(st.resetCount).toBe(0)
    expect(st.runMode).toBe('paused')
    expect(st.logs.accounts).toHaveLength(1)
    const failed = st.logs.logs.find((e) => e.event === 'world_restart_failed')
    expect(failed?.text).toMatch(/E_WORLD_MISSING_POP/)
    expect(failed?.tone).toBe('alert')

    // The failed reload announced a shutdown that did not happen: a reconnect
    // after a later transport failure is to the same world and resets nothing.
    es.fail()
    await drain()
    expect(notices(session).some((t) => /unexpected stream close/i.test(t))).toBe(true)
    // The same world, still at the last event this client applied.
    server.snapshot = makeSnapshot({ tick_id: 5, run_mode: 'paused', last_event_seq: 6 })
    session.reconnect()
    await drain()
    MockEventSource.last.open()
    await drain()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().resetCount).toBe(0)
    expect(session.getState().logs.accounts).toHaveLength(1)
    expect(server.calls.every((c) => c.method === 'GET')).toBe(true)
    session.stop()
  })

  it('a reconnect that finds the event sequence behind what was applied is another world and resets', async () => {
    // A server process replaced without a `server_shutdown`: generation 0
    // again and a tick that is not lower, so only `seq` tells the worlds apart.
    const { server, session, es } = await connected()
    es.emit({ event: 'value_transfer_event', data: { tick_id: 5, transfer_id: 'old-world', status: 'executed' }, seq: 40 })
    await drain()
    expect(session.getState().logs.accounts.some((e) => e.seq === 40)).toBe(true)
    es.fail()
    await drain()
    server.records = [rec(1, 6, 'value_transfer_event', { transfer_id: 'new-world', status: 'executed' })]
    server.snapshot = makeSnapshot({ tick_id: 6, run_mode: 'running', last_event_seq: 1 })
    session.reconnect()
    await drain()
    MockEventSource.last.open()
    await drain()
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.resetCount).toBe(1)
    expect(st.logs.accounts.map((e) => e.data?.transfer_id)).toEqual(['new-world'])
    // The new world's live events are applied from its own low `seq` on.
    MockEventSource.last.emit({ event: 'value_transfer_event', data: { tick_id: 6, transfer_id: 'new-live', status: 'executed' }, seq: 2 })
    await drain()
    expect(session.getState().logs.accounts.map((e) => e.data?.transfer_id)).toEqual(['new-world', 'new-live'])
    session.stop()
  })
})

describe('criterion 5: server_shutdown and the expected close', () => {
  it('server_shutdown shows shutting down and a notice that is not an error', async () => {
    const { session, es } = await connected()
    es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: true }, seq: 4 })
    await drain()
    const st = session.getState()
    expect(st.runMode).toBe('shutting_down')
    expect(st.banner).not.toBeNull()
    expect(st.banner?.tone).not.toBe('alert')
    expect(st.banner?.text).toMatch(/manual_shutdown/)
    const line = st.logs.logs.find((e) => e.event === 'server_shutdown')
    expect(line?.tone).not.toBe('alert')
    // The stream is still open: nothing is retried yet.
    expect(st.conn).toBe('live')
    expect(st.reconnectAt).toBeNull()
    session.stop()
  })

  it('a close after server_shutdown is not a transport error and retries after reconnect_after_ms', async () => {
    const { server, session, es } = await connected()
    es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: true }, seq: 4 })
    await drain()
    const linesBefore = clientLines(session).length
    const reads = snapshotReads(server)
    es.fail()
    await drain()

    let st = session.getState()
    expect(st.conn).toBe('waiting')
    expect(es.closed).toBe(true)
    expect(st.banner?.tone).toBe('warning')
    expect(st.banner?.text).not.toMatch(/unavailable|error|failed/i)
    const written = clientLines(session).slice(linesBefore)
    expect(written.some((e) => /unexpected|error|failed/i.test(e.text))).toBe(false)
    expect(written.every((e) => e.tone !== 'alert')).toBe(true)
    expect((st.reconnectAt ?? 0) - Date.now()).toBe(3000)
    expect(countdownText(st, Date.now())).toMatch(/^Reconnect in: /)
    expect(canReconnect(st.conn)).toBe(true)

    // Not before the hint.
    await advance(2999)
    expect(snapshotReads(server)).toBe(reads)
    expect(openStreams()).toHaveLength(0)
    await advance(1)
    expect(snapshotReads(server)).toBe(reads + 1)
    expect(openStreams()).toHaveLength(1)
    MockEventSource.last.open()
    await drain()
    st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.banner).toBeNull()
    expect(st.reconnectAt).toBeNull()
    session.stop()
  })

  it('while the server is coming back, failed attempts are the expected wait, not errors', async () => {
    const { server, session, es } = await connected()
    es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: true }, seq: 4 })
    es.fail()
    await drain()
    server.down = new TypeError('connection refused')
    const linesBefore = clientLines(session).length
    // will_restart = true: the client keeps trying at the hinted pace.
    for (let i = 1; i <= 8; i++) {
      const reads = snapshotReads(server)
      await advance(3000)
      expect(snapshotReads(server)).toBe(reads + 1)
      expect(session.getState().conn).toBe('waiting')
      expect((session.getState().reconnectAt ?? 0) - Date.now()).toBe(3000)
    }
    const written = clientLines(session).slice(linesBefore)
    expect(written.every((e) => e.tone !== 'alert')).toBe(true)
    expect(session.getState().banner?.tone).toBe('warning')
    // What was shown stays until the server is back.
    expect(session.getState().logs.accounts).toHaveLength(1)
    expect(session.getState().snapshot?.tick_id).toBe(5)

    server.down = null
    await advance(3000)
    MockEventSource.last.open()
    await drain()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().resetCount).toBe(1)
    session.stop()
  })

  it('with will_restart=false the session goes offline after the bounded attempts, with Reconnect available', async () => {
    const { server, session, es } = await connected({ maxAttemptsNoRestart: 2 })
    es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: false }, seq: 4 })
    es.fail()
    await drain()
    server.down = new TypeError('connection refused')
    const reads = snapshotReads(server)
    expect(session.getState().conn).toBe('waiting')

    await advance(3000)
    expect(snapshotReads(server)).toBe(reads + 1)
    expect(session.getState().conn).toBe('waiting')
    await advance(3000)
    expect(snapshotReads(server)).toBe(reads + 2)

    const st = session.getState()
    expect(st.conn).toBe('offline')
    expect(st.runMode).toBe('offline')
    expect(st.reconnectAt).toBeNull()
    expect(st.banner?.text).toMatch(/offline/i)
    expect(canReconnect(st.conn)).toBe(true)
    expect(countdownText(st, Date.now())).toBe('')
    expect(notices(session).some((t) => /reconnect halted/i.test(t))).toBe(true)

    // Halted: no retry loop is left running.
    await advance(120_000)
    expect(snapshotReads(server)).toBe(reads + 2)
    expect(MockEventSource.instances).toHaveLength(1)
    // The state shown before the shutdown is still there.
    expect(st.snapshot?.tick_id).toBe(5)
    expect(st.logs.accounts).toHaveLength(1)
    session.stop()
  })

  it('the bound on attempts is five when none is given', async () => {
    const { server, session, es } = await connected()
    es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: false }, seq: 4 })
    es.fail()
    await drain()
    server.down = new TypeError('connection refused')
    const reads = snapshotReads(server)
    for (let attempt = 1; attempt <= 5; attempt++) {
      expect(session.getState().conn).toBe('waiting')
      await advance(3000)
      expect(snapshotReads(server)).toBe(reads + attempt)
    }
    expect(session.getState().conn).toBe('offline')
    await advance(120_000)
    expect(snapshotReads(server)).toBe(reads + 5)
    session.stop()
  })

  it('once reconnected after a shutdown, a later close with no notice is unexpected again', async () => {
    const { session, es } = await connected()
    es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: true }, seq: 4 })
    es.fail()
    await drain()
    await advance(3000)
    MockEventSource.last.open()
    await drain()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().resetCount).toBe(1)

    // The announced shutdown is over. This close was announced by nothing.
    const linesBefore = clientLines(session).length
    MockEventSource.last.fail()
    await drain()
    const st = session.getState()
    expect(st.conn).toBe('waiting')
    expect(st.banner?.tone).toBe('alert')
    const written = clientLines(session).slice(linesBefore)
    expect(written.some((e) => /unexpected stream close/i.test(e.text) && e.tone === 'alert')).toBe(true)
    // Exponential backoff from its first delay, not the hint of the old notice.
    expect((st.reconnectAt ?? 0) - Date.now()).toBe(1000)
    // The next connect is to the same session of the server: nothing resets.
    await advance(1000)
    MockEventSource.last.open()
    await drain()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().resetCount).toBe(1)
    session.stop()
  })

  it('offline is not terminal: Reconnect tries at once with a fresh budget and can return to offline', async () => {
    const { server, session, es } = await connected({ maxAttemptsNoRestart: 2 })
    es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: false }, seq: 4 })
    es.fail()
    await drain()
    server.down = new TypeError('connection refused')
    await advance(3000)
    await advance(3000)
    expect(session.getState().conn).toBe('offline')
    const reads = snapshotReads(server)

    session.reconnect()
    await drain()
    expect(snapshotReads(server)).toBe(reads + 1)
    expect(notices(session).some((t) => /manual reconnect requested/.test(t))).toBe(true)
    expect(notices(session).some((t) => /reconnect failed/.test(t) && /connection refused/.test(t))).toBe(true)
    // The automatic policy resumes with the fresh budget.
    expect(session.getState().conn).toBe('waiting')
    await advance(3000)
    expect(session.getState().conn).toBe('waiting')
    await advance(3000)
    expect(session.getState().conn).toBe('offline')
    expect(snapshotReads(server)).toBe(reads + 3)

    // The server is started again: Reconnect leaves offline and rebuilds.
    server.down = null
    server.snapshot = makeSnapshot({ tick_id: 0, run_mode: 'paused', last_event_seq: 0 })
    server.records = []
    session.reconnect()
    await drain()
    MockEventSource.last.open()
    await drain()
    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.banner).toBeNull()
    expect(st.runMode).toBe('paused')
    expect(st.tickId).toBe(0)
    expect(st.resetCount).toBe(1)
    expect(st.logs.accounts).toEqual([])
    expect(notices(session).some((t) => /connected after manual reconnect/.test(t))).toBe(true)
    expect(server.calls.every((c) => c.method === 'GET')).toBe(true)
    session.stop()
  })
})

describe('criterion 5: an unexpected close', () => {
  it('is logged as unexpected and retried with exponential backoff capped at 30 s', async () => {
    const { server, session, es } = await connected()
    server.down = new TypeError('connection refused')
    es.fail()
    await drain()

    let st = session.getState()
    expect(st.conn).toBe('waiting')
    expect(es.closed).toBe(true)
    const unexpected = clientLines(session).find((e) => /unexpected stream close/i.test(e.text))
    expect(unexpected?.tone).toBe('alert')
    expect(st.banner?.tone).toBe('alert')
    // Run mode is not turned into a shutdown the server never announced.
    expect(st.runMode).toBe('running')

    const delays: number[] = []
    for (let i = 0; i < 8; i++) {
      st = session.getState()
      expect(st.conn).toBe('waiting')
      const delay = (st.reconnectAt ?? 0) - Date.now()
      delays.push(delay)
      const reads = snapshotReads(server)
      await advance(delay - 1)
      expect(snapshotReads(server)).toBe(reads)
      await advance(1)
      expect(snapshotReads(server)).toBe(reads + 1)
    }
    expect(delays).toEqual([1000, 2000, 4000, 8000, 16_000, 30_000, 30_000, 30_000])
    // Never offline without a server_shutdown, and each failure is logged.
    expect(session.getState().conn).toBe('waiting')
    expect(notices(session).filter((t) => /connection failed/.test(t) && /connection refused/.test(t)).length).toBe(8)
    expect(MockEventSource.instances).toHaveLength(1)
    session.stop()
  })

  it('a successful connect resets the backoff', async () => {
    const { server, session, es } = await connected()
    server.down = new TypeError('connection refused')
    es.fail()
    await drain()
    await advance(1000)
    await advance(2000)
    expect((session.getState().reconnectAt ?? 0) - Date.now()).toBe(4000)
    server.down = null
    await advance(4000)
    MockEventSource.last.open()
    await drain()
    expect(session.getState().conn).toBe('live')
    // Same world: nothing is reset and nothing is duplicated.
    expect(session.getState().resetCount).toBe(0)
    expect(session.getState().logs.accounts).toHaveLength(1)

    MockEventSource.last.fail()
    await drain()
    expect((session.getState().reconnectAt ?? 0) - Date.now()).toBe(1000)
    session.stop()
  })

  it('a stream that cannot be opened is a failed attempt, and the browser is not left to retry on its own', async () => {
    const server = createServer()
    const session = newSession(server)
    session.start()
    await drain()
    const es = MockEventSource.last
    es.fail()
    await drain()
    expect(es.closed).toBe(true)
    expect(session.getState().conn).toBe('waiting')
    expect(notices(session).some((t) => /connection failed/.test(t) && /could not be opened/.test(t))).toBe(true)
    // A late open of the closed stream changes nothing.
    es.open()
    await drain()
    expect(session.getState().conn).toBe('waiting')
    session.stop()
  })

  it('a browser with no EventSource is a failed attempt with its reason, not an attempt that never ends', async () => {
    vi.stubGlobal('EventSource', undefined)
    const server = createServer()
    const session = new Session({ fetch: server.fetch, notifyDelayMs: 0 })
    session.start()
    await drain()
    expect(session.getState().conn).toBe('waiting')
    expect(canReconnect(session.getState().conn)).toBe(true)
    expect(notices(session).some((t) => /connection failed/.test(t) && /no EventSource/.test(t))).toBe(true)
    session.stop()
  })

  it('a stream that never opens fails within the 10 second connect timeout', async () => {
    const server = createServer()
    const session = newSession(server)
    session.start()
    await drain()
    expect(MockEventSource.instances).toHaveLength(1)
    await advance(9_999)
    expect(session.getState().conn).toBe('connecting')
    await advance(1)
    expect(session.getState().conn).toBe('waiting')
    expect(MockEventSource.instances[0].closed).toBe(true)
    expect(notices(session).some((t) => /did not open in time/.test(t))).toBe(true)
    session.stop()
  })

  it('a snapshot read that never answers fails within the connect timeout', async () => {
    const server = createServer()
    const hanging = ((_input: RequestInfo | URL, init?: RequestInit) =>
      new Promise<Response>((_, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
      })) as typeof fetch
    const session = newSession(server, { fetch: hanging })
    session.start()
    await advance(9_999)
    expect(session.getState().conn).toBe('connecting')
    await advance(1)
    expect(session.getState().conn).toBe('waiting')
    expect(notices(session).some((t) => /snapshot read failed: timed out/.test(t))).toBe(true)
    expect(MockEventSource.instances).toHaveLength(0)
    session.stop()
  })

  it('stop() cancels a pending retry', async () => {
    const { server, session, es } = await connected()
    es.fail()
    await drain()
    const reads = snapshotReads(server)
    expect(session.getState().banner).not.toBeNull()
    session.stop()
    await advance(60_000)
    expect(snapshotReads(server)).toBe(reads)
    expect(openStreams()).toHaveLength(0)
    expect(session.getState().conn).toBe('idle')
    // Not started: no retry is announced and no countdown runs.
    expect(session.getState().banner).toBeNull()
    expect(session.getState().reconnectAt).toBeNull()
  })
})

describe('criterion 5: manual Reconnect', () => {
  it('is a no-op while the stream is live', async () => {
    const { server, session } = await connected()
    const calls = server.calls.length
    const lines = session.getState().logs.logs.length
    session.reconnect()
    session.reconnect()
    await drain()
    expect(server.calls).toHaveLength(calls)
    expect(MockEventSource.instances).toHaveLength(1)
    expect(MockEventSource.last.closed).toBe(false)
    expect(session.getState().conn).toBe('live')
    expect(session.getState().logs.logs).toHaveLength(lines)
    session.stop()
  })

  it('is a no-op while an attempt is in progress, in each phase of it', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 3 }), records: baseRecords() })
    let release!: () => void
    const gate = new Promise<void>((r) => {
      release = r
    })
    server.handlers['GET /snapshot'] = async () => {
      await gate
      return { body: server.snapshot }
    }
    const session = newSession(server)
    session.start()
    await drain()
    // Phase 1: the snapshot read is in flight.
    expect(session.getState().conn).toBe('connecting')
    expect(canReconnect(session.getState().conn)).toBe(false)
    session.reconnect()
    await drain()
    expect(snapshotReads(server)).toBe(1)

    release()
    await drain()
    // Phase 2: the stream is created but not open yet.
    expect(MockEventSource.instances).toHaveLength(1)
    session.reconnect()
    await drain()
    expect(MockEventSource.instances).toHaveLength(1)
    expect(snapshotReads(server)).toBe(1)

    // Phase 3: the stream is open and the join is in flight.
    let releaseJoin!: () => void
    const joinGate = new Promise<void>((r) => {
      releaseJoin = r
    })
    server.handlers['GET /history/events'] = async () => {
      await joinGate
      return { body: { world_generation: 0, retained_from_tick: null, retained_to_tick: null, events: [], next_after_seq: null } }
    }
    MockEventSource.last.open()
    await drain()
    expect(session.getState().conn).toBe('connecting')
    session.reconnect()
    await drain()
    expect(MockEventSource.instances).toHaveLength(1)
    releaseJoin()
    await drain()
    expect(session.getState().conn).toBe('live')
    expect(MockEventSource.instances).toHaveLength(1)
    expect(notices(session).some((t) => /manual reconnect requested/.test(t))).toBe(false)
    session.stop()
  })

  it('while waiting it skips the wait, holds one stream, sends no POST and rebuilds from a new snapshot', async () => {
    const { server, session, es } = await connected()
    es.fail()
    await drain()
    // Push the automatic retry far out so only the manual request can connect.
    expect(session.getState().conn).toBe('waiting')
    server.snapshot = makeSnapshot({ tick_id: 6, simulation_date: '2030-03-07', run_mode: 'paused', last_event_seq: 5 })
    server.records.push(rec(4, 6, 'value_transfer_event', { transfer_id: 't2', status: 'executed' }))
    server.records.push(rec(5, 6, 'tick_committed', {}))
    const reads = snapshotReads(server)

    session.reconnect()
    expect(session.getState().conn).toBe('connecting')
    expect(session.getState().reconnectAt).toBeNull()
    await drain()
    // No clock time has passed: the wait was skipped.
    expect(snapshotReads(server)).toBe(reads + 1)
    expect(openStreams()).toHaveLength(1)
    MockEventSource.last.open()
    await drain()

    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.banner).toBeNull()
    expect(st.tickId).toBe(6)
    expect(st.runMode).toBe('paused')
    expect(st.simulationDate).toBe('2030-03-07')
    expect(st.snapshot).toEqual(server.snapshot)
    expect(st.logs.accounts.map((e) => e.seq)).toEqual([1, 4])
    expect(notices(session).some((t) => /manual reconnect requested/.test(t))).toBe(true)
    expect(notices(session).some((t) => /connected after manual reconnect/.test(t))).toBe(true)
    expect(server.calls.every((c) => c.method === 'GET')).toBe(true)
    expect(server.calls.every((c) => c.path === '/snapshot' || c.path === '/history/events')).toBe(true)

    // The retry that was scheduled before the request never fires.
    const streams = MockEventSource.instances.length
    const readsAfter = snapshotReads(server)
    await advance(120_000)
    expect(MockEventSource.instances).toHaveLength(streams)
    expect(snapshotReads(server)).toBe(readsAfter)
    expect(openStreams()).toHaveLength(1)
    session.stop()
  })

  it('resets the backoff: a failed manual attempt is followed by the first delay again', async () => {
    const { server, session, es } = await connected()
    server.down = new TypeError('connection refused')
    es.fail()
    await drain()
    await advance(1000)
    await advance(2000)
    await advance(4000)
    expect((session.getState().reconnectAt ?? 0) - Date.now()).toBe(8000)

    session.reconnect()
    await drain()
    expect(session.getState().conn).toBe('waiting')
    expect((session.getState().reconnectAt ?? 0) - Date.now()).toBe(1000)
    session.stop()
  })

  it('a failed reconnect is logged with its reason and keeps the displayed state and lists', async () => {
    const { server, session, es } = await connected()
    es.emit({ event: 'operator_message_event', data: { tick_id: 5, message_id: 'm1', severity: 'warning', message_type: 'insufficient_funds', agent_id: 'v_issuer' }, seq: 4 })
    await drain()
    es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: true }, seq: 5 })
    es.fail()
    await drain()
    const before = session.getState()
    server.down = new TypeError('connection refused')

    session.reconnect()
    await drain()
    const st = session.getState()
    expect(st.conn).toBe('waiting')
    expect(st.snapshot).toBe(before.snapshot)
    expect(st.tickId).toBe(before.tickId)
    expect(st.resetCount).toBe(0)
    expect(st.messages).toHaveLength(1)
    expect(st.logs.accounts.map((e) => e.id)).toEqual(before.logs.accounts.map((e) => e.id))
    expect(st.logs.books.map((e) => e.id)).toEqual(before.logs.books.map((e) => e.id))
    // Logs keeps every line it had and gains the request and its outcome.
    expect(st.logs.logs.slice(0, before.logs.logs.length).map((e) => e.id)).toEqual(before.logs.logs.map((e) => e.id))
    const added = st.logs.logs.slice(before.logs.logs.length).map((e) => e.text)
    expect(added.some((t) => /manual reconnect requested/.test(t))).toBe(true)
    const failure = st.logs.logs.find((e) => /reconnect failed/.test(e.text))
    expect(failure?.text).toMatch(/connection refused/)
    expect(failure?.tone).toBe('alert')
    expect(canReconnect(st.conn)).toBe(true)
    session.stop()
  })

  it('a reconnect whose stream does not open is reported as failed', async () => {
    const { session, es } = await connected()
    es.fail()
    await drain()
    session.reconnect()
    await drain()
    MockEventSource.last.fail()
    await drain()
    expect(session.getState().conn).toBe('waiting')
    expect(notices(session).some((t) => /reconnect failed: event stream could not be opened/.test(t))).toBe(true)
    expect(openStreams()).toHaveLength(0)
    session.stop()
  })
})

describe('criterion 6: Exit', () => {
  it('closes the stream, makes no request, and leaves Reconnect available', async () => {
    const { server, session, es } = await connected()
    const calls = server.calls.length
    const before = session.getState()
    session.exit()
    await drain()
    const st = session.getState()
    expect(es.closed).toBe(true)
    expect(server.calls).toHaveLength(calls)
    expect(st.conn).toBe('exited')
    expect(canReconnect(st.conn)).toBe(true)
    expect(st.reconnectAt).toBeNull()
    expect(st.banner).not.toBeNull()
    expect(st.banner?.tone).not.toBe('alert')
    expect(countdownText(st, Date.now())).toBe('')
    expect(notices(session).some((t) => /exit/i.test(t))).toBe(true)
    // Nothing shown is cleared by leaving.
    expect(st.snapshot).toBe(before.snapshot)
    expect(st.logs.accounts).toHaveLength(1)
    expect(st.resetCount).toBe(0)

    // No retry loop follows an Exit, and the closed stream is deaf.
    es.emit({ event: 'posting_entry_event', data: { tick_id: 6, posting_id: 'late' }, seq: 4 })
    es.fail()
    await advance(120_000)
    expect(server.calls).toHaveLength(calls)
    expect(MockEventSource.instances).toHaveLength(1)
    expect(session.getState().conn).toBe('exited')
    expect(session.getState().logs.books.map((e) => e.seq)).toEqual([2])
  })

  it('sends no reload and no shutdown in any connection state', async () => {
    // Live, waiting after a shutdown notice, offline, and mid-attempt.
    const live = await connected()
    live.session.exit()
    expect(live.server.calls.every((c) => c.method === 'GET')).toBe(true)

    MockEventSource.reset()
    const waiting = await connected({ maxAttemptsNoRestart: 1 })
    waiting.es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: false }, seq: 4 })
    waiting.es.fail()
    await drain()
    waiting.server.down = new TypeError('connection refused')
    const reads = snapshotReads(waiting.server)
    waiting.session.exit()
    expect(waiting.session.getState().conn).toBe('exited')
    await advance(60_000)
    // The retry that was pending is cancelled.
    expect(snapshotReads(waiting.server)).toBe(reads)
    expect(waiting.server.calls.every((c) => c.method === 'GET')).toBe(true)

    MockEventSource.reset()
    const offline = await connected({ maxAttemptsNoRestart: 1 })
    offline.es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: false }, seq: 4 })
    offline.es.fail()
    await drain()
    offline.server.down = new TypeError('connection refused')
    await advance(3000)
    expect(offline.session.getState().conn).toBe('offline')
    const calls = offline.server.calls.length
    offline.session.exit()
    await drain()
    expect(offline.session.getState().conn).toBe('exited')
    expect(offline.server.calls).toHaveLength(calls)
    expect(canReconnect(offline.session.getState().conn)).toBe(true)
  })

  it('abandons an attempt that is in progress', async () => {
    const server = createServer()
    let release!: () => void
    const gate = new Promise<void>((r) => {
      release = r
    })
    server.handlers['GET /snapshot'] = async () => {
      await gate
      return { body: server.snapshot }
    }
    const session = newSession(server)
    session.start()
    await drain()
    session.exit()
    release()
    await drain()
    await advance(60_000)
    expect(session.getState().conn).toBe('exited')
    expect(MockEventSource.instances).toHaveLength(0)
    expect(server.callsTo('GET', '/history/events')).toHaveLength(0)
    expect(session.getState().snapshot).toBeNull()
  })

  it('Reconnect after Exit connects again and fills only what is new', async () => {
    const { server, session, es } = await connected()
    es.emit({ event: 'posting_entry_event', data: { tick_id: 6, posting_id: 'p2' }, seq: 4 })
    es.emit({ event: 'operator_message_event', data: { tick_id: 6, message_id: 'm1', severity: 'info', message_type: 'note', agent_id: 'v_issuer' }, seq: 5 })
    await drain()
    session.markRead(session.getState().messages[0].id)
    session.exit()
    await drain()

    // The server kept running while this session was away.
    server.records.push(rec(4, 6, 'posting_entry_event', { posting_id: 'p2' }))
    server.records.push(rec(5, 6, 'operator_message_event', { message_id: 'm1', severity: 'info', message_type: 'note', agent_id: 'v_issuer' }))
    server.records.push(rec(6, 6, 'value_transfer_event', { transfer_id: 't2', status: 'executed' }))
    server.records.push(rec(7, 6, 'tick_committed', {}))
    server.snapshot = makeSnapshot({ tick_id: 6, run_mode: 'running', last_event_seq: 7 })
    const calls = server.calls.length

    session.reconnect()
    await drain()
    expect(server.calls.slice(calls).map((c) => c.path)).toEqual(['/snapshot', '/history/events'])
    expect(MockEventSource.instances).toHaveLength(2)
    MockEventSource.last.open()
    await drain()

    const st = session.getState()
    expect(st.conn).toBe('live')
    expect(st.banner).toBeNull()
    expect(st.resetCount).toBe(0)
    expect(st.tickId).toBe(6)
    expect(st.logs.books.map((e) => e.seq)).toEqual([2, 4])
    expect(st.logs.accounts.map((e) => e.seq)).toEqual([1, 6])
    expect(st.logs.logs.filter((e) => e.event === 'tick_committed').map((e) => e.seq)).toEqual([3, 7])
    expect(st.logs.logs.filter((e) => e.event === 'operator_message_event')).toHaveLength(1)
    // The message is not delivered a second time, and stays read.
    expect(st.messages).toHaveLength(1)
    expect(st.messages[0].message.read).toBe(true)
    expect(server.calls.every((c) => c.method === 'GET')).toBe(true)
    session.stop()
  })
})
