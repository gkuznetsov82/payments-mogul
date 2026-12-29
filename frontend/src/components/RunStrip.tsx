import { useEffect, useState } from 'react'
import { fmtSpeed } from '../format'
import { useSession, useSessionState } from '../session/context'
import { commandsEnabled, countdownText } from '../session/session'
import type { ConnState } from '../types'

const SPEEDS = [1, 2, 3] as const

const MODE_TONE: Record<string, string> = {
  running: 'tone-ok',
  paused: 'tone-accent',
  pause_pending: 'tone-warning',
  restarting: 'tone-warning',
  shutting_down: 'tone-alert',
  offline: 'tone-alert',
  idle: 'tone-muted',
}

/** What the strip shows in place of the run mode while no stream is live. */
const NOT_LIVE_LABEL: Record<ConnState, string> = {
  idle: 'NO STREAM',
  connecting: 'CONNECTING',
  live: '',
  waiting: 'NO STREAM',
  offline: 'OFFLINE',
  exited: 'DISCONNECTED',
}

const NO_STREAM_TITLE = 'No live stream: commands are disabled. Reconnect first.'

function Countdown() {
  const state = useSessionState()
  // The interval only asks for a repaint. The clock is read at render time: a
  // reading kept from before a phase change would show more time than the
  // phase has (spec 12 §Tick countdown interpretation).
  const [, repaint] = useState(0)
  useEffect(() => {
    const timer = setInterval(() => repaint((n) => n + 1), 250)
    return () => clearInterval(timer)
  }, [])
  return (
    <span data-testid="run-countdown" className="tone-muted">
      {countdownText(state, Date.now())}
    </span>
  )
}

/**
 * The always-visible run strip (spec 60 §Web client, Shell): tick, date,
 * currency, run mode, speed and the single-budget countdown, with Pause,
 * Resume, Next Day, speed, Reload, Shutdown and Exit. Each button calls the
 * existing control endpoint; Exit is client-local and sends nothing.
 */
export function RunStrip() {
  const session = useSession()
  const state = useSessionState()
  // Spec 60 §Web client, Shell: while no stream is live the commands are
  // disabled and the strip does not present a stale run mode as live. Exit
  // stays available; Reconnect is in the lifecycle banner.
  const live = commandsEnabled(state)
  const paused = state.runMode === 'paused'
  const control = state.lastControl
  const intake = state.intakeOpen || state.runMode === 'paused' || state.runMode === 'pause_pending'
  const lastMode = state.runMode.replace(/_/g, ' ')

  return (
    <header className="panel flex flex-col gap-2 p-2" aria-label="Run strip">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <span className="font-bold">Payments Mogul</span>
        <span>
          Tick: <span data-testid="run-tick" className="font-bold">{state.tickId}</span>
        </span>
        <span>
          Date: <span data-testid="run-date" className="font-bold">{state.simulationDate || '-'}</span>
        </span>
        <span>
          Currency: <span data-testid="run-currency">{state.defaultCurrency || '-'}</span>
        </span>
        <span>
          Mode:{' '}
          {live ? (
            <span data-testid="run-mode" className={`font-bold ${MODE_TONE[state.runMode] ?? 'tone-text'}`}>
              {lastMode.toUpperCase()}
            </span>
          ) : (
            <>
              <span data-testid="run-mode" className="tone-warning font-bold">
                {NOT_LIVE_LABEL[state.conn]}
              </span>
              {state.snapshot !== null && state.runMode !== 'offline' && (
                <span data-testid="run-mode-last" className="tone-muted">
                  {' '}
                  (last known: {lastMode})
                </span>
              )}
            </>
          )}
        </span>
        <span>
          Speed: <span data-testid="run-speed">{fmtSpeed(state.speed)}</span>
        </span>
        <span>
          Intake:{' '}
          <span data-testid="run-intake" className={!live ? 'tone-muted' : intake ? 'tone-ok' : 'tone-warning'}>
            {!live ? '-' : intake ? 'OPEN' : 'CLOSED'}
          </span>
        </span>
        <Countdown />
        {state.worldGeneration !== null && <span className="tone-muted">gen={state.worldGeneration}</span>}
      </div>
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Run controls">
        <button type="button" className="btn" disabled={!live} onClick={() => void session.control('pause')}>
          Pause
        </button>
        <button type="button" className="btn" disabled={!live} onClick={() => void session.control('resume')}>
          Resume
        </button>
        <button
          type="button"
          className="btn"
          disabled={!live || !paused}
          title={!live ? NO_STREAM_TITLE : paused ? undefined : 'Next Day is available while paused'}
          onClick={() => void session.control('next_day')}
        >
          Next Day
        </button>
        <span role="group" aria-label="Speed" className="flex gap-1">
          {SPEEDS.map((speed) => (
            <button
              key={speed}
              type="button"
              className="btn"
              aria-pressed={state.speed === speed}
              aria-label={`Speed ${speed}×`}
              disabled={!live}
              onClick={() => void session.setSpeed(speed)}
            >
              {speed}×
            </button>
          ))}
        </span>
        <button type="button" className="btn" disabled={!live} onClick={() => void session.control('reload_config')}>
          Reload
        </button>
        <button type="button" className="btn" disabled={!live} onClick={() => void session.control('shutdown')}>
          Shutdown
        </button>
        <button type="button" className="btn" onClick={() => session.exit()}>
          Exit
        </button>
        {!live && (
          <span data-testid="run-no-stream" className="tone-warning">
            No live stream: commands are disabled.
          </span>
        )}
        {control && (
          <span data-testid="run-last-control" className={control.reason || control.accepted === false ? 'tone-alert' : 'tone-muted'}>
            {control.action}
            {control.effect ? `: ${control.effect}` : ''}
            {/* The run mode an answer carried is shown only while the stream
                is live: after it, `→ running` would be a stale mode. */}
            {live && control.runMode ? ` → ${control.runMode}` : ''}
            {control.reason ? ` (${control.reason})` : ''}
          </span>
        )}
        {state.lastAck && (
          <span data-testid="run-last-ack" className="tone-muted">
            {state.lastAck}
          </span>
        )}
      </div>
    </header>
  )
}
