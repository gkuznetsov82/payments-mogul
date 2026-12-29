// Handoff 93 criterion 4: the run strip (spec 60 §Web client, Shell; spec 12
// §Simulation controls, §Tick countdown interpretation). The ids of the
// harness world are fixture data.

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { SessionContext } from '../session/context'
import type { Session, SessionDeps } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, settle } from '../test/harness'
import type { MockServer } from '../test/harness'
import { RunStrip } from './RunStrip'

function renderStrip(session: Session) {
  return render(
    <SessionContext.Provider value={session}>
      <RunStrip />
    </SessionContext.Provider>,
  )
}

/** The countdown repaints on a 250 ms interval of real time: polls that wait
 *  for it get room for a loaded machine. */
const REPAINT = { timeout: 5000 }

const button = (name: string | RegExp) => screen.getByRole('button', { name })
const posts = (server: ReturnType<typeof createServer>) => server.calls.filter((c) => c.method === 'POST')

describe('RunStrip (criterion 4)', () => {
  beforeEach(() => MockEventSource.reset())

  it('shows tick, date, currency, run mode, speed and the countdown element', async () => {
    const server = createServer({
      snapshot: makeSnapshot({ tick_id: 41, simulation_date: '2030-04-11', default_currency: 'EUR', speed_multiplier: 2 }),
    })
    const { session } = await connect(server)
    renderStrip(session)

    const strip = screen.getByRole('banner', { name: 'Run strip' })
    expect(within(strip).getByTestId('run-tick')).toHaveTextContent(/^41$/)
    expect(within(strip).getByTestId('run-date')).toHaveTextContent('2030-04-11')
    expect(within(strip).getByTestId('run-currency')).toHaveTextContent('EUR')
    expect(within(strip).getByTestId('run-mode')).toHaveTextContent('PAUSED')
    expect(within(strip).getByTestId('run-speed')).toHaveTextContent('2×')
    expect(within(strip).getByTestId('run-countdown')).toBeInTheDocument()
    session.stop()
  })

  it('follows the stream: a committed tick moves the tick id and the date', async () => {
    const server = createServer()
    const { session, es } = await connect(server)
    renderStrip(session)

    es.emit({ event: 'tick_committed', data: { tick_id: 6, simulation_date: '2030-03-07' }, seq: 1 })
    es.emit({
      event: 'state_snapshot',
      data: makeSnapshot({ tick_id: 6, simulation_date: '2030-03-07', run_mode: 'running', last_event_seq: 1 }),
      seq: 2,
    })
    await settle()
    expect(await screen.findByTestId('run-tick')).toHaveTextContent(/^6$/)
    expect(screen.getByTestId('run-date')).toHaveTextContent('2030-03-07')
    expect(screen.getByTestId('run-mode')).toHaveTextContent('RUNNING')
    session.stop()
  })

  it('counts down one tick budget: intake first, then the processing slice, then overrun', async () => {
    // Spec 12 §Tick countdown interpretation: `tick_wall_clock_base_ms` is the
    // whole tick, `intake_window_ms` the slice inside it. Never two full waits.
    let clockMs = 1_000_000
    vi.spyOn(Date, 'now').mockImplementation(() => clockMs)
    const server = createServer()
    const { session, es } = await connect(server)
    renderStrip(session)
    const countdown = screen.getByTestId('run-countdown')
    // Paused: no tick is in progress, nothing to count.
    expect(countdown).toHaveTextContent(/^$/)

    es.emit({
      event: 'tick_intake_window_opened',
      data: { tick_id: 6, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 },
      seq: 1,
    })
    await settle()
    expect(countdown).toHaveTextContent('Intake closes: 0.9s')

    clockMs += 400
    await vi.waitFor(() => expect(countdown).toHaveTextContent('Intake closes: 0.5s'), REPAINT)

    clockMs += 500
    es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 2 })
    await settle()
    // The processing slice is total minus intake (100 ms), not a second tick.
    expect(countdown).toHaveTextContent('Processing: 0.1s')

    clockMs += 300
    await vi.waitFor(() => expect(countdown).toHaveTextContent('Processing: overrun'), REPAINT)

    es.emit({ event: 'tick_committed', data: { tick_id: 6, inter_tick_wait_ms: 0 }, seq: 3 })
    await settle()
    expect(countdown).toHaveTextContent(/^$/)
    session.stop()
  })

  it('never shows more than the phase budget right after a phase change', async () => {
    // The countdown must be computed from the clock at render time. A reading
    // older than the phase start would show more time than the phase has.
    let clockMs = 5_000_000
    vi.spyOn(Date, 'now').mockImplementation(() => clockMs)
    const server = createServer()
    const { session, es } = await connect(server)
    renderStrip(session)
    const countdown = screen.getByTestId('run-countdown')

    clockMs += 200 // less than one refresh interval of the strip
    es.emit({
      event: 'tick_intake_window_opened',
      data: { tick_id: 6, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 },
      seq: 1,
    })
    await settle(2)
    expect(countdown).toHaveTextContent('Intake closes: 0.9s')
    session.stop()
  })

  it.each([
    ['Pause', '/control/pause'],
    ['Resume', '/control/resume'],
    ['Next Day', '/control/next_day'],
    ['Reload', '/control/reload_config'],
    ['Shutdown', '/control/shutdown'],
  ])('%s posts to %s and nothing else', async (name, path) => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connect(server)
    renderStrip(session)

    await user.click(button(name))
    await settle()
    expect(posts(server).map((c) => c.path)).toEqual([path])
    // The control endpoints take no body (spec 51).
    expect(posts(server)[0].body).toBeNull()
    session.stop()
  })

  it.each([1, 2, 3])('speed %i× posts {multiplier} to /control/speed', async (multiplier) => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connect(server)
    renderStrip(session)

    await user.click(button(`Speed ${multiplier}×`))
    await settle()
    expect(posts(server).map((c) => c.path)).toEqual(['/control/speed'])
    expect(posts(server)[0].body).toEqual({ multiplier })
    session.stop()
  })

  it('reflects the returned run_mode and effect', async () => {
    const user = userEvent.setup()
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running', engine_state: 'running' }) })
    server.handlers['POST /control/pause'] = () => ({
      body: { ok: true, accepted: true, effect: 'pause_after_tick_commit', run_mode: 'pause_pending', command_scope: 'world' },
    })
    const { session } = await connect(server)
    renderStrip(session)
    expect(screen.getByTestId('run-mode')).toHaveTextContent('RUNNING')

    await user.click(button('Pause'))
    expect(await screen.findByTestId('run-last-control')).toHaveTextContent('pause_after_tick_commit')
    expect(screen.getByTestId('run-last-control')).toHaveTextContent('pause_pending')
    expect(screen.getByTestId('run-mode')).toHaveTextContent('PAUSE PENDING')
    expect(screen.getByTestId('run-last-control')).not.toHaveClass('tone-alert')

    // Resume during pause pending cancels it (spec 12 §Simulation controls).
    server.handlers['POST /control/resume'] = () => ({
      body: { ok: true, accepted: true, effect: 'cancelled_pause_pending', run_mode: 'running', command_scope: 'world' },
    })
    await user.click(button('Resume'))
    await vi.waitFor(() => expect(screen.getByTestId('run-last-control')).toHaveTextContent('cancelled_pause_pending'))
    expect(screen.getByTestId('run-mode')).toHaveTextContent('RUNNING')

    await user.click(button('Shutdown'))
    await vi.waitFor(() => expect(screen.getByTestId('run-mode')).toHaveTextContent('SHUTTING DOWN'))
    session.stop()
  })

  it('enables Next Day only while the run mode is paused', async () => {
    const user = userEvent.setup()
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running', engine_state: 'running' }) })
    const { session, es } = await connect(server)
    renderStrip(session)
    expect(button('Next Day')).toBeDisabled()

    // A click on the disabled button sends nothing.
    await user.click(button('Next Day'))
    await settle()
    expect(posts(server)).toHaveLength(0)

    es.emit({ event: 'pause_requested', data: { tick_id: 5 }, seq: 1 })
    await vi.waitFor(() => expect(screen.getByTestId('run-mode')).toHaveTextContent('PAUSE PENDING'))
    expect(button('Next Day')).toBeDisabled()

    es.emit({ event: 'state_snapshot', data: makeSnapshot({ run_mode: 'paused', last_event_seq: 1 }), seq: 2 })
    await vi.waitFor(() => expect(button('Next Day')).toBeEnabled())

    // Next Day returns to paused: the button stays enabled (spec 12).
    await user.click(button('Next Day'))
    await vi.waitFor(() => expect(screen.getByTestId('run-last-control')).toHaveTextContent('advance_one_tick'))
    expect(button('Next Day')).toBeEnabled()

    await user.click(button('Resume'))
    await vi.waitFor(() => expect(button('Next Day')).toBeDisabled())
    session.stop()
  })

  it.each([
    ['after the answer to the request', false],
    ['before the answer to the request', true],
  ])('keeps Next Day enabled and focused through the tick it asked for, events %s', async (_when, answerLast) => {
    // Criterion 18; spec 12 §Simulation controls: Next Day returns to paused.
    // A button disabled for the length of the tick would drop keyboard focus
    // to the page, and the next Enter would do nothing.
    const user = userEvent.setup()
    const server = createServer()
    let answer = () => {}
    if (answerLast) {
      const held = new Promise<void>((resolve) => {
        answer = resolve
      })
      server.handlers['POST /control/next_day'] = async () => {
        await held
        return { body: { ok: true, accepted: true, effect: 'advance_one_tick', run_mode: 'paused', command_scope: 'world' } }
      }
    }
    const { session, es } = await connect(server)
    renderStrip(session)
    const nextDay = button('Next Day')
    // Every change of the attribute is recorded, a passing one included.
    let disabledChanges = 0
    const observer = new MutationObserver((changes) => {
      disabledChanges += changes.length
    })
    observer.observe(nextDay, { attributes: true, attributeFilter: ['disabled'] })

    nextDay.focus()
    expect(nextDay).toHaveFocus()
    await user.keyboard('{Enter}')
    await settle()
    expect(server.callsTo('POST', '/control/next_day')).toHaveLength(1)

    const stillOperable = () => {
      expect(button('Next Day')).toBe(nextDay)
      expect(nextDay).toBeEnabled()
      expect(document.activeElement).toBe(nextDay)
    }
    stillOperable()
    const tick = [
      { event: 'tick_intake_window_opened', data: { tick_id: 6, intake_window_ms: 0, tick_wall_clock_base_ms: 1000 }, seq: 1 },
      { event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 2 },
      { event: 'tick_committed', data: { tick_id: 6, simulation_date: '2030-03-07', inter_tick_wait_ms: 0 }, seq: 3 },
      {
        event: 'state_snapshot',
        data: makeSnapshot({ tick_id: 6, simulation_date: '2030-03-07', run_mode: 'paused', last_event_seq: 3 }),
        seq: 4,
      },
    ]
    for (const envelope of tick) {
      es.emit(envelope)
      await settle()
      stillOperable()
    }
    answer()
    await settle()
    stillOperable()
    // The tick was applied: the strip moved on, and the mode is as it was.
    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^6$/)
    expect(screen.getByTestId('run-mode')).toHaveTextContent('PAUSED')
    expect(screen.getByTestId('run-last-control')).toHaveTextContent('advance_one_tick')

    await user.keyboard('{Enter}')
    await settle()
    expect(server.callsTo('POST', '/control/next_day')).toHaveLength(2)
    stillOperable()
    observer.disconnect()
    expect(disabledChanges).toBe(0)
    session.stop()
  })

  it('marks the speed button that matches the current speed as pressed', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    renderStrip(session)
    const pressed = () => [1, 2, 3].map((n) => button(`Speed ${n}×`).getAttribute('aria-pressed'))
    expect(pressed()).toEqual(['true', 'false', 'false'])

    await user.click(button('Speed 3×'))
    await vi.waitFor(() => expect(pressed()).toEqual(['false', 'false', 'true']))
    expect(screen.getByTestId('run-speed')).toHaveTextContent('3×')

    // Another client changed the speed: the stream says so.
    es.emit({ event: 'speed_changed', data: { previous_multiplier: 3, speed_multiplier: 2 }, seq: 1 })
    await vi.waitFor(() => expect(pressed()).toEqual(['false', 'true', 'false']))
    expect(screen.getByTestId('run-speed')).toHaveTextContent('2×')
    session.stop()
  })

  it('shows the reason of a rejected control and keeps the run mode the server returned', async () => {
    const user = userEvent.setup()
    const server = createServer()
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
    const { session } = await connect(server)
    renderStrip(session)

    await user.click(button('Next Day'))
    const last = await screen.findByTestId('run-last-control')
    expect(last).toHaveTextContent('next_day_requires_paused_state')
    expect(last).toHaveClass('tone-alert')
    expect(screen.getByTestId('run-mode')).toHaveTextContent('RUNNING')
    session.stop()
  })

  it('shows the validation codes of a rejected reload', async () => {
    const user = userEvent.setup()
    const server = createServer()
    server.handlers['POST /control/reload_config'] = () => ({
      body: {
        ok: false,
        accepted: false,
        reloaded: false,
        rejection_reason: 'config_validation_failed',
        error_codes: ['E_WORLD_MISSING_POP', 'E_RATE_OUT_OF_RANGE'],
        run_mode: 'paused',
      },
    })
    const { session } = await connect(server)
    renderStrip(session)

    await user.click(button('Reload'))
    const last = await screen.findByTestId('run-last-control')
    expect(last).toHaveTextContent('config_validation_failed [E_WORLD_MISSING_POP, E_RATE_OUT_OF_RANGE]')
    expect(last).toHaveClass('tone-alert')
    session.stop()
  })

  it('shows a control that could not be sent, and an HTTP error, as rejected', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connect(server)
    renderStrip(session)

    server.handlers['POST /control/speed'] = () => ({ status: 422, body: { detail: 'bad multiplier' } })
    await user.click(button('Speed 2×'))
    await vi.waitFor(() => expect(screen.getByTestId('run-last-control')).toHaveTextContent('HTTP 422'))
    expect(screen.getByTestId('run-last-control')).toHaveClass('tone-alert')
    // A rejected speed change leaves the speed shown as it was.
    expect(button('Speed 1×')).toHaveAttribute('aria-pressed', 'true')

    server.down = new Error('connection refused')
    await user.click(button('Pause'))
    await vi.waitFor(() => expect(screen.getByTestId('run-last-control')).toHaveTextContent('connection refused'))
    expect(screen.getByTestId('run-last-control')).toHaveClass('tone-alert')
    session.stop()
  })

  it('carries every control as a labelled button in the strip, Exit included', async () => {
    const server = createServer()
    const { session } = await connect(server)
    renderStrip(session)
    const controls = screen.getByRole('group', { name: 'Run controls' })
    const names = within(controls)
      .getAllByRole('button')
      .map((b) => b.getAttribute('aria-label') ?? b.textContent)
    expect(names).toEqual(['Pause', 'Resume', 'Next Day', 'Speed 1×', 'Speed 2×', 'Speed 3×', 'Reload', 'Shutdown', 'Exit'])
    for (const b of within(controls).getAllByRole('button')) expect(b).toHaveAttribute('type', 'button')
    session.stop()
  })
})

// Handoff 93 review follow-up 1 (2026-12-28). Spec 60 §Web client, Shell:
// "While no stream is live, including after Exit, between retries and while
// offline, run-strip commands ... are disabled. Exit and Reconnect stay
// available. The strip does not present a stale `running` mode as live."
describe('RunStrip while no stream is live (review follow-up 1)', () => {
  beforeEach(() => MockEventSource.reset())

  const COMMANDS = ['Pause', 'Resume', 'Next Day', 'Speed 1×', 'Speed 2×', 'Speed 3×', 'Reload', 'Shutdown']
  const strip = () => screen.getByRole('banner', { name: 'Run strip' })
  const mode = () => screen.getByTestId('run-mode')
  const lastKnown = () => screen.queryByTestId('run-mode-last')
  const noStreamNote = () => screen.queryByTestId('run-no-stream')
  /** The strip's text with the part that is marked "last known" taken out. */
  const stripTextNotMarked = () => (strip().textContent ?? '').replace(lastKnown()?.textContent ?? '', '')

  interface Scene {
    session: Session
    /** What the strip shows in place of the run mode. */
    label: string
    /** Bring the stream back: Reconnect where one is needed, then the open. */
    goLive: () => Promise<void>
  }

  async function connectedStrip(server: MockServer, deps: Partial<SessionDeps> = {}) {
    const { session, es } = await connect(server, deps)
    renderStrip(session)
    return { session, es }
  }

  const reconnectAndOpen = async (session: Session) => {
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
  }

  const SCENES: Record<string, (server: MockServer) => Promise<Scene>> = {
    'after Exit': async (server) => {
      const user = userEvent.setup()
      const { session } = await connectedStrip(server)
      await user.click(button('Exit'))
      await settle()
      return { session, label: 'DISCONNECTED', goLive: () => reconnectAndOpen(session) }
    },
    'while waiting after an unexpected close': async (server) => {
      const { session, es } = await connectedStrip(server)
      // The server is away, so an automatic retry that starts during the
      // test fails at once and the session is between retries again.
      server.down = new Error('connection refused')
      es.fail()
      await settle()
      return {
        session,
        label: 'NO STREAM',
        goLive: async () => {
          server.down = null
          await reconnectAndOpen(session)
        },
      }
    },
    'while offline': async (server) => {
      const { session, es } = await connectedStrip(server, { maxAttemptsNoRestart: 1 })
      es.emit({
        event: 'server_shutdown',
        data: { reason: 'manual_shutdown', grace_period_ms: 0, reconnect_after_ms: 0, will_restart: false },
      })
      server.down = new Error('connection refused')
      es.fail()
      await vi.waitFor(() => expect(session.getState().conn).toBe('offline'))
      await settle()
      return {
        session,
        label: 'OFFLINE',
        goLive: async () => {
          server.down = null
          await reconnectAndOpen(session)
        },
      }
    },
    'while connecting': async (server) => {
      const session = newSession(server)
      renderStrip(session)
      session.start()
      await settle()
      // The snapshot is read and the stream is requested, not open yet.
      expect(MockEventSource.instances).toHaveLength(1)
      return {
        session,
        label: 'CONNECTING',
        goLive: async () => {
          MockEventSource.last.open()
          await settle()
        },
      }
    },
  }

  describe.each(Object.keys(SCENES))('%s', (when) => {
    it.each(COMMANDS)('%s is disabled, and enabled again once the session is live', async (name) => {
      const user = userEvent.setup()
      const server = createServer()
      const { session, goLive } = await SCENES[when](server)
      expect(session.getState().conn).not.toBe('live')
      expect(button(name)).toBeDisabled()

      // A press on it sends nothing.
      await user.click(button(name))
      await settle()
      expect(posts(server)).toHaveLength(0)

      await goLive()
      expect(session.getState().conn).toBe('live')
      // The world of the harness is paused, so Next Day is enabled too.
      await vi.waitFor(() => expect(button(name)).toBeEnabled())
      await user.click(button(name))
      await vi.waitFor(() => expect(posts(server)).toHaveLength(1))
      session.stop()
    })

    it('Exit is not disabled, the strip says that commands are disabled, and names the connection in place of the mode', async () => {
      const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running', engine_state: 'running' }) })
      const { session, label, goLive } = await SCENES[when](server)

      expect(button('Exit')).toBeEnabled()
      expect(noStreamNote()).toHaveTextContent('No live stream: commands are disabled.')
      expect(mode()).toHaveTextContent(new RegExp(`^${label}$`))
      // A stale run mode is not presented as live, anywhere on the strip.
      expect(mode()).not.toHaveTextContent(/running/i)
      expect(stripTextNotMarked()).not.toMatch(/running/i)
      // The intake state is the server's, and there is no stream to say it.
      expect(screen.getByTestId('run-intake')).toHaveTextContent(/^-$/)
      expect(screen.getByTestId('run-countdown')).not.toHaveTextContent(/Intake closes|Processing/)

      await goLive()
      await vi.waitFor(() => expect(mode()).toHaveTextContent(/^RUNNING$/))
      expect(lastKnown()).not.toBeInTheDocument()
      expect(noStreamNote()).not.toBeInTheDocument()
      expect(screen.getByTestId('run-intake')).toHaveTextContent(/^(OPEN|CLOSED)$/)
      expect(button('Exit')).toBeEnabled()
      session.stop()
    })
  })

  it('Exit is enabled before the session starts and while it is live', async () => {
    const server = createServer()
    const session = newSession(server)
    renderStrip(session)
    // Not started: no stream, no snapshot, nothing known to show as a mode.
    expect(button('Exit')).toBeEnabled()
    for (const name of COMMANDS) expect(button(name), name).toBeDisabled()
    expect(mode()).toHaveTextContent(/^NO STREAM$/)
    expect(lastKnown()).not.toBeInTheDocument()

    session.start()
    await settle()
    MockEventSource.last.open()
    await vi.waitFor(() => expect(button('Pause')).toBeEnabled())
    expect(button('Exit')).toBeEnabled()
    session.stop()
  })

  it('after Exit from a running world shows the last known mode, marked as last known, and not RUNNING', async () => {
    const user = userEvent.setup()
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running', engine_state: 'running' }) })
    const { session } = await connectedStrip(server)
    expect(mode()).toHaveTextContent(/^RUNNING$/)
    expect(lastKnown()).not.toBeInTheDocument()

    await user.click(button('Exit'))
    await vi.waitFor(() => expect(mode()).toHaveTextContent(/^DISCONNECTED$/))
    expect(mode()).not.toHaveClass('tone-ok')
    expect(lastKnown()).toHaveTextContent('(last known: running)')
    expect(lastKnown()).toHaveClass('tone-muted')
    expect(strip().textContent).not.toContain('RUNNING')
    expect(stripTextNotMarked()).not.toMatch(/running/i)
    // Exit sent nothing, and stays where it was.
    expect(posts(server)).toHaveLength(0)
    expect(button('Exit')).toBeEnabled()
    expect(screen.getByTestId('run-countdown')).toHaveTextContent(/^$/)
    session.stop()
  })

  it('between retries shows the wait in the countdown and the last known mode beside the connection', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running', engine_state: 'running' }) })
    const { session, es } = await connectedStrip(server)
    es.emit({
      event: 'tick_intake_window_opened',
      data: { tick_id: 6, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 },
      seq: 1,
    })
    await vi.waitFor(() => expect(screen.getByTestId('run-countdown')).toHaveTextContent(/^Intake closes: /))
    expect(screen.getByTestId('run-intake')).toHaveTextContent('OPEN')

    es.emit({
      event: 'server_shutdown',
      data: { reason: 'dev_reload', grace_period_ms: 0, reconnect_after_ms: 60_000, will_restart: true },
    })
    es.fail()
    await vi.waitFor(() => expect(mode()).toHaveTextContent(/^NO STREAM$/))
    expect(lastKnown()).toHaveTextContent('(last known: shutting down)')
    // The tick that was in progress is not counted down, and its intake
    // window is not shown as open.
    expect(screen.getByTestId('run-countdown')).toHaveTextContent(/^Reconnect in: /)
    expect(screen.getByTestId('run-intake')).toHaveTextContent(/^-$/)
    session.stop()
  })

  it('while offline shows OFFLINE once, with no last known mode', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running', engine_state: 'running' }) })
    const { session } = await SCENES['while offline'](server)
    expect(mode()).toHaveTextContent(/^OFFLINE$/)
    expect(lastKnown()).not.toBeInTheDocument()
    expect(strip().textContent).not.toMatch(/running/i)
    session.stop()
  })

  it('Next Day needs a paused world and a live stream', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connectedStrip(server)
    // Paused and live.
    expect(button('Next Day')).toBeEnabled()
    expect(button('Next Day')).not.toHaveAttribute('title')

    // Paused, no stream.
    await user.click(button('Exit'))
    await vi.waitFor(() => expect(button('Next Day')).toBeDisabled())
    expect(lastKnown()).toHaveTextContent('(last known: paused)')
    expect(button('Next Day')).toHaveAttribute('title', expect.stringMatching(/no live stream/i))

    // Live again, and the world is running now: disabled for that reason.
    server.snapshot = makeSnapshot({ run_mode: 'running', engine_state: 'running' })
    await reconnectAndOpen(session)
    await vi.waitFor(() => expect(mode()).toHaveTextContent(/^RUNNING$/))
    expect(button('Next Day')).toBeDisabled()
    expect(button('Next Day')).toHaveAttribute('title', 'Next Day is available while paused')
    expect(button('Pause')).toBeEnabled()
    expect(posts(server)).toHaveLength(0)
    session.stop()
  })

  it.each([
    ['an unexpected close', false],
    ['Exit', true],
  ])('a Resume answered after %s does not present "running" as live', async (_how, byExit) => {
    const user = userEvent.setup()
    const server = createServer()
    let answer = () => {}
    const held = new Promise<void>((resolve) => {
      answer = resolve
    })
    server.handlers['POST /control/resume'] = async () => {
      await held
      return { body: { ok: true, accepted: true, effect: 'immediate', run_mode: 'running', command_scope: 'world' } }
    }
    const { session, es } = await connectedStrip(server)
    expect(mode()).toHaveTextContent(/^PAUSED$/)
    await user.click(button('Resume'))
    await settle()
    expect(server.callsTo('POST', '/control/resume')).toHaveLength(1)

    if (byExit) {
      await user.click(button('Exit'))
    } else {
      server.down = new Error('connection refused')
      es.fail()
    }
    await vi.waitFor(() => expect(button('Resume')).toBeDisabled())
    answer()
    // The answer is shown: the command and its effect, as the server said.
    await vi.waitFor(() => expect(screen.getByTestId('run-last-control')).toHaveTextContent('resume: immediate'))

    expect(mode()).toHaveTextContent(byExit ? /^DISCONNECTED$/ : /^NO STREAM$/)
    expect(lastKnown()).toHaveTextContent('(last known: running)')
    // Nothing outside the part marked "last known" says the world is running.
    expect(screen.getByTestId('run-last-control')).not.toHaveTextContent(/running/i)
    expect(stripTextNotMarked()).not.toMatch(/running/i)
    for (const name of COMMANDS) expect(button(name), name).toBeDisabled()
    expect(button('Exit')).toBeEnabled()
    expect(posts(server)).toHaveLength(1)
    session.stop()
  })

  it('drops the run mode of the last control answer from the strip once the stream is gone', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connectedStrip(server)
    await user.click(button('Resume'))
    await vi.waitFor(() => expect(screen.getByTestId('run-last-control')).toHaveTextContent('resume: immediate → running'))
    expect(mode()).toHaveTextContent(/^RUNNING$/)

    await user.click(button('Exit'))
    await vi.waitFor(() => expect(mode()).toHaveTextContent(/^DISCONNECTED$/))
    // The command and its effect stay; the mode it led to is not repeated.
    expect(screen.getByTestId('run-last-control')).toHaveTextContent(/^resume: immediate$/)
    expect(stripTextNotMarked()).not.toMatch(/running/i)
    session.stop()
  })

  it('starts a new stream with no last-control readout', async () => {
    // The answer to a control sent on an earlier stream describes a world that
    // may have been replaced since: "resume → running" beside a paused world.
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connectedStrip(server)
    await user.click(button('Resume'))
    await vi.waitFor(() => expect(screen.getByTestId('run-last-control')).toHaveTextContent('resume: immediate → running'))
    await user.click(button('Exit'))
    await vi.waitFor(() => expect(mode()).toHaveTextContent(/^DISCONNECTED$/))
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await vi.waitFor(() => expect(mode()).toHaveTextContent(/^PAUSED$/))
    expect(screen.queryByTestId('run-last-control')).toBeNull()
    session.stop()
  })

  it('keeps the reason of a control that failed, after the stream is gone', async () => {
    const user = userEvent.setup()
    const server = createServer()
    server.handlers['POST /control/next_day'] = () => ({
      body: { ok: false, accepted: false, effect: 'rejected', run_mode: 'running', rejection_reason: 'next_day_requires_paused_state' },
    })
    const { session } = await connectedStrip(server)
    await user.click(button('Next Day'))
    await vi.waitFor(() => expect(screen.getByTestId('run-last-control')).toHaveTextContent('next_day_requires_paused_state'))

    await user.click(button('Exit'))
    await vi.waitFor(() => expect(mode()).toHaveTextContent(/^DISCONNECTED$/))
    const last = screen.getByTestId('run-last-control')
    expect(last).toHaveTextContent(/^next_day: rejected \(next_day_requires_paused_state\)$/)
    expect(last).toHaveClass('tone-alert')
    session.stop()
  })
})
