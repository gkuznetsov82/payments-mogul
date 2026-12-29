import { useEffect, useMemo, useRef } from 'react'
import { DetailPane } from '../components/DetailPane'
import type { DetailSection } from '../components/DetailPane'
import { ScopeSelect } from '../components/ScopeSelect'
import { SelectList } from '../components/SelectList'
import type { ListItem } from '../components/SelectList'
import { fmtAmount, fmtCount } from '../format'
import { SCOPE_NONE, agentOptions, resolveScope } from '../scope'
import { useScope } from '../useScope'
import type { Option } from '../scope'
import { useSession, useSessionState } from '../session/context'
import { commandsEnabled } from '../session/session'
import type { ObligationAction } from '../session/session'
import type { Obligation, Payload, Tone } from '../types'

// Spec 60 View E: the role-side and queue switches. These are the contract's
// own tokens, not ids of a world.
const ROLE_OPTIONS: readonly Option[] = [
  { value: 'creditor', label: 'creditor' },
  { value: 'debtor', label: 'debtor' },
]
const QUEUE_OPTIONS: readonly Option[] = [
  { value: 'issued', label: 'issued' },
  { value: 'received', label: 'received' },
]

const ACTIONS: readonly { action: ObligationAction; label: string }[] = [
  { action: 'pay_now', label: 'Pay now' },
  { action: 'hold', label: 'Hold' },
  { action: 'release_hold', label: 'Release hold' },
]

// Lifecycle dates of spec 60 View E, in row order.
const DATE_FIELDS: readonly { key: string; label: string }[] = [
  { key: 'accrual_date', label: 'accrual' },
  { key: 'invoice_issue_date', label: 'issue' },
  { key: 'payment_due_date', label: 'due' },
]

const STATUS_TONE: Record<string, Tone> = {
  paid: 'ok',
  failed: 'alert',
  pending: 'warning',
  netted_internal: 'muted',
}

/**
 * Party rules of spec 60 §Web client, Sections (the TUI's rules): `issued` on
 * the creditor side and `received` on the debtor side keep every row of that
 * side; the other two queues drop rows where the agent is both parties.
 */
function inScope(o: Obligation, agent: string, role: string, queue: string): boolean {
  const isCreditor = o.creditor_agent_id === agent
  const isDebtor = o.debtor_agent_id === agent
  if (role === 'creditor') return isCreditor && (queue === 'issued' || !isDebtor)
  return isDebtor && (queue === 'received' || !isCreditor)
}

/** The latest settlement's status when one exists, else the invoice's own.
 *  An open obligation with neither has not been settled: it is pending. */
function statusOf(o: Obligation): string {
  const final = o.last_resolution?.final_status
  if (typeof final === 'string' && final) return final
  const own = o.settlement_status
  if (typeof own === 'string' && own) return own
  return 'pending'
}

function present(value: unknown): boolean {
  return value !== undefined && value !== null && value !== ''
}

/** Compact row text. A field the snapshot does not carry is left out. */
function rowText(o: Obligation, dp: number): string {
  const parts: string[] = [o.invoice_id]
  if (present(o.invoice_category)) parts.push(String(o.invoice_category))
  if (present(o.amount)) parts.push(fmtAmount(o.amount, dp, typeof o.currency === 'string' ? o.currency : undefined))
  const dates = DATE_FIELDS.filter((f) => present(o[f.key])).map((f) => `${f.label}=${String(o[f.key])}`)
  if (dates.length) parts.push(dates.join(' '))
  parts.push(statusOf(o))
  let text = parts.join(' · ')
  if (o.on_hold === true) text += ' (held)'
  if (o.payable === false) text += ' (non-payable)'
  return text
}

function compare(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0
}

/**
 * Obligations (spec 60 View E; handoff 93 criterion 11). Rows are the open
 * obligations of the snapshot's `obligations[]`; nothing here is accumulated
 * from events. Actions are bound to the selected invoice, never to a message.
 */
export function Obligations() {
  const session = useSession()
  const state = useSessionState()
  const snapshot = state.snapshot
  const dp = state.amountScaleDp

  const agents = useMemo(() => agentOptions(snapshot), [snapshot])
  const [agent] = useScope('obligationsAgent', agents, undefined)
  const role = resolveScope(state.ui.scope.obligationsRole, ROLE_OPTIONS, 'creditor')
  const queue = resolveScope(state.ui.scope.obligationsQueue, QUEUE_OPTIONS, 'issued')

  const all = snapshot?.obligations
  const rows = useMemo(() => {
    if (!Array.isArray(all) || agent === SCOPE_NONE) return []
    return all
      .filter((o) => typeof o.invoice_id === 'string' && inScope(o, agent, role, queue))
      .sort(
        (a, b) =>
          compare(String(a.invoice_issue_date ?? ''), String(b.invoice_issue_date ?? '')) ||
          compare(a.invoice_id, b.invoice_id),
      )
  }, [all, agent, role, queue])

  const items = useMemo<ListItem<string>[]>(
    () =>
      rows.map((o) => ({ key: o.invoice_id, text: rowText(o, dp), tone: STATUS_TONE[statusOf(o)] ?? 'text' })),
    [rows, dp],
  )

  // A selection outside the scoped list is no selection for the buttons and
  // the pane (spec 60 §Selected-row detail).
  const selectedId = state.ui.selected.obligation
  const selected = selectedId === null ? undefined : rows.find((o) => o.invoice_id === selectedId)

  // Spec 52 §Message and action acknowledgement contract: a non-payable
  // advisement exposes no payment action.
  const nonPayable = selected !== undefined && selected.payable === false
  const settled = selected !== undefined && statusOf(selected) === 'paid'
  // Spec 60 §Web client, Shell: obligation actions are disabled while no
  // stream is live.
  const live = commandsEnabled(state)
  const actionable = live && selected !== undefined && !nonPayable && !settled

  // Spec 60 §Web client, Sections: a successful drill-through from Messages
  // moves keyboard focus to this list. The request is taken once, so opening
  // the section by key or tab, or returning to it, never moves focus. There
  // is no dependency list: the request is looked for after every render, so
  // a drill-through to the row that is already selected is honoured too and
  // no request is left pending for a later visit. The list element is always
  // rendered, also when the scope shows no row.
  const listRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (session.consumeFocus('obligations')) listRef.current?.focus()
  })

  let record: Payload | null = null
  let sections: DetailSection[] | undefined
  if (selected) {
    record = Object.fromEntries(Object.entries(selected).filter(([key]) => key !== 'last_resolution'))
    if ('last_resolution' in selected) {
      sections = [{ heading: 'last_resolution', record: selected.last_resolution ?? null }]
    }
  }

  let hint: string
  if (!live) hint = 'No live stream: actions are disabled. Reconnect first.'
  else if (!selected) hint = 'Select an obligation to enable the actions.'
  else if (settled) hint = `${selected.invoice_id} is paid: no action remains.`
  else hint = `Actions apply to ${selected.invoice_id}.`

  let placeholder = '(no obligations matching current filters)'
  if (snapshot === null) placeholder = '(no snapshot yet)'
  else if (!Array.isArray(all)) placeholder = '(the snapshot carries no obligations[])'

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-3">
        <ScopeSelect
          label="Agent"
          value={agent}
          options={agents}
          disabled={agents.length === 0}
          onChange={(value) => session.setScope('obligationsAgent', value)}
        />
        <ScopeSelect
          label="Role"
          value={role}
          options={ROLE_OPTIONS}
          onChange={(value) => session.setScope('obligationsRole', value)}
        />
        <ScopeSelect
          label="Queue"
          value={queue}
          options={QUEUE_OPTIONS}
          onChange={(value) => session.setScope('obligationsQueue', value)}
        />
      </div>
      <div role="group" aria-label="Obligation actions" className="flex flex-wrap items-center gap-2">
        {nonPayable ? (
          <span className="tone-muted" data-testid="obligation-no-action">
            {selected.invoice_id} is a non-payable advisement: it has no payment action.
          </span>
        ) : (
          <>
            {ACTIONS.map(({ action, label }) => (
              <button
                key={action}
                type="button"
                className="btn"
                disabled={!actionable}
                onClick={() => {
                  if (selected && actionable) void session.obligationAction(action, selected.invoice_id)
                }}
              >
                {label}
              </button>
            ))}
            <span className="tone-muted" data-testid="obligation-action-hint">
              {hint}
            </span>
          </>
        )}
      </div>
      <p className="tone-muted m-0 text-xs" data-testid="obligations-note">
        Open obligations from the snapshot: {fmtCount(rows.length)} of {fmtCount(Array.isArray(all) ? all.length : 0)} in
        this scope. Paid items are not listed.
      </p>
      <div className="grid min-h-0 flex-1 grid-rows-[minmax(0,3fr)_minmax(0,2fr)] gap-2">
        <SelectList
          label="Obligations"
          items={items}
          selectedKey={selected ? selected.invoice_id : null}
          onSelect={(id) => session.select('obligation', id)}
          placeholder={placeholder}
          listRef={listRef}
        />
        <DetailPane
          label="Obligations detail"
          title={selected ? selected.invoice_id : null}
          record={record}
          sections={sections}
        />
      </div>
    </div>
  )
}
