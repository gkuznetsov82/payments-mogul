import { createContext, useContext, useSyncExternalStore } from 'react'
import type { SessionState } from '../types'
import type { Session } from './session'

export const SessionContext = createContext<Session | null>(null)

export function useSession(): Session {
  const session = useContext(SessionContext)
  if (!session) throw new Error('useSession needs a SessionContext provider')
  return session
}

/** The session state; the component re-renders when it changes. */
export function useSessionState(): SessionState {
  const session = useSession()
  return useSyncExternalStore(session.subscribe, session.getState, session.getState)
}
