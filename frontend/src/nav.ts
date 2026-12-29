import type { SectionId } from './types'

/** Primary sections in key order: `1`–`7` (spec 60 §Web client, Shell). */
export const SECTIONS: readonly { id: SectionId; label: string }[] = [
  { id: 'world', label: 'World' },
  { id: 'pipeline', label: 'Pipeline' },
  { id: 'books', label: 'Books' },
  { id: 'accounts', label: 'Accounts' },
  { id: 'obligations', label: 'Obligations' },
  { id: 'messages', label: 'Messages' },
  { id: 'logs', label: 'Logs' },
]

/** Sub-tabs in order (spec 60 §Sub-tabs). The web World has three: the gates
 *  live on the selected product of Agents (spec 60 §World / Agents on the web
 *  client), so there is no Controls sub-tab. */
export const SUBTABS = {
  world: ['summary', 'agents', 'pops'],
  books: ['ledgers', 'movements'],
  accounts: ['balances', 'movements'],
} as const
