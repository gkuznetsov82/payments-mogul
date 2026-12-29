// Handoff 93 criterion 4 (store side): run controls and the single-budget
// countdown (spec 12 §Simulation controls, §Tick countdown interpretation;
// spec 51 §Pause/resume semantics; spec 60 §Tick timing display contract).
// Also the store side of obligation actions and Messages (criteria 11, 12).
// The ids below are fixture data of an invented world.

import { beforeEach, describe, expect, it } from 'vitest'
import { countdownText } from './session'
import type { ControlAction, Session } from './session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, rec, settle } from '../test/harness'
import type { MockServer } from '../test/harness'
import type { Payload } from '../types'

const notices = (session: Session) =>
  session
    .getState()
    .logs.logs.filter((e) => e.event === null)
    .map((e) => e.text)

const posts = (server: MockServer) => server.calls.filter((c) => c.method === 'POST')

/** The seconds a countdown text shows, e.g. `Processing: 1.5s` -> 1.5. */
function seconds(text: string): number {
  const match = /(\d+(?:\.\d+)?)s$/.exec(text)
  if (!match) throw new Error(`no seconds in "${text}"`)
  return Number(match[1])
}

describe('criterion 4: run controls call the existing endpoints', () => {
  beforeEach(() => MockEventSource.reset())

  const cases: [ControlAction, string, string, string][] = [
    ['pause', '/control/pause', 'paused', 'pause_immediate'],
    ['resume', '/control/resume', 'running', 'immediate'],
    ['next_day', '/control/next_day', 'paused', 'advance_one_tick'],
    ['reload_config', '/control/reload_config', 'paused', ''],
    ['shutdown', '/control/shutdown', 'shutting_down', ''],
  ]

  for (const [action, path, runMode, effect] of cases) {
    it(`${action} posts to ${path} and reflects the returned run_mode and effect`, async () => {
      const server = createServer({ snapshot: makeSnapshot({ run_mode: 'idle' }) })
      const { session } = await connect(server)
      const before = server.calls.length
      await session.control(action)
      const made = server.calls.slice(before)
      expect(made.map((c) => `${c.method} ${c.path}`)).toEqual([`POST ${path}`])
      expect(made[0].body).toBeNull()
      const st = session.getState()
      expect(st.runMode).toBe(runMode)
      expect(st.lastControl).toEqual({ action, accepted: true, effect, runMode, reason: '' })
      expect(notices(session).some((t) => t.startsWith(`${action}: accepted=true`))).toBe(true)
      session.stop()
    })
  }

  it('reflects a pending pause and its cancellation by Resume', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running' }) })
    const { session } = await connect(server)
    server.handlers['POST /control/pause'] = () => ({
      body: { ok: true, accepted: true, effect: 'pause_after_tick_commit', run_mode: 'pause_pending', command_scope: 'world' },
    })
    server.handlers['POST /control/resume'] = () => ({
      body: { ok: true, accepted: true, effect: 'cancelled_pause_pending', run_mode: 'running', command_scope: 'world' },
    })
    await session.control('pause')
    expect(session.getState().runMode).toBe('pause_pending')
    expect(session.getState().lastControl?.effect).toBe('pause_after_tick_commit')
    await session.control('resume')
    expect(session.getState().runMode).toBe('running')
    expect(session.getState().lastControl?.effect).toBe('cancelled_pause_pending')
    session.stop()
  })

  it('a noop keeps the run mode the server reports', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'paused' }) })
    const { session } = await connect(server)
    server.handlers['POST /control/pause'] = () => ({
      body: { ok: true, accepted: true, effect: 'noop', run_mode: 'paused', command_scope: 'world' },
    })
    await session.control('pause')
    expect(session.getState().runMode).toBe('paused')
    expect(session.getState().lastControl).toMatchObject({ accepted: true, effect: 'noop', runMode: 'paused' })
    session.stop()
  })

  it('reflects a rejected response: Next Day while running', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running' }) })
    const { session } = await connect(server)
    server.handlers['POST /control/next_day'] = () => ({
      body: {
        ok: false,
        accepted: false,
        effect: 'rejected',
        run_mode: 'running',
        rejection_reason: 'next_day_requires_paused_state',
        command_scope: 'world',
      },
    })
    await session.control('next_day')
    const st = session.getState()
    expect(st.runMode).toBe('running')
    expect(st.lastControl).toEqual({
      action: 'next_day',
      accepted: false,
      effect: 'rejected',
      runMode: 'running',
      reason: 'next_day_requires_paused_state',
    })
    const line = st.logs.logs.find((e) => e.event === null && e.text.startsWith('next_day:'))
    expect(line?.tone).toBe('alert')
    expect(line?.text).toMatch(/next_day_requires_paused_state/)
    session.stop()
  })

  it('reflects a rejected reload with its validation codes', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'paused' }) })
    const { session } = await connect(server)
    server.handlers['POST /control/reload_config'] = () => ({
      body: {
        ok: false,
        accepted: false,
        reloaded: false,
        error_codes: ['E_WORLD_MISSING_POP'],
        rejection_reason: 'no pops',
        run_mode: 'paused',
        command_scope: 'world',
      },
    })
    await session.control('reload_config')
    const control = session.getState().lastControl
    expect(control?.accepted).toBe(false)
    expect(control?.reason).toMatch(/no pops/)
    expect(control?.reason).toMatch(/E_WORLD_MISSING_POP/)
    expect(session.getState().runMode).toBe('paused')
    session.stop()
  })

  it('an HTTP error without a body is a rejection and leaves the run mode alone', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running' }) })
    const { session } = await connect(server)
    server.handlers['POST /control/pause'] = () => ({ status: 500, body: 'Internal Server Error' })
    await session.control('pause')
    const st = session.getState()
    expect(st.lastControl).toMatchObject({ action: 'pause', accepted: false, runMode: '' })
    expect(st.lastControl?.reason).toMatch(/500/)
    expect(st.runMode).toBe('running')
    session.stop()
  })

  it('a network failure is reported and leaves run mode, snapshot and stream alone', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running' }) })
    const { session, es } = await connect(server)
    const held = session.getState().snapshot
    server.down = new TypeError('connection refused')
    await session.control('pause')
    const st = session.getState()
    expect(st.lastControl).toEqual({ action: 'pause', accepted: false, effect: '', runMode: '', reason: 'connection refused' })
    expect(st.runMode).toBe('running')
    expect(st.snapshot).toBe(held)
    expect(st.conn).toBe('live')
    expect(es.closed).toBe(false)
    const line = st.logs.logs.find((e) => e.event === null && /pause failed/.test(e.text))
    expect(line?.tone).toBe('alert')
    session.stop()
  })

  it('speed posts the multiplier and reflects the returned speed', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running', speed_multiplier: 1 }) })
    const { session } = await connect(server)
    for (const multiplier of [2, 3, 1]) {
      const before = server.calls.length
      await session.setSpeed(multiplier)
      const made = server.calls.slice(before)
      expect(made.map((c) => `${c.method} ${c.path}`)).toEqual(['POST /control/speed'])
      expect(made[0].body).toEqual({ multiplier })
      expect(session.getState().speed).toBe(multiplier)
      expect(session.getState().lastControl).toMatchObject({ action: 'speed', accepted: true, effect: 'speed_changed', runMode: 'running' })
    }
    expect(session.getState().runMode).toBe('running')
    session.stop()
  })

  it('a rejected or failed speed change leaves the speed as it was', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running', speed_multiplier: 2 }) })
    const { session } = await connect(server)
    server.handlers['POST /control/speed'] = () => ({
      body: { ok: false, accepted: false, effect: 'rejected', run_mode: 'running', rejection_reason: 'invalid_multiplier' },
    })
    await session.setSpeed(-1)
    expect(session.getState().speed).toBe(2)
    expect(session.getState().lastControl).toMatchObject({ action: 'speed', accepted: false, reason: 'invalid_multiplier' })
    delete server.handlers['POST /control/speed']
    server.down = new TypeError('connection refused')
    await session.setSpeed(3)
    expect(session.getState().speed).toBe(2)
    expect(session.getState().lastControl).toMatchObject({ action: 'speed', accepted: false, reason: 'connection refused' })
    session.stop()
  })

  it('takes the speed from speed_changed and from the snapshot', async () => {
    const server = createServer({ snapshot: makeSnapshot({ speed_multiplier: 2 }) })
    const { session, es } = await connect(server)
    expect(session.getState().speed).toBe(2)
    es.emit({ event: 'speed_changed', data: { previous_multiplier: 2, speed_multiplier: 3 }, seq: 1 })
    await settle()
    expect(session.getState().speed).toBe(3)
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ speed_multiplier: 1, last_event_seq: 1 }), seq: 2 })
    await settle()
    expect(session.getState().speed).toBe(1)
    session.stop()
  })

  it('a control sends exactly one request and never touches the stream', async () => {
    const server = createServer()
    const { session, es } = await connect(server)
    const before = server.calls.length
    await session.control('pause')
    await session.control('resume')
    await session.setSpeed(2)
    await settle()
    expect(server.calls.slice(before).map((c) => c.path)).toEqual(['/control/pause', '/control/resume', '/control/speed'])
    expect(MockEventSource.instances).toHaveLength(1)
    expect(es.closed).toBe(false)
    session.stop()
  })
})

// Audit "next-day-drops-keyboard-focus". Spec 12 §Simulation controls: Next Day
// "while paused, advances exactly one tick, then returns to paused. Does not
// start continuous play". The run mode shown must not leave "paused" for the
// length of that tick; spec 60 enables Next Day only while paused.
describe('criterion 4: a Next Day of this client stays paused', () => {
  beforeEach(() => MockEventSource.reset())

  async function paused() {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, run_mode: 'paused', last_event_seq: 0 }) })
    const { session, es } = await connect(server)
    let seq = 0
    const on = (stream: MockEventSource) => ({
      opened: (tick: number) =>
        stream.emit({ event: 'tick_intake_window_opened', data: { tick_id: tick, intake_window_ms: 0, tick_wall_clock_base_ms: 1000 }, seq: ++seq }),
      closed: (tick: number) => stream.emit({ event: 'tick_intake_window_closed', data: { tick_id: tick }, seq: ++seq }),
      committed: (tick: number) =>
        stream.emit({ event: 'tick_committed', data: { tick_id: tick, inter_tick_wait_ms: 0 }, seq: ++seq }),
    })
    return { server, session, es, on, ...on(es), nextSeq: () => ++seq }
  }

  it('stays "paused" through the intake open, the intake close and the commit of its tick', async () => {
    const { session, es, opened, closed, committed, nextSeq } = await paused()
    await session.control('next_day')
    expect(session.getState().lastControl).toMatchObject({ action: 'next_day', accepted: true })
    expect(session.getState().runMode).toBe('paused')

    opened(6)
    await settle()
    expect(session.getState().runMode).toBe('paused')
    // The tick is still followed: only the run mode is held.
    expect(session.getState().intakeOpen).toBe(true)
    closed(6)
    await settle()
    expect(session.getState().runMode).toBe('paused')
    committed(6)
    await settle()
    expect(session.getState().runMode).toBe('paused')
    expect(session.getState().lastCommittedTick).toBe(6)
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, run_mode: 'paused', last_event_seq: 3 }), seq: nextSeq() })
    await settle()
    expect(session.getState().runMode).toBe('paused')
    expect(session.getState().tickId).toBe(6)
    session.stop()
  })

  it('stays "paused" when the events of the tick arrive before the answer to the request', async () => {
    const { server, session, opened, closed, committed } = await paused()
    let answer!: (value: { body: unknown }) => void
    server.handlers['POST /control/next_day'] = () =>
      new Promise<{ body: unknown }>((resolve) => {
        answer = resolve
      })
    const asking = session.control('next_day')
    await settle()
    expect(server.callsTo('POST', '/control/next_day')).toHaveLength(1)
    opened(6)
    await settle()
    expect(session.getState().runMode).toBe('paused')
    closed(6)
    committed(6)
    await settle()
    expect(session.getState().runMode).toBe('paused')
    answer({ body: { ok: true, accepted: true, effect: 'advance_one_tick', run_mode: 'paused', command_scope: 'world' } })
    await asking
    expect(session.getState().runMode).toBe('paused')
    expect(session.getState().lastControl).toMatchObject({ action: 'next_day', accepted: true })
    session.stop()
  })

  it('an intake window that opens while paused with no Next Day pending shows "running"', async () => {
    // A Resume from another client: this one sent nothing.
    const { server, session, opened } = await paused()
    opened(6)
    await settle()
    expect(session.getState().runMode).toBe('running')
    expect(server.calls.every((c) => c.method === 'GET')).toBe(true)
    session.stop()
  })

  it('a second Next Day asked for while the first tick runs: the tick after it stays "paused" too', async () => {
    // The server accepts a Next Day during a single step (it is paused) and
    // runs one more tick after the current one.
    const { session, opened, closed, committed } = await paused()
    await session.control('next_day')
    opened(6)
    await settle()
    await session.control('next_day')
    expect(session.getState().lastControl).toMatchObject({ action: 'next_day', accepted: true })
    closed(6)
    committed(6)
    await settle()
    expect(session.getState().runMode).toBe('paused')
    opened(7)
    await settle()
    expect(session.getState().runMode).toBe('paused')
    closed(7)
    committed(7)
    await settle()
    expect(session.getState().runMode).toBe('paused')
    expect(session.getState().lastCommittedTick).toBe(7)
    // Two requests, two ticks: nothing is left pending for a third.
    opened(8)
    await settle()
    expect(session.getState().runMode).toBe('running')
    session.stop()
  })

  it('the tick that opens takes the request: a later intake window shows "running"', async () => {
    const { session, opened, closed, committed } = await paused()
    await session.control('next_day')
    opened(6)
    closed(6)
    committed(6)
    await settle()
    expect(session.getState().runMode).toBe('paused')
    // No Next Day was asked for tick 7: another client resumed.
    opened(7)
    await settle()
    expect(session.getState().runMode).toBe('running')
    session.stop()
  })

  it('a Next Day the server did not accept leaves nothing pending', async () => {
    // The server was resumed by another client: it refuses the single step.
    const { server, session, es, opened, nextSeq } = await paused()
    server.handlers['POST /control/next_day'] = () => ({
      body: {
        ok: false,
        accepted: false,
        effect: 'rejected',
        run_mode: 'running',
        rejection_reason: 'next_day_requires_paused_state',
        command_scope: 'world',
      },
    })
    await session.control('next_day')
    expect(session.getState().lastControl).toMatchObject({ action: 'next_day', accepted: false })
    expect(session.getState().runMode).toBe('running')
    // Paused between two ticks, then resumed, both by the other client.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 5, run_mode: 'paused', last_event_seq: 0 }), seq: nextSeq() })
    await settle()
    expect(session.getState().runMode).toBe('paused')
    opened(6)
    await settle()
    expect(session.getState().runMode).toBe('running')
    session.stop()
  })

  it('an HTTP error without a body and a failed request leave nothing pending', async () => {
    const first = await paused()
    first.server.handlers['POST /control/next_day'] = () => ({ status: 500, body: 'Internal Server Error' })
    await first.session.control('next_day')
    expect(first.session.getState().lastControl).toMatchObject({ action: 'next_day', accepted: false })
    expect(first.session.getState().runMode).toBe('paused')
    first.opened(6)
    await settle()
    expect(first.session.getState().runMode).toBe('running')
    first.session.stop()

    MockEventSource.reset()
    const second = await paused()
    second.server.down = new TypeError('connection refused')
    await second.session.control('next_day')
    expect(second.session.getState().lastControl).toMatchObject({ action: 'next_day', accepted: false, reason: 'connection refused' })
    expect(second.session.getState().runMode).toBe('paused')
    second.opened(6)
    await settle()
    expect(second.session.getState().runMode).toBe('running')
    second.session.stop()
  })

  it('Next Day then Resume before the commit: the next intake window shows "running"', async () => {
    const { session, es, opened, nextSeq } = await paused()
    await session.control('next_day')
    await session.control('resume')
    expect(session.getState().runMode).toBe('running')
    // A snapshot emitted before the Resume reached the server still says
    // paused. The Resume ended the single step, so the window that opens
    // next is continuous play.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 5, run_mode: 'paused', last_event_seq: 0 }), seq: nextSeq() })
    await settle()
    expect(session.getState().runMode).toBe('paused')
    opened(6)
    await settle()
    expect(session.getState().runMode).toBe('running')
    session.stop()
  })

  it('a lost stream ends the pending Next Day', async () => {
    const { session, es, on } = await paused()
    await session.control('next_day')
    es.fail()
    await settle()
    session.reconnect()
    await settle()
    const next = MockEventSource.last
    next.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(session.getState().runMode).toBe('paused')
    on(next).opened(6)
    await settle()
    expect(session.getState().runMode).toBe('running')
    session.stop()
  })

  it('a world reset ends the pending Next Day', async () => {
    const { session, es } = await paused()
    await session.control('next_day')
    const fresh = makeSnapshot({ tick_id: 0, world_generation: 1, run_mode: 'paused', last_event_seq: 0 })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: fresh }, seq: 1 })
    await settle()
    expect(session.getState().resetCount).toBe(1)
    expect(session.getState().runMode).toBe('paused')
    es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 1, intake_window_ms: 0, tick_wall_clock_base_ms: 1000 }, seq: 2 })
    await settle()
    expect(session.getState().runMode).toBe('running')
    session.stop()
  })
})

describe('criterion 4: the single-budget countdown', () => {
  beforeEach(() => MockEventSource.reset())

  async function running(snapshot: Payload = {}) {
    let now = 1_000_000
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running', last_event_seq: 0, ...snapshot }) })
    const { session, es } = await connect(server, { now: () => now })
    return {
      server,
      session,
      es,
      at: (ms: number) => {
        now = 1_000_000 + ms
      },
      text: () => countdownText(session.getState(), now),
    }
  }

  const OPENED = { tick_id: 6, intake_window_ms: 1000, tick_wall_clock_base_ms: 3000, speed_multiplier: 1 }

  it('during intake counts down the intake slice from tick_intake_window_opened', async () => {
    const c = await running()
    c.es.emit({ event: 'tick_intake_window_opened', data: OPENED, seq: 1 })
    await settle()
    expect(c.session.getState().intakeOpen).toBe(true)
    expect(c.text()).toBe('Intake closes: 1.0s')
    c.at(400)
    expect(c.text()).toBe('Intake closes: 0.6s')
    // The intake countdown is the intake slice, never the whole tick.
    expect(seconds(c.text())).toBeLessThanOrEqual(1)
    c.at(5000)
    expect(c.text()).toBe('Intake closes: 0s')
    c.session.stop()
  })

  it('after intake close counts the processing slice of the same tick, not a second full tick', async () => {
    const c = await running()
    c.es.emit({ event: 'tick_intake_window_opened', data: OPENED, seq: 1 })
    await settle()
    c.at(1000)
    c.es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 2 })
    await settle()
    expect(c.session.getState().intakeOpen).toBe(false)
    // tick total 3000 minus intake 1000.
    expect(c.text()).toBe('Processing: 2.0s')
    expect(seconds(c.text())).toBeLessThan(3)
    c.at(1500)
    expect(c.text()).toBe('Processing: 1.5s')
    c.at(2900)
    expect(c.text()).toBe('Processing: 0.1s')
    c.session.stop()
  })

  it('reports an overrun when the slice is spent before the commit', async () => {
    const c = await running()
    c.es.emit({ event: 'tick_intake_window_opened', data: OPENED, seq: 1 })
    await settle()
    c.at(1000)
    c.es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 2 })
    c.es.emit({ event: 'tick_user_inputs_processed', data: { tick_id: 6, command_count: 0 }, seq: 3 })
    await settle()
    c.at(3000)
    expect(c.text()).toBe('Processing: overrun')
    c.at(9000)
    expect(c.text()).toBe('Processing: overrun')
    // The commit ends the overrun.
    c.es.emit({ event: 'tick_committed', data: { tick_id: 6, inter_tick_wait_ms: 0 }, seq: 4 })
    await settle()
    expect(c.text()).toBe('')
    c.session.stop()
  })

  it('after the commit counts inter_tick_wait_ms and then shows nothing', async () => {
    const c = await running()
    c.es.emit({ event: 'tick_intake_window_opened', data: OPENED, seq: 1 })
    await settle()
    c.at(1000)
    c.es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 2 })
    await settle()
    c.at(1200)
    c.es.emit({ event: 'tick_committed', data: { tick_id: 6, inter_tick_wait_ms: 1800, simulation_date: '2030-03-07' }, seq: 3 })
    await settle()
    expect(seconds(c.text())).toBe(1.8)
    c.at(2000)
    expect(seconds(c.text())).toBe(1)
    // The remainder of this tick, not a new 3000 ms.
    expect(seconds(c.text())).toBeLessThan(3)
    c.at(3000)
    expect(c.text()).toBe('')
    c.at(60_000)
    expect(c.text()).toBe('')
    // The date rolls forward with the commit, before the snapshot.
    expect(c.session.getState().simulationDate).toBe('2030-03-07')
    c.session.stop()
  })

  it('uses the speed-adjusted values the event carries', async () => {
    const c = await running({ speed_multiplier: 2 })
    c.es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 6, intake_window_ms: 450, tick_wall_clock_base_ms: 500, speed_multiplier: 2 }, seq: 1 })
    await settle()
    expect(seconds(c.text())).toBe(0.5)
    c.at(450)
    c.es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 2 })
    await settle()
    // 500 - 450 = 50 ms of processing budget.
    expect(c.text()).toMatch(/^Processing: /)
    expect(seconds(c.text())).toBeLessThanOrEqual(0.1)
    c.at(501)
    expect(c.text()).toBe('Processing: overrun')
    c.session.stop()
  })

  it('shows no countdown for a tick with no pacing', async () => {
    const c = await running()
    c.es.emit({ event: 'tick_intake_window_opened', data: { tick_id: 6, intake_window_ms: 0, tick_wall_clock_base_ms: 0 }, seq: 1 })
    await settle()
    expect(c.text()).toBe('')
    c.es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 2 })
    await settle()
    expect(c.text()).toBe('')
    c.es.emit({ event: 'tick_committed', data: { tick_id: 6, inter_tick_wait_ms: 0 }, seq: 3 })
    await settle()
    expect(c.text()).toBe('')
    c.session.stop()
  })

  it('is empty while paused, and starts again with the next intake window', async () => {
    const c = await running()
    c.es.emit({ event: 'tick_intake_window_opened', data: OPENED, seq: 1 })
    c.es.emit({ event: 'pause_requested', data: { tick_id: 6 }, seq: 2 })
    await settle()
    // Pause pending: the tick, and its countdown, go on.
    expect(c.text()).toBe('Intake closes: 1.0s')
    c.at(1000)
    c.es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 3 })
    c.es.emit({ event: 'tick_committed', data: { tick_id: 6, inter_tick_wait_ms: 1500 }, seq: 4 })
    c.es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, run_mode: 'paused', last_event_seq: 4 }), seq: 5 })
    await settle()
    expect(c.session.getState().runMode).toBe('paused')
    expect(c.text()).toBe('')
    c.at(1200)
    expect(c.text()).toBe('')

    // Next Day or Resume: the server opens the next window.
    c.at(10_000)
    c.es.emit({ event: 'tick_intake_window_opened', data: { ...OPENED, tick_id: 7 }, seq: 6 })
    await settle()
    expect(c.session.getState().runMode).toBe('running')
    expect(c.text()).toBe('Intake closes: 1.0s')
    c.session.stop()
  })

  it('a control answer of paused empties it at once', async () => {
    const c = await running()
    c.es.emit({ event: 'tick_committed', data: { tick_id: 6, inter_tick_wait_ms: 2000 }, seq: 1 })
    await settle()
    expect(c.text()).toMatch(/2\.0s$/)
    await c.session.control('pause')
    expect(c.session.getState().runMode).toBe('paused')
    expect(c.text()).toBe('')
    c.session.stop()
  })

  it('does not carry the phase of a tick across a lost stream', async () => {
    const c = await running()
    c.es.emit({ event: 'tick_intake_window_opened', data: OPENED, seq: 1 })
    await settle()
    c.at(1000)
    c.es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 2 })
    await settle()
    expect(c.text()).toBe('Processing: 2.0s')
    // The stream is lost before the commit and comes back ticks later, while
    // the server is in the intake window of another tick.
    c.at(1200)
    c.es.fail()
    await settle()
    c.at(25_000)
    c.server.snapshot = makeSnapshot({ tick_id: 8, run_mode: 'running', intake_open: true, last_event_seq: 9 })
    c.session.reconnect()
    await settle()
    const es = MockEventSource.last
    es.open()
    await settle()
    expect(c.session.getState().conn).toBe('live')
    expect(c.session.getState().intakeOpen).toBe(true)
    // What the old tick was doing says nothing about this one: no overrun, no
    // countdown, until the stream reports a phase.
    expect(c.text()).toBe('')
    c.at(26_000)
    es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 9 }, seq: 10 })
    await settle()
    // The budget of this tick was never seen: nothing to count, no overrun.
    expect(c.text()).toBe('')
    es.emit({ event: 'tick_committed', data: { tick_id: 9, inter_tick_wait_ms: 500 }, seq: 11 })
    await settle()
    expect(c.text()).toBe('Processing: 0.5s')
    c.at(27_000)
    es.emit({ event: 'tick_intake_window_opened', data: { ...OPENED, tick_id: 10 }, seq: 12 })
    await settle()
    expect(c.text()).toBe('Intake closes: 1.0s')
    c.session.stop()
  })

  it('a world restart in the middle of a tick leaves no overrun behind', async () => {
    const c = await running()
    c.es.emit({ event: 'tick_intake_window_opened', data: OPENED, seq: 1 })
    await settle()
    c.at(1000)
    c.es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 2 })
    // The reload cancels the tick: it never commits.
    c.es.emit({ event: 'server_shutdown', data: { reason: 'config_reload_restart', reconnect_after_ms: 2000, will_restart: true }, seq: 3 })
    c.es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_requested' }, seq: 4 })
    const fresh = makeSnapshot({ tick_id: 0, world_generation: 1, run_mode: 'paused', last_event_seq: 0 })
    c.es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: fresh }, seq: 1 })
    await settle()
    c.at(20_000)
    expect(c.text()).toBe('')
    // Resume answers before the first event of the new world's first tick.
    await c.session.control('resume')
    expect(c.session.getState().runMode).toBe('running')
    expect(c.text()).toBe('')
    c.session.stop()
  })

  it('shows the connection, not a tick countdown, while no stream is live', async () => {
    let now = 0
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running' }) })
    const session = newSession(server, { now: () => now })
    expect(countdownText(session.getState(), now)).toBe('')
    session.start()
    expect(countdownText(session.getState(), now)).toBe('Connecting…')
    await settle()
    const es = MockEventSource.last
    es.open()
    await settle()
    es.emit({ event: 'tick_intake_window_opened', data: OPENED, seq: 1 })
    await settle()
    expect(countdownText(session.getState(), now)).toBe('Intake closes: 1.0s')

    es.fail()
    await settle()
    expect(countdownText(session.getState(), now)).toBe('Reconnect in: 1.0s')
    now = 600
    expect(countdownText(session.getState(), now)).toBe('Reconnect in: 0.4s')
    now = 5000
    expect(countdownText(session.getState(), now)).toBe('Reconnect in: 0s')
    session.exit()
    expect(countdownText(session.getState(), now)).toBe('')
    session.stop()
  })
})

describe('gate commands (store side of criterion 7)', () => {
  beforeEach(() => MockEventSource.reset())

  it('posts the command with the target it was given and a fresh command id', async () => {
    const server = createServer()
    const { session } = await connect(server)
    await session.command('CloseOnboarding', 'v_issuer', 'p_card')
    await session.command('DisableTx', 'v_scheme', 'p_scheme', 'pop_a')
    const made = server.callsTo('POST', '/command')
    expect(made).toHaveLength(2)
    expect(made[0].body).toMatchObject({ command_type: 'CloseOnboarding', vendor_id: 'v_issuer', product_id: 'p_card' })
    expect('counterparty_id' in (made[0].body ?? {})).toBe(false)
    expect(made[1].body).toMatchObject({
      command_type: 'DisableTx',
      vendor_id: 'v_scheme',
      product_id: 'p_scheme',
      counterparty_id: 'pop_a',
    })
    const ids = made.map((c) => c.body?.command_id)
    expect(ids.every((id) => typeof id === 'string' && id.length > 0)).toBe(true)
    expect(new Set(ids).size).toBe(2)
    expect(session.getState().lastAck).toMatch(/DisableTx: OK/)
    session.stop()
  })

  it('shows a refused command and a failed request', async () => {
    const server = createServer()
    const { session } = await connect(server)
    server.handlers['POST /command'] = (call) => ({
      body: { command_id: call.body?.command_id, accepted: false, target_tick: null, rejection_reason: 'unknown_counterparty' },
    })
    await session.command('EnableTx', 'v_scheme', 'p_scheme', 'nobody')
    expect(session.getState().lastAck).toMatch(/REJECTED/)
    expect(session.getState().lastAck).toMatch(/unknown_counterparty/)
    server.down = new TypeError('connection refused')
    await session.command('OpenTransacting', 'v_issuer', 'p_card')
    expect(session.getState().lastAck).toMatch(/failed/)
    expect(notices(session).some((t) => /OpenTransacting failed/.test(t))).toBe(true)
    session.stop()
  })

  it('shows an HTTP error answer to a command as a rejection', async () => {
    const server = createServer()
    const { session } = await connect(server)
    server.handlers['POST /command'] = () => ({ status: 422, body: { detail: 'unprocessable' } })
    await session.command('DisableTx', 'v_scheme', 'p_scheme', 'pop_a')
    expect(session.getState().lastAck).toBe('DisableTx: REJECTED (HTTP 422)')
    const line = session.getState().logs.logs.find((e) => e.event === null && /DisableTx rejected/.test(e.text))
    expect(line?.text).toMatch(/HTTP 422/)
    expect(line?.tone).toBe('alert')
    session.stop()
  })

  it('shows the command_ack the stream delivers', async () => {
    const server = createServer()
    const { session, es } = await connect(server)
    es.emit({ event: 'command_ack', data: { command_id: 'abcdefgh-1', accepted: false, target_tick: 6, rejection_reason: 'unknown_product' }, seq: 1 })
    await settle()
    expect(session.getState().lastAck).toMatch(/REJECTED/)
    expect(session.getState().lastAck).toMatch(/unknown_product/)
    session.stop()
  })
})

describe('obligation actions (store side of criterion 11)', () => {
  beforeEach(() => MockEventSource.reset())

  for (const action of ['pay_now', 'hold', 'release_hold'] as const) {
    it(`${action} posts entity_type "invoice" and the invoice id, then reads the snapshot again`, async () => {
      const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 0 }) })
      const { session } = await connect(server)
      const after = makeSnapshot({ last_event_seq: 1 })
      after.obligations = (after.obligations ?? []).map((o) => ({ ...o, on_hold: action === 'hold' }))
      server.handlers[`POST /actions/${action}`] = (call) => {
        // The action lands before the read: the read must come after the POST.
        server.snapshot = after
        return { body: { ok: true, accepted: true, action, entity_type: call.body?.entity_type, entity_id: call.body?.entity_id } }
      }
      const before = server.calls.length
      await session.obligationAction(action, 'inv_fee_1')
      const made = server.calls.slice(before)
      expect(made.map((c) => `${c.method} ${c.path}`)).toEqual([`POST /actions/${action}`, 'GET /snapshot'])
      expect(made[0].body).toEqual({ entity_type: 'invoice', entity_id: 'inv_fee_1' })
      expect(session.getState().snapshot).toEqual(after)
      expect(session.getState().snapshot?.obligations?.every((o) => o.on_hold === (action === 'hold'))).toBe(true)
      session.stop()
    })
  }

  it('a rejected action is logged with its reason and the snapshot is still read', async () => {
    const server = createServer()
    const { session } = await connect(server)
    server.handlers['POST /actions/pay_now'] = () => ({
      body: { ok: false, accepted: false, action: 'pay_now', rejection_reason: 'entity_not_payable' },
    })
    const reads = server.callsTo('GET', '/snapshot').length
    await session.obligationAction('pay_now', 'inv_sd_1')
    const line = session.getState().logs.logs.find((e) => e.event === null && /pay_now rejected/.test(e.text))
    expect(line?.text).toMatch(/inv_sd_1/)
    expect(line?.text).toMatch(/entity_not_payable/)
    expect(line?.tone).toBe('alert')
    expect(server.callsTo('GET', '/snapshot')).toHaveLength(reads + 1)
    session.stop()
  })

  it('a failed action request is logged', async () => {
    const server = createServer()
    const { session } = await connect(server)
    server.handlers['POST /actions/hold'] = () => {
      throw new TypeError('connection refused')
    }
    await session.obligationAction('hold', 'inv_fee_1')
    expect(notices(session).some((t) => /hold failed/.test(t) && /connection refused/.test(t))).toBe(true)
    expect(session.getState().conn).toBe('live')
    session.stop()
  })

  it('an accepted operator_action_ack_event on the stream triggers a snapshot read; a rejected one does not', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 0 }) })
    const { session, es } = await connect(server)
    const reads = server.callsTo('GET', '/snapshot').length
    es.emit({ event: 'operator_action_ack_event', data: { tick_id: 5, action: 'hold', entity_type: 'invoice', entity_id: 'nope', accepted: false, rejection_reason: 'unknown_entity' }, seq: 1 })
    await settle()
    expect(server.callsTo('GET', '/snapshot')).toHaveLength(reads)

    const after = makeSnapshot({ last_event_seq: 2 })
    after.obligations = (after.obligations ?? []).map((o) => ({ ...o, on_hold: true }))
    server.snapshot = after
    es.emit({ event: 'operator_action_ack_event', data: { tick_id: 5, action: 'hold', entity_type: 'invoice', entity_id: 'inv_fee_1', accepted: true }, seq: 2 })
    await settle()
    expect(server.callsTo('GET', '/snapshot')).toHaveLength(reads + 1)
    expect(session.getState().snapshot?.obligations?.find((o) => o.invoice_id === 'inv_fee_1')?.on_hold).toBe(true)
    expect(session.getState().logs.logs.filter((e) => e.event === 'operator_action_ack_event')).toHaveLength(2)
    expect(posts(server)).toEqual([])
    session.stop()
  })
})

describe('messages (store side of criterion 12)', () => {
  beforeEach(() => MockEventSource.reset())

  const message = (id: string, extra: Payload = {}): Payload => ({
    message_id: id,
    severity: 'warning',
    message_type: 'insufficient_funds',
    agent_id: 'v_issuer',
    body: `body of ${id}`,
    ...extra,
  })

  async function withMessages() {
    const server = createServer({
      snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 4 }),
      records: [
        rec(1, 3, 'operator_message_event', message('m-fill-3', { invoice_id: 'inv_fee_1' })),
        rec(2, 4, 'operator_message_event', message('m-fill-4', { settlement_demand_id: 'sd_clearing' })),
        rec(3, 5, 'operator_message_event', message('m-fill-5')),
        rec(4, 5, 'tick_committed', {}),
      ],
    })
    const connected = await connect(server)
    return { server, ...connected }
  }

  const ids = (session: Session) => session.getState().messages.map((m) => m.message.message_id)
  const commit = (es: MockEventSource, tick: number, seq: number) =>
    es.emit({ event: 'tick_committed', data: { tick_id: tick, inter_tick_wait_ms: 0 }, seq })

  it('messages from the fill and from the stream both arrive unread, each once, with their fields', async () => {
    const { session, es } = await withMessages()
    es.emit({ event: 'operator_message_event', data: { tick_id: 5, ...message('m-fill-5') }, seq: 3 })
    es.emit({ event: 'operator_message_event', data: { tick_id: 6, ...message('m-live-6', { severity: 'critical' }) }, seq: 5 })
    await settle()
    const st = session.getState()
    expect(ids(session)).toEqual(['m-fill-3', 'm-fill-4', 'm-fill-5', 'm-live-6'])
    expect(st.messages.every((m) => m.message.read === false)).toBe(true)
    expect(st.messages.map((m) => m.tick)).toEqual([3, 4, 5, 6])
    expect(st.messages[0].message).toMatchObject({ invoice_id: 'inv_fee_1', body: 'body of m-fill-3', severity: 'warning' })
    expect(new Set(st.messages.map((m) => m.id)).size).toBe(4)
    // Each message is also one Logs line.
    expect(st.logs.logs.filter((e) => e.event === 'operator_message_event')).toHaveLength(4)
    session.stop()
  })

  it('mark read is client-local and changes one message', async () => {
    const { server, session } = await withMessages()
    const calls = server.calls.length
    const target = session.getState().messages[1]
    session.markRead(target.id)
    session.markRead(target.id)
    session.markRead(987_654)
    await settle()
    expect(session.getState().messages.map((m) => m.message.read)).toEqual([false, true, false])
    expect(server.calls).toHaveLength(calls)
    // The entry is replaced, not changed in place: earlier views stay true.
    expect(target.message.read).toBe(false)
    session.stop()
  })

  it('read messages leave with the window; unread ones stay', async () => {
    const { session, es } = await withMessages()
    const [m3, m4, m5] = session.getState().messages
    session.markRead(m3.id)
    session.markRead(m5.id)
    session.select('message', m3.id)

    // N = 3. Tick 6 commits: entries of ticks <= 3 leave.
    commit(es, 6, 5)
    await settle()
    expect(ids(session)).toEqual(['m-fill-4', 'm-fill-5'])
    // The selected message left: its selection clears.
    expect(session.getState().ui.selected.message).toBeNull()

    // Tick 7: tick 4 leaves the window, but its message is unread.
    session.select('message', m4.id)
    commit(es, 7, 6)
    await settle()
    expect(ids(session)).toEqual(['m-fill-4', 'm-fill-5'])
    commit(es, 8, 7)
    await settle()
    // Tick 5's message was read: it left. The unread one of tick 4 is still there.
    expect(ids(session)).toEqual(['m-fill-4'])
    expect(session.getState().ui.selected.message).toBe(m4.id)
    for (let tick = 9; tick <= 20; tick++) commit(es, tick, tick - 1)
    await settle()
    expect(ids(session)).toEqual(['m-fill-4'])
    // Once read, it leaves with the next commit.
    session.markRead(m4.id)
    commit(es, 21, 20)
    await settle()
    expect(ids(session)).toEqual([])
    expect(session.getState().ui.selected.message).toBeNull()
    session.stop()
  })

  it('unread messages are bounded by the line cap, oldest first', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 0 }) })
    const { session, es } = await connect(server)
    const cap = session.getState().lineCap
    for (let i = 1; i <= cap + 3; i++) {
      es.emit({ event: 'operator_message_event', data: { tick_id: 5, ...message(`m${i}`) }, seq: i })
    }
    await settle()
    const st = session.getState()
    expect(st.messages).toHaveLength(cap)
    expect(st.messages[0].message.message_id).toBe('m4')
    expect(st.messages[cap - 1].message.message_id).toBe(`m${cap + 3}`)
    session.stop()
  })

  it('drill-through selects the obligation of the invoice_id and opens Obligations', async () => {
    const { server, session } = await withMessages()
    session.setSection('messages')
    // Obligations was left on filters that would hide the row.
    session.setScope('obligationsAgent', 'v_issuer')
    session.setScope('obligationsRole', 'debtor')
    session.setScope('obligationsQueue', 'received')
    session.setScope('booksProduct', 'p_card')
    const entry = session.getState().messages[0]
    const calls = server.calls.length
    const going = session.drillToObligation(entry.id)
    // An open obligation is in the snapshot: the page moves at once, before
    // the promise settles, and nothing is requested.
    const st = session.getState()
    expect(st.ui.section).toBe('obligations')
    expect(st.ui.selected.obligation).toBe('inv_fee_1')
    expect(await going).toBe(true)
    expect(server.calls).toHaveLength(calls)
    expect(session.getState()).toBe(st)
    // The Obligations filters move to the creditor the snapshot gives for
    // that obligation, so the selected row is in the list. Other scopes stay.
    const creditor = st.snapshot?.obligations?.find((o) => o.invoice_id === 'inv_fee_1')?.creditor_agent_id
    expect(creditor).toBe('v_scheme')
    expect(st.ui.scope).toEqual({
      obligationsAgent: creditor,
      obligationsRole: 'creditor',
      obligationsQueue: 'issued',
      booksProduct: 'p_card',
    })
    session.stop()
  })

  it('drill-through by settlement_demand_id selects the invoice of that demand', async () => {
    const { session } = await withMessages()
    session.setSection('messages')
    const entry = session.getState().messages[1]
    expect(entry.message.invoice_id).toBeUndefined()
    expect(await session.drillToObligation(entry.id)).toBe(true)
    expect(session.getState().ui.section).toBe('obligations')
    expect(session.getState().ui.selected.obligation).toBe('inv_sd_1')
    session.stop()
  })

  it('an invoice_id is the only key of a message that carries one: its settlement_demand_id is no fallback', async () => {
    const { server, session, es } = await withMessages()
    es.emit({ event: 'operator_message_event', data: { tick_id: 5, ...message('both', { invoice_id: 'inv_fee_1', settlement_demand_id: 'sd_clearing' }) }, seq: 5 })
    es.emit({ event: 'operator_message_event', data: { tick_id: 5, ...message('closed-invoice', { invoice_id: 'inv_closed', settlement_demand_id: 'sd_clearing' }) }, seq: 6 })
    await settle()
    const [, demandOnly, , both, closed] = session.getState().messages
    // The invoice the message names is selected, not the invoice of its demand.
    expect(await session.drillToObligation(both.id)).toBe(true)
    expect(session.getState().ui.selected.obligation).toBe('inv_fee_1')

    // `inv_closed` is not an open obligation, and retained history does not
    // hold it. `inv_sd_1` is open and shares the demand id, but it is another
    // invoice: nothing is selected.
    session.setSection('messages')
    session.select('obligation', null)
    const calls = server.calls.length
    expect(session.getState().snapshot?.obligations?.some((o) => o.settlement_demand_id === 'sd_clearing')).toBe(true)
    expect(await session.drillToObligation(closed.id)).toBe(false)
    const st = session.getState()
    expect(st.ui.section).toBe('messages')
    expect(st.ui.selected.obligation).toBeNull()
    const notice = st.logs.logs.find((e) => e.event === null && /no obligation matches/.test(e.text))
    expect(notice?.text).toMatch(/closed-invoice/)
    expect(notice?.text).toMatch(/inv_closed/)
    expect(notice?.text).not.toMatch(/sd_clearing/)
    // Handoff 94: the invoice was not among the rows held, so the closed
    // obligations were read once from history before the answer. Nothing else
    // was sent.
    expect(server.calls.slice(calls).map((c) => `${c.method} ${c.path}`)).toEqual(['GET /history/events'])
    expect(server.calls[calls].query.getAll('event')).toEqual(['invoice_transaction_event', 'settlement_resolution_event'])

    // A message that names only the demand still selects its open invoice.
    expect(demandOnly.message.invoice_id).toBeUndefined()
    expect(await session.drillToObligation(demandOnly.id)).toBe(true)
    expect(session.getState().ui.selected.obligation).toBe('inv_sd_1')
    session.stop()
  })

  it('a settlement_demand_id that names an invoice selects that invoice', async () => {
    const { session, es } = await withMessages()
    es.emit({ event: 'operator_message_event', data: { tick_id: 5, ...message('by-invoice', { settlement_demand_id: 'inv_fee_1' }) }, seq: 5 })
    await settle()
    const entry = session.getState().messages[3]
    expect(entry.message.invoice_id).toBeUndefined()
    expect(await session.drillToObligation(entry.id)).toBe(true)
    expect(session.getState().ui.selected.obligation).toBe('inv_fee_1')
    session.stop()
  })

  it('returns false and stays in Messages when nothing matches', async () => {
    const { server, session, es } = await withMessages()
    es.emit({ event: 'operator_message_event', data: { tick_id: 5, ...message('gone', { invoice_id: 'inv_closed' }) }, seq: 5 })
    await settle()
    session.setSection('messages')
    session.select('obligation', 'inv_sd_1')
    const calls = server.calls.length
    const [, , none, gone] = session.getState().messages

    // No correlation id at all: there is nothing to look for, nothing is read.
    expect(await session.drillToObligation(none.id)).toBe(false)
    expect(server.calls).toHaveLength(calls)
    expect(notices(session).some((t) => /^message m-fill-5: no obligation matches \(no correlation id\)/.test(t))).toBe(true)
    // A correlation id that is neither an open obligation nor a closed one
    // of retained history.
    expect(await session.drillToObligation(gone.id)).toBe(false)
    // A message the client does not hold.
    expect(await session.drillToObligation(123_456)).toBe(false)

    const st = session.getState()
    expect(st.ui.section).toBe('messages')
    expect(st.ui.selected.obligation).toBe('inv_sd_1')
    expect(notices(session).some((t) => /^message gone: no obligation matches inv_closed: /.test(t))).toBe(true)
    // Drill-through is navigation. Handoff 94 adds one read: the closed
    // obligations, when the invoice is not among the rows held. No command.
    expect(server.calls.slice(calls).map((c) => `${c.method} ${c.path}`)).toEqual(['GET /history/events'])
    expect(posts(server)).toHaveLength(0)
    session.stop()
  })
})
