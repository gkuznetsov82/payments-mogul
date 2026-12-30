import { useEffect, useMemo } from 'react'
import { LifecycleBanner } from './components/LifecycleBanner'
import { RunStrip } from './components/RunStrip'
import { Accounts } from './sections/Accounts'
import { Books } from './sections/Books'
import { Flows } from './sections/Flows'
import { Logs } from './sections/Logs'
import { Messages } from './sections/Messages'
import { Obligations } from './sections/Obligations'
import { Pipeline } from './sections/Pipeline'
import { World } from './sections/World'
import { SessionContext, useSession, useSessionState } from './session/context'
import { Session } from './session/session'
import { SECTIONS, SUBTABS } from './nav'

/** A place where a key is input: a selector, a filter box or tick box of a
 *  filter bar, any text field. The section and sub-tab keys are ignored there
 *  (spec 60 §Web client, Shell), so a digit is typed and Shift+Arrow extends
 *  the selection in the box. */
function isTextEntry(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  return target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable
}

function SectionNav() {
  const session = useSession()
  const state = useSessionState()
  return (
    <nav role="tablist" aria-label="Sections" className="flex flex-wrap gap-1">
      {SECTIONS.map((section, index) => (
        <button
          key={section.id}
          type="button"
          role="tab"
          aria-selected={state.ui.section === section.id}
          className="btn"
          onClick={() => session.setSection(section.id)}
        >
          <span className="tone-muted">{index + 1}</span> {section.label}
        </button>
      ))}
    </nav>
  )
}

/** Says why an in-app link did not navigate (spec 60 §In-app links): the id
 *  is not in the snapshot. The operator stays where they are. */
function LinkNotice() {
  const session = useSession()
  const text = useSessionState().linkNotice
  if (text === null) return null
  return (
    <div role="status" aria-label="Link notice" className="panel flex flex-wrap items-center gap-3 px-2 py-1">
      <span className="tone-warning" data-testid="link-notice">
        {text}
      </span>
      <button type="button" className="btn" onClick={() => session.dismissLinkNotice()}>
        Dismiss
      </button>
    </div>
  )
}

function ActiveSection() {
  const section = useSessionState().ui.section
  switch (section) {
    case 'world':
      return <World />
    case 'pipeline':
      return <Pipeline />
    case 'books':
      return <Books />
    case 'accounts':
      return <Accounts />
    case 'obligations':
      return <Obligations />
    case 'messages':
      return <Messages />
    case 'logs':
      return <Logs />
    case 'flows':
      return <Flows />
  }
}

function Shell() {
  const session = useSession()

  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      // Browser autofill dispatches key events that carry no `key`.
      if (typeof ev.key !== 'string') return
      if (ev.ctrlKey || ev.metaKey || ev.altKey || isTextEntry(ev.target)) return
      // `1`–`8` switch the primary sections; `8` is Flows (handoff 95).
      // Shift is not excluded: on layouts where the top-row digits are typed
      // with Shift (AZERTY) the browser reports the digit with shiftKey set.
      if (ev.key.length === 1 && ev.key >= '1' && ev.key <= String(SECTIONS.length)) {
        ev.preventDefault()
        session.setSection(SECTIONS[Number(ev.key) - 1].id)
        return
      }
      // Shift+Left / Shift+Right step the sub-tabs of the active section.
      if (ev.shiftKey && (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight')) {
        const ui = session.getState().ui
        if (ui.section !== 'world' && ui.section !== 'books' && ui.section !== 'accounts') return
        const tabs: readonly string[] = SUBTABS[ui.section]
        const index = tabs.indexOf(ui.subtab[ui.section])
        const next = tabs[(index + (ev.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length]
        ev.preventDefault()
        session.setSubtab(ui.section, next as never)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [session])

  // Tab order: run strip, lifecycle banner, section switcher, the link notice
  // when there is one, section content.
  return (
    <div className="flex h-full flex-col gap-2 p-2">
      <RunStrip />
      <LifecycleBanner />
      <SectionNav />
      <LinkNotice />
      {/* The padding keeps the focus ring of a control at the edge of the
          section inside the scroll area, where it is not clipped. */}
      <main className="min-h-0 flex-1 overflow-auto p-1" aria-label="Section content">
        <ActiveSection />
      </main>
      <footer className="tone-muted text-xs">
        Keys: 1–8 sections · Shift+←/→ sub-tabs · ↑/↓ move the selected row in a focused list · Tab moves between controls ·
        Enter opens a focused link · 1–8 and Shift+←/→ are off while a selector or a filter box has focus
      </footer>
    </div>
  )
}

interface Props {
  /** Tests pass a session built on mocked `fetch` and `EventSource`. */
  session?: Session
}

export default function App({ session: provided }: Props) {
  const session = useMemo(() => provided ?? new Session(), [provided])

  useEffect(() => {
    session.start()
    return () => session.stop()
  }, [session])

  return (
    <SessionContext.Provider value={session}>
      <Shell />
    </SessionContext.Provider>
  )
}
