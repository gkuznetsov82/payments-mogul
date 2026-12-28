import { SubTabs } from '../components/SubTabs'
import { SUBTABS } from '../nav'
import { useSession, useSessionState } from '../session/context'
import type { WorldTab } from '../types'
import { Agents } from './world/Agents'
import { Controls } from './world/Controls'
import { Pops } from './world/Pops'
import { Summary } from './world/Summary'

const TAB_LABELS: Record<WorldTab, string> = {
  summary: 'Summary',
  agents: 'Agents',
  pops: 'Pops',
  controls: 'Controls',
}

const TABS = SUBTABS.world.map((id) => ({ id, label: TAB_LABELS[id] }))

/**
 * World (spec 60 View A, §Section layout). Four sub-tabs in the order of
 * §Sub-tabs; only the active one is rendered. The active sub-tab and every
 * selector value live in the session store, so they survive leaving the
 * section and are cleared by a world reset.
 */
export function World() {
  const session = useSession()
  const active = useSessionState().ui.subtab.world
  return (
    <div className="flex flex-col gap-2">
      <SubTabs label="World sub-tabs" tabs={TABS} active={active} onChange={(tab) => session.setSubtab('world', tab)} />
      {/* Focusable so the keyboard can scroll a sub-tab taller than the page
          (spec 60 §Accessibility and operability constraints). */}
      <div role="tabpanel" aria-label={`World ${TAB_LABELS[active]}`} tabIndex={0} className="flex flex-col gap-2">
        {active === 'summary' && <Summary />}
        {active === 'agents' && <Agents />}
        {active === 'pops' && <Pops />}
        {active === 'controls' && <Controls />}
      </div>
    </div>
  )
}
