import { useEffect, useRef } from 'react'
import { SubTabs } from '../components/SubTabs'
import { SUBTABS } from '../nav'
import { useSession, useSessionState } from '../session/context'
import type { FocusTarget, WorldTab } from '../types'
import { Agents } from './world/Agents'
import { Pops } from './world/Pops'
import { Summary } from './world/Summary'

const TAB_LABELS: Record<WorldTab, string> = {
  summary: 'Summary',
  agents: 'Agents',
  pops: 'Pops',
}

const TABS = SUBTABS.world.map((id) => ({ id, label: TAB_LABELS[id] }))

/** The sub-tabs an in-app link can land on (spec 60 §In-app links). */
const FOCUS_TARGETS: Partial<Record<WorldTab, FocusTarget>> = {
  agents: 'world-agents',
  pops: 'world-pops',
}

/**
 * World (spec 60 View A, §Section layout). On the web client the sub-tabs are
 * Summary, Agents and Pops: the gates live on the selected product of Agents
 * and there is no Controls sub-tab (spec 60 §World / Agents on the web
 * client). Only the active sub-tab is rendered. The active sub-tab and every
 * selector value live in the session store, so they survive leaving the
 * section and are cleared by a world reset.
 */
export function World() {
  const session = useSession()
  const active = useSessionState().ui.subtab.world
  const panel = useRef<HTMLDivElement | null>(null)
  // An in-app link to a party or a product moves keyboard focus to the pane
  // it opened. No dependency list: a link from Agents to Agents changes no
  // sub-tab, and the request is taken once.
  useEffect(() => {
    const target = FOCUS_TARGETS[active]
    if (target && session.consumeFocus(target)) panel.current?.focus()
  })
  return (
    <div className="flex flex-col gap-2">
      <SubTabs label="World sub-tabs" tabs={TABS} active={active} onChange={(tab) => session.setSubtab('world', tab)} />
      {/* Focusable so the keyboard can scroll a sub-tab taller than the page
          (spec 60 §Accessibility and operability constraints). */}
      <div ref={panel} role="tabpanel" aria-label={`World ${TAB_LABELS[active]}`} tabIndex={0} className="flex flex-col gap-2">
        {active === 'summary' && <Summary />}
        {active === 'agents' && <Agents />}
        {active === 'pops' && <Pops />}
      </div>
    </div>
  )
}
