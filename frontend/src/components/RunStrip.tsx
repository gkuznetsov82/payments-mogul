import { useEffect, useState } from 'react'
import { fmtSpeed } from '../format'
import { useSession, useSessionState } from '../session/context'
import { countdownText } from '../session/session'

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
  const paused = state.runMode === 'paused'
  const control = state.lastControl
  const intake = state.intakeOpen || state.runMode === 'paused' || state.runMode === 'pause_pending'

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
          <span data-testid="run-mode" className={`font-bold ${MODE_TONE[state.runMode] ?? 'tone-text'}`}>
            {state.runMode.replace(/_/g, ' ').toUpperCase()}
          </span>
        </span>
        <span>
          Speed: <span data-testid="run-speed">{fmtSpeed(state.speed)}</span>
        </span>
        <span>
          Intake:{' '}
          <span data-testid="run-intake" className={intake ? 'tone-ok' : 'tone-warning'}>
            {intake ? 'OPEN' : 'CLOSED'}
          </span>
        </span>
        <Countdown />
        {state.worldGeneration !== null && <span className="tone-muted">gen={state.worldGeneration}</span>}
      </div>
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Run controls">
        <button type="button" className="btn" onClick={() => void session.control('pause')}>
          Pause
        </button>
        <button type="button" className="btn" onClick={() => void session.control('resume')}>
          Resume
        </button>
        <button
          type="button"
          className="btn"
          disabled={!paused}
          title={paused ? undefined : 'Next Day is available while paused'}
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
              onClick={() => void session.setSpeed(speed)}
            >
              {speed}×
            </button>
          ))}
        </span>
        <button type="button" className="btn" onClick={() => void session.control('reload_config')}>
          Reload
        </button>
        <button type="button" className="btn" onClick={() => void session.control('shutdown')}>
          Shutdown
        </button>
        <button type="button" className="btn" onClick={() => session.exit()}>
          Exit
        </button>
        {control && (
          <span data-testid="run-last-control" className={control.reason || control.accepted === false ? 'tone-alert' : 'tone-muted'}>
            {control.action}
            {control.effect ? `: ${control.effect}` : ''}
            {control.runMode ? ` → ${control.runMode}` : ''}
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
