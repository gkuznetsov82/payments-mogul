// Handoff 93 review follow-ups of 2026-12-28, store side.
//
// Follow-up 1 (spec 60 §Web client, Shell; spec 12 §Web client): while no
// stream is live, including after Exit, between retries and while offline,
// run-strip commands, gate commands, obligation actions and Older are
// disabled. Exit and Reconnect stay available.
//
// Follow-up 2 (spec 60 §Web client, Sections): a successful drill-through
// moves keyboard focus to the Obligations list. The store holds the one-shot
// request; the section takes it.
//
// The ids below are fixture data of an invented world.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LOG_IDS, canReconnect, commandsEnabled, countdownText, olderState } from './session'
import type { ControlAction, GateCommand, ObligationAction, Session, SessionDeps } from './session'
import { MockEventSource, createServer, makeSnapshot, newSession, rec } from '../test/harness'
import type { MockServer } from '../test/harness'
import type { ConnState, HistoryRecord, Payload } from '../types'

// Every test here runs on fake timers: retry delays are advanced, not waited.

/** Let promise chains and zero-delay timers run without moving the clock. */
async function drain(rounds = 12): Promise<void> {
  for (let i = 0; i < rounds; i++) await vi.advanceTimersByTimeAsync(0)
}

async function advance(ms: number): Promise<void> {
  await vi.advanceTimersByTimeAsync(ms)
  await drain()
}

const notices = (session: Session): string[] =>
  session
    .getState()
    .logs.logs.filter((e) => e.event === null)
    .map((e) => e.text)
const posts = (server: MockServer) => server.calls.filter((c) => c.method === 'POST')

const SHUTDOWN = { reason: 'manual_shutdown', grace_period_ms: 500, reconnect_after_ms: 3000 }

/** One line of each windowed list per tick `from..to`, and the commit. */
function history(from: number, to: number): HistoryRecord[] {
  const out: HistoryRecord[] = []
  let seq = 1
  for (let tick = from; tick <= to; tick++) {
    out.push(rec(seq++, tick, 'fee_accrual_event', { fee_id: `fee_t${tick}`, product_id: 'p_scheme' }))
    out.push(rec(seq++, tick, 'posting_entry_event', { posting_id: `post_t${tick}` }))
    out.push(rec(seq++, tick, 'value_transfer_event', { transfer_id: `xfer_t${tick}`, status: 'executed' }))
    out.push(rec(seq++, tick, 'tick_committed', {}))
  }
  return out
}

/** A running world at tick 9 with history from tick 1: a window of 3 ticks,
 *  so Older has something to fetch for every list while the stream is live. */
function deepServer(): MockServer {
  const records = history(1, 9)
  return createServer({
    snapshot: makeSnapshot({ tick_id: 9, run_mode: 'running', last_event_seq: records[records.length - 1].seq }),
    records,
  })
}

async function connected(deps: Partial<SessionDeps> = {}, server: MockServer = deepServer()) {
  const session = newSession(server, deps)
  session.start()
  await drain()
  const es = MockEventSource.last
  es.open()
  await drain()
  expect(session.getState().conn).toBe('live')
  return { server, session, es }
}

interface Scene {
  server: MockServer
  session: Session
}

/**
 * Every way a session can be without a live stream. Each leaves the server
 * reachable, so a command that was sent by mistake would be answered.
 */
const NOT_LIVE: Record<string, { conn: ConnState; hasSnapshot: boolean; reach: () => Promise<Scene> }> = {
  'before the session has started': {
    conn: 'idle',
    hasSnapshot: false,
    reach: async () => {
      const server = deepServer()
      return { server, session: newSession(server) }
    },
  },
  'during the first connect, the stream requested and not open yet': {
    conn: 'connecting',
    hasSnapshot: true,
    reach: async () => {
      const server = deepServer()
      const session = newSession(server)
      session.start()
      await drain()
      expect(MockEventSource.instances).toHaveLength(1)
      return { server, session }
    },
  },
  'while the stream is open and the join has not finished': {
    conn: 'connecting',
    hasSnapshot: true,
    reach: async () => {
      const server = deepServer()
      const session = newSession(server)
      session.start()
      await drain()
      // The read of the records between the fill and the stream never answers.
      server.handlers['GET /history/events'] = () => new Promise(() => {})
      MockEventSource.last.open()
      await drain()
      // The server is running: its events arrive and wait for the join.
      MockEventSource.last.emit({
        event: 'tick_intake_window_opened',
        data: { tick_id: 10, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 },
        seq: 37,
      })
      await drain()
      return { server, session }
    },
  },
  'between retries after an unexpected close': {
    conn: 'waiting',
    hasSnapshot: true,
    reach: async () => {
      const { server, session, es } = await connected()
      es.fail()
      await drain()
      return { server, session }
    },
  },
  'during an automatic retry': {
    conn: 'connecting',
    hasSnapshot: true,
    reach: async () => {
      const { server, session, es } = await connected()
      es.fail()
      await drain()
      await advance(1000)
      expect(MockEventSource.instances).toHaveLength(2)
      return { server, session }
    },
  },
  'between retries after server_shutdown': {
    conn: 'waiting',
    hasSnapshot: true,
    reach: async () => {
      const { server, session, es } = await connected()
      es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: true }, seq: 37 })
      es.fail()
      await drain()
      return { server, session }
    },
  },
  'while offline': {
    conn: 'offline',
    hasSnapshot: true,
    reach: async () => {
      const { server, session, es } = await connected({ maxAttemptsNoRestart: 1 })
      es.emit({ event: 'server_shutdown', data: { ...SHUTDOWN, will_restart: false }, seq: 37 })
      es.fail()
      await drain()
      server.down = new TypeError('connection refused')
      await advance(3000)
      server.down = null
      return { server, session }
    },
  },
  'after Exit': {
    conn: 'exited',
    hasSnapshot: true,
    reach: async () => {
      const { server, session } = await connected()
      session.exit()
      await drain()
      return { server, session }
    },
  },
}

const CONTROLS: ControlAction[] = ['pause', 'resume', 'next_day', 'reload_config', 'shutdown']
const GATES: GateCommand[] = ['OpenOnboarding', 'CloseOnboarding', 'OpenTransacting', 'CloseTransacting', 'DisableTx', 'EnableTx']
const ACTIONS: ObligationAction[] = ['pay_now', 'hold', 'release_hold']

beforeEach(() => {
  MockEventSource.reset()
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('review follow-up 1: commands are enabled only while the stream is live', () => {
  it('commandsEnabled is true for "live" and for no other connection state', () => {
    const all: ConnState[] = ['idle', 'connecting', 'live', 'waiting', 'offline', 'exited']
    expect(all.filter((conn) => commandsEnabled({ conn }))).toEqual(['live'])
  })

  it('is enabled once the stream is open and joined', async () => {
    const { session } = await connected()
    expect(commandsEnabled(session.getState())).toBe(true)
    session.stop()
  })

  for (const [when, scene] of Object.entries(NOT_LIVE)) {
    describe(when, () => {
      it('commands are disabled', async () => {
        const { session } = await scene.reach()
        const st = session.getState()
        expect(st.conn).toBe(scene.conn)
        expect(st.snapshot !== null).toBe(scene.hasSnapshot)
        expect(commandsEnabled(st)).toBe(false)
        // No tick countdown is shown for a stream that is not there.
        expect(countdownText(st, Date.now())).not.toMatch(/Intake closes|Processing/)
        session.stop()
      })

      it('control, speed, gate commands and obligation actions send no request and say so in Logs', async () => {
        const { server, session } = await scene.reach()
        const before = session.getState()
        const calls = server.calls.length
        const logged = notices(session).length

        for (const action of CONTROLS) await session.control(action)
        await session.setSpeed(3)
        for (const type of GATES) await session.command(type, 'v_issuer', 'p_card', 'pop_a')
        for (const action of ACTIONS) await session.obligationAction(action, 'inv_fee_1')
        await drain()

        // Nothing was sent: no POST, and no snapshot read after an action.
        expect(server.calls).toHaveLength(calls)
        expect(posts(server)).toHaveLength(0)
        expect(notices(session).slice(logged)).toEqual(
          [...CONTROLS, 'speed', ...GATES, ...ACTIONS].map((what) => `${what} not sent: no live stream. Reconnect first.`),
        )
        // And nothing is shown as if a command had been answered.
        const after = session.getState()
        expect(after.conn).toBe(scene.conn)
        expect(after.runMode).toBe(before.runMode)
        expect(after.speed).toBe(before.speed)
        expect(after.lastControl).toBe(before.lastControl)
        expect(after.lastAck).toBe(before.lastAck)
        expect(after.snapshot).toBe(before.snapshot)
        session.stop()
      })

      it('Older is disabled for every list, with the reason, and older() sends nothing', async () => {
        const { server, session } = await scene.reach()
        const st = session.getState()
        const reason = scene.hasSnapshot ? 'Older disabled: no live stream' : 'Older disabled: not connected'
        for (const log of LOG_IDS) expect(olderState(st, log), log).toEqual({ enabled: false, note: reason })

        const calls = server.calls.length
        for (const log of LOG_IDS) await session.older(log)
        await drain()
        expect(server.calls).toHaveLength(calls)
        for (const log of LOG_IDS) expect(session.getState().older[log].busy, log).toBe(false)
        expect(notices(session).filter((t) => t.includes('not available') && t.includes(reason))).toHaveLength(LOG_IDS.length)
        session.stop()
      })
    })
  }

  it.each(['between retries after an unexpected close', 'between retries after server_shutdown', 'while offline', 'after Exit'])(
    '%s Reconnect is available, and once it is live again the commands are sent',
    async (when) => {
      const { server, session } = await NOT_LIVE[when].reach()
      expect(canReconnect(session.getState().conn)).toBe(true)

      session.reconnect()
      await drain()
      // The attempt is in progress: still no stream, still no command.
      expect(session.getState().conn).toBe('connecting')
      await session.control('pause')
      expect(posts(server)).toHaveLength(0)

      MockEventSource.last.open()
      await drain()
      const st = session.getState()
      expect(st.conn).toBe('live')
      expect(commandsEnabled(st)).toBe(true)
      for (const log of LOG_IDS) expect(olderState(st, log).enabled, log).toBe(true)

      await session.control('pause')
      await session.setSpeed(2)
      await session.command('CloseTransacting', 'v_issuer', 'p_card')
      await session.obligationAction('hold', 'inv_fee_1')
      expect(posts(server).map((c) => c.path)).toEqual(['/control/pause', '/control/speed', '/command', '/actions/hold'])
      await session.older('pipeline')
      expect(session.getState().older.pipeline.fetchedLines).toBeGreaterThan(0)
      session.stop()
    },
  )

  it('keeps what Older fetched after Exit, says so beside the reason, and Live still returns to the window', async () => {
    const { server, session } = await connected()
    await session.older('pipeline')
    const held = session.getState().older.pipeline.fetchedLines
    expect(held).toBeGreaterThan(0)
    const lines = session.getState().logs.pipeline.length

    session.exit()
    await drain()
    expect(olderState(session.getState(), 'pipeline')).toEqual({
      enabled: false,
      note: `Older disabled: no live stream · holding ${held} older lines`,
    })
    expect(session.getState().logs.pipeline).toHaveLength(lines)

    // Live is client-local: it works without a stream and sends nothing.
    const calls = server.calls.length
    session.live('pipeline')
    expect(session.getState().logs.pipeline).toHaveLength(lines - held)
    expect(session.getState().older.pipeline.fetchedLines).toBe(0)
    expect(olderState(session.getState(), 'pipeline').note).toBe('Older disabled: no live stream')
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('client-local actions stay available without a stream and send nothing', async () => {
    const { server, session, es } = await connected()
    es.emit({
      event: 'operator_message_event',
      data: { tick_id: 9, message_id: 'm-1', severity: 'warning', message_type: 'insufficient_funds', invoice_id: 'inv_fee_1' },
      seq: 37,
    })
    await drain()
    session.exit()
    await drain()
    const calls = server.calls.length

    session.setSection('accounts')
    session.setSubtab('accounts', 'movements')
    session.setScope('accountsProduct', 'p_card')
    session.select('obligation', 'inv_sd_1')
    const [message] = session.getState().messages
    session.markRead(message.id)
    expect(await session.drillToObligation(message.id)).toBe(true)

    const st = session.getState()
    expect(st.ui.section).toBe('obligations')
    expect(st.ui.subtab.accounts).toBe('movements')
    expect(st.ui.scope.accountsProduct).toBe('p_card')
    expect(st.ui.selected.obligation).toBe('inv_fee_1')
    expect(st.messages[0].message.read).toBe(true)
    expect(st.conn).toBe('exited')
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })
})

describe('review follow-up 1: a command already in flight when the stream is lost', () => {
  /** A Resume whose answer is held back until `answer()` is called. */
  function heldResume(server: MockServer) {
    let answer = () => {}
    const held = new Promise<void>((resolve) => {
      answer = resolve
    })
    server.handlers['POST /control/resume'] = async () => {
      await held
      return { body: { ok: true, accepted: true, effect: 'immediate', run_mode: 'running', command_scope: 'world' } }
    }
    return () => answer()
  }

  it('its answer after an unexpected close is logged and does not make the session live', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'paused' }) })
    const { session, es } = await connected({}, server)
    const answer = heldResume(server)
    const pending = session.control('resume')
    await drain()
    expect(posts(server)).toHaveLength(1)

    es.fail()
    await drain()
    answer()
    await pending

    const st = session.getState()
    expect(st.conn).toBe('waiting')
    expect(commandsEnabled(st)).toBe(false)
    // The answer is the last thing the server said: it is recorded, and the
    // countdown still shows the connection, not a tick.
    expect(st.lastControl).toMatchObject({ action: 'resume', accepted: true })
    expect(notices(session).some((t) => t.startsWith('resume: accepted=true'))).toBe(true)
    expect(countdownText(st, Date.now())).toMatch(/^Reconnect in: /)
    // No second request follows it.
    await session.control('pause')
    expect(posts(server)).toHaveLength(1)
    session.stop()
  })

  it('its answer after Exit does not make the session live, and sends nothing more', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'paused' }) })
    const { session } = await connected({}, server)
    const answer = heldResume(server)
    const pending = session.control('resume')
    await drain()

    session.exit()
    const calls = server.calls.length
    answer()
    await pending
    await drain()

    const st = session.getState()
    expect(st.conn).toBe('exited')
    expect(commandsEnabled(st)).toBe(false)
    expect(countdownText(st, Date.now())).toBe('')
    expect(canReconnect(st.conn)).toBe(true)
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })
})

describe('review follow-up 2: the focus request of a drill-through', () => {
  const message = (id: string, extra: Payload = {}): Payload => ({
    message_id: id,
    severity: 'warning',
    message_type: 'insufficient_funds',
    agent_id: 'v_issuer',
    body: `body of ${id}`,
    ...extra,
  })

  /** Messages: [0] names an open invoice, [1] an open demand, [2] nothing,
   *  [3] an invoice that is no longer open. */
  async function withMessages() {
    const server = createServer({
      snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 5 }),
      records: [
        rec(1, 5, 'operator_message_event', message('m-invoice', { invoice_id: 'inv_fee_1' })),
        rec(2, 5, 'operator_message_event', message('m-demand', { settlement_demand_id: 'sd_clearing' })),
        rec(3, 5, 'operator_message_event', message('m-none')),
        rec(4, 5, 'operator_message_event', message('m-gone', { invoice_id: 'inv_closed' })),
        rec(5, 5, 'tick_committed', {}),
      ],
    })
    const scene = await connected({}, server)
    scene.session.setSection('messages')
    const ids = scene.session.getState().messages.map((m) => m.id)
    expect(ids).toHaveLength(4)
    return { ...scene, ids }
  }

  it('there is none before a drill-through', async () => {
    const { session } = await withMessages()
    expect(session.consumeFocus('obligations')).toBe(false)
    session.setSection('obligations')
    expect(session.consumeFocus('obligations')).toBe(false)
    session.stop()
  })

  it('a successful drill-through sets one, and it is taken exactly once', async () => {
    const { session, ids } = await withMessages()
    expect(await session.drillToObligation(ids[0])).toBe(true)
    expect(session.getState().ui.section).toBe('obligations')
    expect(session.consumeFocus('obligations')).toBe(true)
    expect(session.consumeFocus('obligations')).toBe(false)
    expect(session.consumeFocus('obligations')).toBe(false)
    session.stop()
  })

  it('each successful drill-through sets a new one, by invoice id and by demand id', async () => {
    const { session, ids } = await withMessages()
    expect(await session.drillToObligation(ids[0])).toBe(true)
    expect(session.consumeFocus('obligations')).toBe(true)

    session.setSection('messages')
    expect(await session.drillToObligation(ids[1])).toBe(true)
    expect(session.getState().ui.selected.obligation).toBe('inv_sd_1')
    expect(session.consumeFocus('obligations')).toBe(true)
    expect(session.consumeFocus('obligations')).toBe(false)
    session.stop()
  })

  it('a drill-through that misses sets none and stays in Messages', async () => {
    const { session, ids } = await withMessages()
    // No correlation id, an invoice that is neither open nor a closed
    // obligation of retained history, a message not held.
    expect(await session.drillToObligation(ids[2])).toBe(false)
    expect(await session.drillToObligation(ids[3])).toBe(false)
    expect(await session.drillToObligation(987_654)).toBe(false)
    expect(session.getState().ui.section).toBe('messages')
    expect(session.consumeFocus('obligations')).toBe(false)

    // Opening Obligations by its key afterwards takes no focus either.
    session.setSection('obligations')
    expect(session.consumeFocus('obligations')).toBe(false)
    session.stop()
  })

  it('taking it changes no state and sends nothing', async () => {
    const { server, session, ids } = await withMessages()
    await session.drillToObligation(ids[0])
    const state = session.getState()
    const calls = server.calls.length
    expect(session.consumeFocus('obligations')).toBe(true)
    expect(session.getState()).toBe(state)
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a request nobody took is spent once the operator leaves Obligations', async () => {
    // Drill-through, then away and back by the section keys: opening
    // Obligations by key 5 must not move keyboard focus.
    const { session, ids } = await withMessages()
    expect(await session.drillToObligation(ids[0])).toBe(true)
    session.setSection('world')
    session.setSection('obligations')
    expect(session.consumeFocus('obligations')).toBe(false)
    session.stop()
  })

  it('a request nobody took does not survive a world reset', async () => {
    const { session, es, ids } = await withMessages()
    expect(await session.drillToObligation(ids[0])).toBe(true)
    const resets = session.getState().resetCount

    es.emit({
      event: 'world_restarted',
      data: { world_generation: 1, snapshot: makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0 }) },
      seq: 6,
    })
    await drain()
    const st = session.getState()
    expect(st.resetCount).toBe(resets + 1)
    // The section stays, the selection the drill-through made is gone.
    expect(st.ui.section).toBe('obligations')
    expect(st.ui.selected.obligation).toBeNull()
    expect(session.consumeFocus('obligations')).toBe(false)
    session.stop()
  })
})
