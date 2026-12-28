import { useSession, useSessionState } from '../session/context'

/**
 * Lifecycle banner (spec 60 §Web client, Shell). Shows restart, shutdown and
 * connection notices, and carries Reconnect whenever no stream is live.
 * Reconnect is disabled while an attempt is in progress. An expected close
 * after `server_shutdown` is a notice, not an error.
 */
export function LifecycleBanner() {
  const session = useSession()
  const state = useSessionState()
  const showReconnect = state.conn !== 'live'
  if (!state.banner && !showReconnect) return null
  const tone = state.banner?.tone ?? 'accent'
  return (
    <div
      role={tone === 'alert' ? 'alert' : 'status'}
      aria-label="Lifecycle banner"
      className="panel flex flex-wrap items-center gap-3 px-2 py-1"
      style={{ borderColor: `var(--color-${tone})` }}
    >
      <span className={`tone-${tone}`} data-testid="banner-text">
        {state.banner?.text ?? 'No event stream.'}
      </span>
      {showReconnect && (
        <button type="button" className="btn" disabled={state.conn === 'connecting'} onClick={() => session.reconnect()}>
          Reconnect
        </button>
      )}
    </div>
  )
}
