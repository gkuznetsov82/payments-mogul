import { useEffect } from 'react'
import { resolveScope } from '../../scope'
import type { Option } from '../../scope'
import { useSession, useSessionState } from '../../session/context'

/**
 * One scope selector kept in the session store (spec 60 §Scope selectors).
 * The shown value is the stored choice while the snapshot still offers it,
 * otherwise the default. A stored choice the snapshot no longer offers is
 * cleared, so the selector stays on its default when the id comes back: a
 * gate target is never re-selected without the operator.
 */
export function useScope(
  key: string,
  options: readonly Option[],
  fallback: string | undefined,
): [string, (value: string) => void] {
  const session = useSession()
  const state = useSessionState()
  const chosen = state.ui.scope[key]
  const value = resolveScope(chosen, options, fallback)
  // Without a snapshot there are no options to judge the choice against.
  const stale = state.snapshot !== null && chosen !== undefined && chosen !== value
  useEffect(() => {
    if (stale) session.setScope(key, undefined)
  }, [stale, session, key])
  return [value, (next) => session.setScope(key, next)]
}
