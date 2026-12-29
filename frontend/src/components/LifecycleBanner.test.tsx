// Handoff 93 criteria 5 and 6 through the UI: the lifecycle banner, Reconnect
// and Exit (spec 12 §Simulation controls, §Realtime robustness; spec 52
// §Shutdown and reconnect, §Manual reconnect; spec 60 §Web client, Shell).
// The shell is rendered whole, so the run strip and Logs show what the
// operator would see.

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { UserEvent } from '@testing-library/user-event'
import { beforeEach, describe, expect, it } from 'vitest'
import App from '../App'
import { SessionContext } from '../session/context'
import type { SessionDeps } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, settle } from '../test/harness'
import type { MockServer } from '../test/harness'
import { LifecycleBanner } from './LifecycleBanner'

async function openApp(server: MockServer, deps: Partial<SessionDeps> = {}) {
  const { session, es } = await connect(server, deps)
  render(<App session={session} />)
  return { session, es }
}

const banner = () => screen.queryByLabelText('Lifecycle banner')
const reconnectButton = () => screen.getByRole('button', { name: 'Reconnect' })
const posts = (server: MockServer) => server.calls.filter((c) => c.method === 'POST')

/** The text of every line of the Logs section, as shown. */
async function logLines(user: UserEvent): Promise<string[]> {
  await user.keyboard('7')
  const list = await screen.findByRole('listbox', { name: 'Log lines' })
  return within(list)
    .queryAllByRole('option')
    .map((option) => option.textContent ?? '')
}

describe('LifecycleBanner, Exit and Reconnect (criteria 5, 6)', () => {
  beforeEach(() => MockEventSource.reset())

  it('shows a connecting notice with Reconnect disabled until the stream is live, then no banner', async () => {
    const server = createServer()
    const session = newSession(server)
    render(<App session={session} />)

    await waitFor(() => expect(banner()).toHaveTextContent('Connecting to the simulation server'))
    expect(banner()).toHaveAttribute('role', 'status')
    expect(reconnectButton()).toBeDisabled()

    await settle()
    // Still connecting: the stream is requested but not open yet.
    expect(MockEventSource.instances).toHaveLength(1)
    expect(reconnectButton()).toBeDisabled()

    MockEventSource.last.open()
    await waitFor(() => expect(banner()).not.toBeInTheDocument())
    expect(screen.queryByRole('button', { name: 'Reconnect' })).not.toBeInTheDocument()
    expect(posts(server)).toHaveLength(0)
    session.stop()
  })

  it('offers Reconnect on a session that has no stream yet, and connects with GETs only', async () => {
    // Spec 12 §Simulation controls: whenever a client has no live event
    // stream, Reconnect is offered. That includes a session not yet started.
    const user = userEvent.setup()
    const server = createServer()
    const session = newSession(server)
    render(
      <SessionContext.Provider value={session}>
        <LifecycleBanner />
      </SessionContext.Provider>,
    )
    expect(banner()).toHaveTextContent('No event stream.')
    expect(banner()).toHaveAttribute('role', 'status')
    expect(reconnectButton()).toBeEnabled()
    expect(server.calls).toHaveLength(0)

    await user.click(reconnectButton())
    await waitFor(() => expect(MockEventSource.instances).toHaveLength(1))
    expect(reconnectButton()).toBeDisabled()
    MockEventSource.last.open()
    await waitFor(() => expect(banner()).not.toBeInTheDocument())
    expect(server.calls.length).toBeGreaterThan(0)
    expect(server.calls.every((c) => c.method === 'GET')).toBe(true)
    session.stop()
  })

  it('Exit makes no request, closes the stream and leaves Reconnect available', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await openApp(server)
    expect(banner()).not.toBeInTheDocument()
    const callsBefore = server.calls.length

    await user.click(screen.getByRole('button', { name: 'Exit' }))
    await settle()

    // Criterion 6: no reload, no shutdown, no request of any kind.
    expect(server.calls).toHaveLength(callsBefore)
    expect(posts(server)).toHaveLength(0)
    expect(es.closed).toBe(true)
    expect(MockEventSource.instances).toHaveLength(1)

    expect(banner()).toHaveTextContent('Session closed by Exit')
    expect(banner()).toHaveAttribute('role', 'status')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(reconnectButton()).toBeEnabled()
    // The strip, and Exit itself, stay in place.
    expect(screen.getByRole('button', { name: 'Exit' })).toBeEnabled()

    expect((await logLines(user)).some((line) => line.includes('exit: this browser session disconnected'))).toBe(true)
    session.stop()
  })

  it('Reconnect after Exit opens a new stream, sends no control command and reads a new snapshot', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await openApp(server)
    await user.click(screen.getByRole('button', { name: 'Exit' }))
    await settle()
    const callsBefore = server.calls.length

    // The server went on while this browser was away.
    server.snapshot = makeSnapshot({ tick_id: 6, simulation_date: '2030-03-07', run_mode: 'running', last_event_seq: 0 })
    await user.click(reconnectButton())
    await settle()

    // Connecting: a second stream is requested and Reconnect is disabled.
    expect(MockEventSource.instances).toHaveLength(2)
    expect(reconnectButton()).toBeDisabled()
    expect(banner()).toHaveTextContent('Connecting')
    // A click while the attempt runs starts no second attempt.
    await user.click(reconnectButton())
    await settle()
    expect(MockEventSource.instances).toHaveLength(2)

    MockEventSource.last.open()
    await waitFor(() => expect(banner()).not.toBeInTheDocument())

    const made = server.calls.slice(callsBefore)
    expect(made.map((c) => `${c.method} ${c.path}`).slice(0, 2)).toEqual(['GET /snapshot', 'GET /history/events'])
    expect(made.every((c) => c.method === 'GET')).toBe(true)
    expect(posts(server)).toHaveLength(0)
    // Rebuilt from the new snapshot.
    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^6$/)
    expect(screen.getByTestId('run-date')).toHaveTextContent('2030-03-07')
    expect(screen.getByTestId('run-mode')).toHaveTextContent('RUNNING')
    session.stop()
  })

  it('Reconnect works from the keyboard', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await openApp(server)
    await user.click(screen.getByRole('button', { name: 'Exit' }))
    await settle()

    // Exit is the last run-strip control; the banner follows it in tab order.
    await user.tab()
    expect(reconnectButton()).toHaveFocus()
    await user.keyboard('{Enter}')
    await settle()
    expect(MockEventSource.instances).toHaveLength(2)
    expect(posts(server)).toHaveLength(0)
    session.stop()
  })

  it('shows the expected close after server_shutdown as a notice, not a transport error', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await openApp(server)

    es.emit({
      event: 'server_shutdown',
      data: { reason: 'manual_shutdown', grace_period_ms: 500, reconnect_after_ms: 60_000, will_restart: true },
    })
    await waitFor(() => expect(banner()).toHaveTextContent('Server restarting: manual_shutdown'))
    // The stream is still open: a notice, and no Reconnect yet.
    expect(banner()).toHaveAttribute('role', 'status')
    expect(screen.queryByRole('button', { name: 'Reconnect' })).not.toBeInTheDocument()
    expect(screen.getByTestId('run-mode')).toHaveTextContent('SHUTTING DOWN')

    es.fail()
    await waitFor(() => expect(banner()).toHaveTextContent('Server shut down (will_restart=true)'))
    expect(banner()).toHaveAttribute('role', 'status')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(reconnectButton()).toBeEnabled()
    // The wait follows the server hint (spec 12 §Realtime robustness).
    expect(banner()).toHaveTextContent('Retrying in 1:00')
    expect(screen.getByTestId('run-countdown')).toHaveTextContent(/^Reconnect in: /)

    const lines = await logLines(user)
    expect(lines.some((line) => line.includes('server_shutdown reason=manual_shutdown'))).toBe(true)
    expect(lines.some((line) => /unexpected/i.test(line))).toBe(false)
    expect(lines.some((line) => /connection failed|reconnect failed/i.test(line))).toBe(false)
    expect(posts(server)).toHaveLength(0)
    session.stop()
  })

  it('shows an unexpected close as an alert and offers Reconnect', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await openApp(server)

    es.fail()
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveAttribute('aria-label', 'Lifecycle banner')
    expect(alert).toHaveTextContent('Event stream unavailable')
    expect(within(alert).getByRole('button', { name: 'Reconnect' })).toBeEnabled()
    // Displayed state is kept while the stream is away (spec 52 §Manual reconnect).
    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^5$/)

    expect((await logLines(user)).some((line) => line.includes('unexpected stream close'))).toBe(true)

    await user.click(reconnectButton())
    await settle()
    expect(MockEventSource.instances).toHaveLength(2)
    MockEventSource.last.open()
    await waitFor(() => expect(banner()).not.toBeInTheDocument())
    expect(posts(server)).toHaveLength(0)
    session.stop()
  })

  it('keeps Reconnect available when a manual attempt fails', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await openApp(server)
    es.fail()
    await screen.findByRole('alert')

    server.down = new Error('connection refused')
    await user.click(reconnectButton())
    await waitFor(() => expect(reconnectButton()).toBeEnabled())
    expect(banner()).toHaveTextContent('Event stream unavailable')
    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^5$/)
    expect((await logLines(user)).some((line) => line.includes('reconnect failed: snapshot read failed: connection refused'))).toBe(
      true,
    )
    expect(posts(server)).toHaveLength(0)
    session.stop()
  })

  it('offers Reconnect when the server is offline, and a reconnect starts from a new snapshot', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await openApp(server, { maxAttemptsNoRestart: 1 })
    es.emit({
      event: 'transaction_intent_event',
      data: { tick_id: 5, intent_id: 'Spend', root_intent_id: 'root-before-shutdown', intent_stage: 'original_incoming' },
      seq: 1,
    })
    es.emit({
      event: 'server_shutdown',
      data: { reason: 'manual_shutdown', grace_period_ms: 0, reconnect_after_ms: 0, will_restart: false },
    })
    await waitFor(() => expect(banner()).toHaveTextContent('Server shutting down: manual_shutdown'))

    server.down = new Error('connection refused')
    es.fail()
    await waitFor(() => expect(banner()).toHaveTextContent('Server offline (will not restart). Press Reconnect to try again.'))
    expect(screen.getByTestId('run-mode')).toHaveTextContent('OFFLINE')
    expect(reconnectButton()).toBeEnabled()
    const offlineLines = await logLines(user)
    expect(offlineLines.some((line) => /unexpected/i.test(line))).toBe(false)
    expect(offlineLines.some((line) => /connection failed/i.test(line))).toBe(false)

    // A new server process: tick 0 of a new world.
    server.down = null
    server.snapshot = makeSnapshot({ tick_id: 0, simulation_date: '2030-03-01', last_event_seq: 0 })
    const streams = MockEventSource.instances.length
    await user.click(reconnectButton())
    await settle()
    expect(MockEventSource.instances).toHaveLength(streams + 1)
    MockEventSource.last.open()
    await waitFor(() => expect(banner()).not.toBeInTheDocument())

    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^0$/)
    expect(screen.getByTestId('run-mode')).toHaveTextContent('PAUSED')
    expect(posts(server)).toHaveLength(0)
    // The reconnect after `server_shutdown` is a world reset: the old lines are gone.
    await user.keyboard('2')
    const pipeline = await screen.findByRole('listbox', { name: 'Pipeline events' })
    expect(within(pipeline).queryAllByRole('option')).toHaveLength(0)
    session.stop()
  })

  it('shows pause pending, and returns to running on pause_cancelled', async () => {
    const server = createServer({ snapshot: makeSnapshot({ run_mode: 'running', engine_state: 'running' }) })
    const { session, es } = await openApp(server)
    const mode = screen.getByTestId('run-mode')
    expect(mode).toHaveTextContent('RUNNING')

    es.emit({ event: 'pause_requested', data: { tick_id: 5 }, seq: 1 })
    await waitFor(() => expect(mode).toHaveTextContent('PAUSE PENDING'))
    // Pause pending is not an error and not a lost stream.
    expect(banner()).not.toBeInTheDocument()

    es.emit({ event: 'pause_cancelled', data: { tick_id: 5 }, seq: 2 })
    await waitFor(() => expect(mode).toHaveTextContent('RUNNING'))

    es.emit({ event: 'pause_requested', data: { tick_id: 5 }, seq: 3 })
    await waitFor(() => expect(mode).toHaveTextContent('PAUSE PENDING'))
    es.emit({ event: 'tick_committed', data: { tick_id: 5 }, seq: 4 })
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ run_mode: 'paused', last_event_seq: 4 }), seq: 5 })
    await waitFor(() => expect(mode).toHaveTextContent('PAUSED'))
    session.stop()
  })

  it('shows the banner on world_restarting and removes it on world_restarted', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await openApp(server)

    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_config' } })
    await waitFor(() => expect(banner()).toHaveTextContent('World restarting (generation 1, reason: reload_config)'))
    expect(banner()).toHaveAttribute('role', 'status')
    expect(screen.getByTestId('run-mode')).toHaveTextContent('RESTARTING')
    // The stream is live: Reconnect is not offered.
    expect(screen.queryByRole('button', { name: 'Reconnect' })).not.toBeInTheDocument()
    // Displayed world state is replaced only after the restart completes (spec 12).
    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^5$/)

    const restarted = makeSnapshot({ world_generation: 1, tick_id: 0, simulation_date: '2030-03-01', last_event_seq: 0 })
    es.emit({ event: 'world_restarted', data: { world_generation: 1, tick_id: 0, snapshot: restarted } })
    await waitFor(() => expect(banner()).not.toBeInTheDocument())
    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^0$/)
    expect(screen.getByTestId('run-date')).toHaveTextContent('2030-03-01')
    expect(screen.getByTestId('run-mode')).toHaveTextContent('PAUSED')

    const lines = await logLines(user)
    expect(lines.some((line) => line.includes('world_restarted gen=1'))).toBe(true)
    session.stop()
  })

  it('removes the restart banner when the reload fails and keeps the old world', async () => {
    const server = createServer()
    const { session, es } = await openApp(server)
    es.emit({ event: 'world_restarting', data: { world_generation: 1, reason: 'reload_config' } })
    await waitFor(() => expect(banner()).toBeInTheDocument())

    es.emit({
      event: 'world_restart_failed',
      data: { world_generation: 0, error_codes: ['E_WORLD_MISSING_POP'], rejection_reason: 'config_validation_failed' },
    })
    await waitFor(() => expect(banner()).not.toBeInTheDocument())
    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^5$/)
    session.stop()
  })
})

// Handoff 93 review follow-up 1 (2026-12-28). Spec 60 §Web client, Shell:
// while no stream is live the commands are disabled; "Exit and Reconnect stay
// available".
describe('Reconnect and Exit while no stream is live (review follow-up 1)', () => {
  beforeEach(() => MockEventSource.reset())

  const COMMANDS = ['Pause', 'Resume', 'Next Day', 'Speed 1×', 'Speed 2×', 'Speed 3×', 'Reload', 'Shutdown']
  const commandsDisabled = () => COMMANDS.map((name) => (screen.getByRole('button', { name }) as HTMLButtonElement).disabled)
  const exitButton = () => screen.getByRole('button', { name: 'Exit' })

  /** Each leaves the app without a stream. */
  const SCENES: Record<string, (user: UserEvent, server: MockServer) => Promise<{ session: Awaited<ReturnType<typeof openApp>>['session'] }>> = {
    'after Exit': async (user, server) => {
      const { session } = await openApp(server)
      await user.click(exitButton())
      await waitFor(() => expect(banner()).toHaveTextContent('Session closed by Exit'))
      return { session }
    },
    'between retries after an unexpected close': async (_user, server) => {
      const { session, es } = await openApp(server)
      // An automatic retry that starts during the test fails at once.
      server.down = new Error('connection refused')
      es.fail()
      await waitFor(() => expect(banner()).toHaveTextContent('Event stream unavailable'))
      return { session }
    },
    'between retries after server_shutdown': async (_user, server) => {
      const { session, es } = await openApp(server)
      es.emit({
        event: 'server_shutdown',
        data: { reason: 'dev_reload', grace_period_ms: 0, reconnect_after_ms: 60_000, will_restart: true },
      })
      es.fail()
      await waitFor(() => expect(banner()).toHaveTextContent('Server shut down (will_restart=true)'))
      return { session }
    },
    'while offline': async (_user, server) => {
      const { session, es } = await openApp(server, { maxAttemptsNoRestart: 1 })
      es.emit({
        event: 'server_shutdown',
        data: { reason: 'manual_shutdown', grace_period_ms: 0, reconnect_after_ms: 0, will_restart: false },
      })
      server.down = new Error('connection refused')
      es.fail()
      await waitFor(() => expect(banner()).toHaveTextContent('Server offline'))
      return { session }
    },
  }

  it.each(Object.keys(SCENES))('%s: Reconnect and Exit are available, the commands are not', async (when) => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await SCENES[when](user, server)

    expect(reconnectButton()).toBeEnabled()
    expect(exitButton()).toBeEnabled()
    expect(commandsDisabled()).toEqual(COMMANDS.map(() => true))

    // The attempt: Reconnect waits for it, Exit does not, the commands do.
    server.down = null
    const streams = MockEventSource.instances.length
    await user.click(reconnectButton())
    await waitFor(() => expect(MockEventSource.instances).toHaveLength(streams + 1))
    expect(banner()).toHaveTextContent('Connecting')
    expect(reconnectButton()).toBeDisabled()
    expect(exitButton()).toBeEnabled()
    expect(commandsDisabled()).toEqual(COMMANDS.map(() => true))
    expect(screen.getByTestId('run-mode')).toHaveTextContent(/^CONNECTING$/)

    MockEventSource.last.open()
    await waitFor(() => expect(banner()).not.toBeInTheDocument())
    expect(commandsDisabled()).toEqual(COMMANDS.map(() => false))
    expect(exitButton()).toBeEnabled()
    // Reconnect is a client-session action: no command was sent on the way.
    expect(posts(server)).toHaveLength(0)
    session.stop()
  })

  it('Exit is available during a connect attempt and abandons it', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const session = newSession(server)
    render(<App session={session} />)
    await waitFor(() => expect(MockEventSource.instances).toHaveLength(1))
    expect(reconnectButton()).toBeDisabled()
    expect(exitButton()).toBeEnabled()
    expect(commandsDisabled()).toEqual(COMMANDS.map(() => true))

    await user.click(exitButton())
    await waitFor(() => expect(banner()).toHaveTextContent('Session closed by Exit'))
    expect(MockEventSource.last.closed).toBe(true)
    expect(reconnectButton()).toBeEnabled()
    expect(exitButton()).toBeEnabled()
    expect(commandsDisabled()).toEqual(COMMANDS.map(() => true))
    expect(posts(server)).toHaveLength(0)
    session.stop()
  })
})
