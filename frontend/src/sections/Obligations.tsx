import { useEffect, useMemo, useRef } from 'react'
import { DetailPane } from '../components/DetailPane'
import type { DetailSection } from '../components/DetailPane'
import { FilterBar } from '../components/FilterBar'
import { ScopeSelect } from '../components/ScopeSelect'
import { SelectList } from '../components/SelectList'
import type { ListItem } from '../components/SelectList'
import { matchRow, readFilters } from '../filters'
import type { FilterRow } from '../filters'
import { fmtAmount, fmtCount } from '../format'
import { SCOPE_NONE, agentOptions, resolveScope } from '../scope'
import { useScope } from '../useScope'
import type { Option } from '../scope'
import { useSession, useSessionState } from '../session/context'
import { closedObligations, commandsEnabled, obligationStatus } from '../session/session'
import type { ObligationAction, ObligationStatus } from '../session/session'
import type { ClosedObligations, Obligation, Payload, Tone } from '../types'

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

// Spec 60 §Web client filters and World layout, Obligations: the status
// switch. `Open` is the default.
const STATUS_OPTIONS: readonly { value: ObligationStatus; label: string }[] = [
  { value: 'open', label: 'Open' },
  { value: 'closed', label: 'Closed' },
  { value: 'all', label: 'All' },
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

/** One list row: an open obligation of the snapshot, or a closed one that
 *  retained history holds. */
interface Row {
  o: Obligation
  closed: boolean
  text: string
  tone: Tone
  /** What the filters of the view look at. */
  filter: FilterRow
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
 *  An open obligation with neither has not been settled: it is pending. A
 *  closed one with neither states none. */
function statusOf(o: Obligation, closed: boolean): string | null {
  const final = o.last_resolution?.final_status
  if (typeof final === 'string' && final) return final
  const own = o.settlement_status
  if (typeof own === 'string' && own) return own
  return closed ? null : 'pending'
}

function present(value: unknown): boolean {
  return value !== undefined && value !== null && value !== ''
}

/** Compact row text. The second column says `open` or `closed`, so the two
 *  can be told apart under `All`. A field the row does not carry is left out. */
function rowText(o: Obligation, closed: boolean, dp: number): string {
  const parts: string[] = [o.invoice_id, closed ? 'closed' : 'open']
  if (present(o.invoice_category)) parts.push(String(o.invoice_category))
  if (present(o.amount)) parts.push(fmtAmount(o.amount, dp, typeof o.currency === 'string' ? o.currency : undefined))
  const dates = DATE_FIELDS.filter((f) => present(o[f.key])).map((f) => `${f.label}=${String(o[f.key])}`)
  if (dates.length) parts.push(dates.join(' '))
  const status = statusOf(o, closed)
  if (status !== null) parts.push(status)
  let text = parts.join(' · ')
  // A closed row is not held.
  if (!closed && o.on_hold === true) text += ' (held)'
  if (o.payable === false) text += ' (non-payable)'
  return text
}

function toRow(o: Obligation, closed: boolean, dp: number): Row {
  const text = rowText(o, closed, dp)
  const status = statusOf(o, closed)
  const tone = status === null ? 'muted' : (STATUS_TONE[status] ?? 'text')
  return { o, closed, text, tone, filter: { event: null, data: o, text, closed } }
}

function compare(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0
}

/** What the view says about the closed rows while `Closed` or `All` is
 *  selected: where they come from, how far back, and how current they are. */
function closedNote(closed: ClosedObligations, live: boolean): string {
  const parts: string[] = []
  if (!live) {
    parts.push(
      closed.status === 'none'
        ? 'No live stream: closed obligations have not been read. Reconnect to read them.'
        : 'No live stream: closed obligations are not read again until Reconnect. The closed rows are as last read.',
    )
  } else if (closed.status === 'loading') {
    parts.push('Reading closed obligations from retained history…')
  }
  if (closed.retainedFromTick !== null) {
    // The rule is the invoice event's tick, not the tick of the close: a paid
    // resolution with no retained invoice event makes no row (spec 60
    // Obligations).
    parts.push(
      `Closed obligations are read from retained history, which starts at tick ${fmtCount(closed.retainedFromTick)}. ` +
        'A closed obligation is shown while its invoice event is retained; ' +
        'one invoiced before that tick is not shown, even if it closed later.',
    )
  } else if (closed.status === 'ok') {
    parts.push('Closed obligations are read from retained history, which holds no event yet.')
  }
  return parts.join(' ')
}

/**
 * Obligations (spec 60 View E; §Web client filters and World layout,
 * Obligations). Open rows are the snapshot's `obligations[]`; closed rows are
 * what the session read from retained history. Nothing here is accumulated
 * from events, and a filter only hides rows. Actions are bound to the selected
 * open invoice, never to a message and never to a closed row.
 */
export function Obligations() {
  const session = useSession()
  const state = useSessionState()
  const snapshot = state.snapshot
  const closedState = state.closed
  const scope = state.ui.scope
  const dp = state.amountScaleDp

  const agents = useMemo(() => agentOptions(snapshot), [snapshot])
  const [agent] = useScope('obligationsAgent', agents, undefined)
  const role = resolveScope(scope.obligationsRole, ROLE_OPTIONS, 'creditor')
  const queue = resolveScope(scope.obligationsQueue, QUEUE_OPTIONS, 'issued')
  const status = obligationStatus(state)

  const open = snapshot?.obligations
  const closed = useMemo(() => closedObligations({ closed: closedState, snapshot }), [closedState, snapshot])

  // The status switch and the party rules, which apply to open and closed
  // rows alike. The further filters then hide rows of this list.
  const scoped = useMemo(() => {
    if (agent === SCOPE_NONE) return []
    const out: Row[] = []
    const add = (list: readonly Obligation[], isClosed: boolean) => {
      for (const o of list) {
        if (typeof o.invoice_id === 'string' && inScope(o, agent, role, queue)) out.push(toRow(o, isClosed, dp))
      }
    }
    if (status !== 'closed' && Array.isArray(open)) add(open, false)
    if (status !== 'open') add(closed, true)
    return out.sort(
      (a, b) =>
        compare(String(a.o.invoice_issue_date ?? ''), String(b.o.invoice_issue_date ?? '')) ||
        compare(a.o.invoice_id, b.o.invoice_id),
    )
  }, [open, closed, status, agent, role, queue, dp])

  const filters = useMemo(() => readFilters(scope, 'obligations'), [scope])
  // Spec 60 Obligations: `overdue` compares with the snapshot's date.
  const simulationDate = typeof snapshot?.simulation_date === 'string' ? snapshot.simulation_date : undefined
  const rows = useMemo(
    () => (filters.active ? scoped.filter((r) => matchRow('obligations', r.filter, filters, { simulationDate })) : scoped),
    [scoped, filters, simulationDate],
  )
  const filterRows = useMemo(() => scoped.map((r) => r.filter), [scoped])
  const items = useMemo<ListItem<string>[]>(
    () => rows.map((r) => ({ key: r.o.invoice_id, text: r.text, tone: r.tone })),
    [rows],
  )

  // A selection outside the shown list is no selection for the buttons and
  // the pane; it returns when the row is shown again (spec 60 §Selected-row
  // detail).
  const selectedId = state.ui.selected.obligation
  const selectedRow = selectedId === null ? undefined : rows.find((r) => r.o.invoice_id === selectedId)
  const selected = selectedRow?.o
  const selectedClosed = selectedRow?.closed === true

  // Spec 52 §Message and action acknowledgement contract: a non-payable
  // advisement exposes no payment action.
  const nonPayable = selected !== undefined && !selectedClosed && selected.payable === false
  const settled = selectedRow !== undefined && statusOf(selectedRow.o, selectedRow.closed) === 'paid'
  // Spec 60 §Web client, Shell: obligation actions are disabled while no
  // stream is live. Spec 60 Obligations: they stay disabled on a closed row.
  const live = commandsEnabled(state)
  const actionable = live && selected !== undefined && !selectedClosed && !nonPayable && !settled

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
  if (selected && selectedClosed) hint = `${selected.invoice_id} is closed: a closed obligation has no payment action.`
  else if (!live) hint = 'No live stream: actions are disabled. Reconnect first.'
  else if (!selected) hint = 'Select an obligation to enable the actions.'
  else if (settled) hint = `${selected.invoice_id} is paid: no action remains.`
  else hint = `Actions apply to ${selected.invoice_id}.`

  let placeholder = '(no obligations matching current filters)'
  if (snapshot === null) placeholder = '(no snapshot yet)'
  else if (status === 'open' && !Array.isArray(open)) placeholder = '(the snapshot carries no obligations[])'

  // Said only while closed rows are asked for.
  const closedText = status === 'open' ? '' : closedNote(closedState, live)
  const openShown = rows.reduce((n, r) => (r.closed ? n : n + 1), 0)
  const openTotal = Array.isArray(open) ? open.length : 0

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
        <ScopeSelect
          label="Status"
          value={status}
          options={STATUS_OPTIONS}
          // Selecting Closed or All makes the session read the closed
          // obligations again; that read is the only request a filter causes.
          onChange={(value) => {
            const next = STATUS_OPTIONS.find((option) => option.value === value)
            if (next) session.setObligationStatus(next.value)
          }}
        />
      </div>
      <FilterBar view="obligations" rows={filterRows} label="Obligations filters" />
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
        {status === 'closed'
          ? 'Open obligations are not listed.'
          : `Open obligations from the snapshot: ${fmtCount(openShown)} of ${fmtCount(openTotal)} shown.`}{' '}
        {status === 'open'
          ? 'Closed obligations are not listed.'
          : `Closed obligations from retained history: ${fmtCount(rows.length - openShown)} of ${fmtCount(closed.length)} shown.`}
        {filters.active ? ' Filters hide rows; no total is affected.' : ''}
      </p>
      {closedText && (
        <p className="tone-muted m-0 text-xs" data-testid="obligations-closed-note">
          {closedText}
        </p>
      )}
      {/* Spec 60 Obligations: a failed read leaves the open rows visible and
          the view says that closed obligations could not be read. */}
      {closedState.status === 'failed' && (
        <p role="status" className="tone-warning m-0 text-xs" data-testid="obligations-closed-error">
          Closed obligations could not be read: {closedState.error ?? 'unknown reason'}. Open obligations still come from
          the snapshot{closedState.records.length ? '; closed rows are as last read' : ''}.
        </p>
      )}
      <div className="grid min-h-0 flex-1 grid-rows-[minmax(8rem,3fr)_minmax(6rem,2fr)] gap-2">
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
          notice={selectedClosed ? 'closed obligation, as retained history holds it' : undefined}
          links
        />
      </div>
    </div>
  )
}
