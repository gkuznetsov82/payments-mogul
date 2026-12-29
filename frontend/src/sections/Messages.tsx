import { useMemo, useState } from 'react'
import { DetailPane } from '../components/DetailPane'
import { FilterBar } from '../components/FilterBar'
import { ScopeSelect } from '../components/ScopeSelect'
import { SelectList } from '../components/SelectList'
import type { ListItem } from '../components/SelectList'
import { matchRow, readFilters } from '../filters'
import type { FilterRow } from '../filters'
import { fmtCount } from '../format'
import { SCOPE_ALL, agentOptions } from '../scope'
import { useScope } from '../useScope'
import type { Option } from '../scope'
import { useSession, useSessionState } from '../session/context'
import { commandsEnabled } from '../session/session'
import type { Message, MessageEntry, Payload, Tone } from '../types'

// The agent selector is drawn here, not by the filter bar, to keep the order
// spec 60 §Web client, Sections gives it: vendors, then `MAL`, then Pops.
const OWN_SELECTORS = ['agent'] as const

function present(value: unknown): boolean {
  return value !== null && value !== undefined && value !== ''
}

function shown(value: unknown): string {
  return present(value) ? String(value) : '-'
}

/** The entity a message refers to: its `invoice_id`, else its
 *  `settlement_demand_id`; null when it carries neither (spec 60 View F). */
function correlationId(message: Message): string | null {
  if (present(message.invoice_id)) return String(message.invoice_id)
  if (present(message.settlement_demand_id)) return String(message.settlement_demand_id)
  return null
}

function rowTone(message: Message): Tone {
  if (message.read) return 'muted'
  if (message.severity === 'critical') return 'alert'
  if (message.severity === 'warning') return 'warning'
  return 'accent'
}

/** One compact row (spec 60 View F): severity, type, agent, correlated
 *  entity, when it arrived, id and body. The full record is in the detail
 *  pane. */
function rowText(entry: MessageEntry): string {
  const m = entry.message
  const parts = [
    shown(m.severity),
    shown(m.message_type),
    `agent=${shown(m.agent_id)}`,
    `entity=${correlationId(m) ?? '-'}`,
    `T${entry.tick}${present(m.simulation_date) ? ` [${String(m.simulation_date)}]` : ''}`,
  ]
  if (present(m.message_id)) parts.push(`id=${String(m.message_id)}`)
  if (present(m.body)) parts.push(String(m.body))
  return parts.join(' · ') + (m.read ? ' (read)' : '')
}

interface Row {
  entry: MessageEntry
  text: string
  /** What the filters of the view look at: the message payload, its visible
   *  line and the client-local read flag. */
  filter: FilterRow
}

/**
 * Messages: the operator attention queue (spec 60 View F; §Web client filters
 * and World layout, Messages). Informational and navigation only: mark read
 * is client-local, the filters only hide rows, and the ways out are in-app
 * links, of which the drill-through to Obligations is where the entity-bound
 * actions live. No payment or control action is offered here.
 */
export function Messages() {
  const session = useSession()
  const state = useSessionState()
  const scope = state.ui.scope
  // The message whose drill-through found no obligation, and why. A transient
  // note, shown only while that message stays selected. The reason is the one
  // of that attempt: it is not worked out again from a later state, which
  // would claim a look at retained history that was never made.
  const [drillMiss, setDrillMiss] = useState<{ id: number; why: string } | null>(null)

  const held = useMemo<Row[]>(
    () =>
      state.messages.map((entry) => {
        const text = rowText(entry)
        return { entry, text, filter: { event: null, data: entry.message, text, read: entry.message.read } }
      }),
    [state.messages],
  )
  const filterRows = useMemo(() => held.map((row) => row.filter), [held])

  // Spec 60 §Filter rules: options come from the snapshot and from the held
  // rows. The parties the snapshot names come first, in its order; an agent
  // only a held message names follows.
  const agentChoices = useMemo<Option[]>(() => {
    const options = agentOptions(state.snapshot)
    const known = new Set(options.map((option) => option.value))
    const extra = new Set<string>()
    for (const { message } of state.messages) {
      if (typeof message.agent_id === 'string' && message.agent_id && !known.has(message.agent_id)) extra.add(message.agent_id)
    }
    return [
      { value: SCOPE_ALL, label: 'All agents' },
      ...options,
      ...[...extra].sort().map((id) => ({ value: id, label: id })),
    ]
  }, [state.snapshot, state.messages])
  // A stored agent that neither source offers any more moves to `All agents`.
  const [agent] = useScope('messagesAgent', agentChoices, SCOPE_ALL)

  const filters = useMemo(() => {
    const read = readFilters(scope, 'messages')
    return { ...read, selectors: { ...read.selectors, agent } }
  }, [scope, agent])
  const filtered = useMemo(() => held.filter((row) => matchRow('messages', row.filter, filters)), [held, filters])
  const items = useMemo<ListItem<number>[]>(
    () => filtered.map((row) => ({ key: row.entry.id, text: row.text, tone: rowTone(row.entry.message) })),
    [filtered],
  )
  const unread = useMemo(() => state.messages.filter((entry) => !entry.message.read).length, [state.messages])

  // A selection the filters hide counts as no selection: the controls are
  // selection-scoped and must act on a row the operator can see. The stored
  // selection returns when the row is shown again (spec 60 §Selected-row detail).
  const selectedId = state.ui.selected.message
  const selected = selectedId === null ? undefined : filtered.find((row) => row.entry.id === selectedId)?.entry
  const correlated = selected ? correlationId(selected.message) : null

  const onSelect = (id: number) => {
    setDrillMiss(null)
    session.select('message', id)
  }
  // Spec 60 §Web client, Sections: an open obligation or a closed retained
  // one is a match; the session may have to read retained history first. On
  // a miss the page stays here and says so.
  const onDrill = async () => {
    if (!selected) return
    const id = selected.id
    setDrillMiss(null)
    if (await session.drillToObligation(id)) return
    // An obligation is looked for among the open rows of the snapshot and the
    // closed rows of retained history; the latter can only be read while the
    // stream is live. This is the state the session has just judged.
    const now = session.getState()
    let why = 'it is not open and retained history does not hold it'
    if (!commandsEnabled(now)) why = 'it is not open, and closed obligations are not read while no stream is live'
    else if (now.closed.status === 'failed') why = 'it is not open, and closed obligations could not be read'
    setDrillMiss({ id, why })
  }

  let title: string | null = null
  let record: Payload | undefined
  if (selected) {
    const m = selected.message
    title = [m.message_type, m.message_id].filter(present).map(String).join(' ') || 'message'
    // Every field of the message, with client-local `read`, plus the tick
    // the window rule files it under (spec 60 §Selected-row detail).
    record = { ...m, arrival_tick: selected.tick }
  }

  // Why the drill-through stayed here.
  const missText =
    selected && drillMiss?.id === selected.id
      ? `No obligation matches ${correlated ?? '(no correlation id)'}: ${drillMiss.why}.`
      : ''

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-3">
        <ScopeSelect
          label="Agent"
          value={agent}
          options={agentChoices}
          onChange={(value) => session.setFilter('messages', 'agent', value === SCOPE_ALL ? undefined : value)}
        />
        <FilterBar view="messages" rows={filterRows} label="Messages filters" omit={OWN_SELECTORS} />
        <span className="tone-muted" data-testid="messages-counts">
          {fmtCount(filtered.length)} shown · {fmtCount(unread)} unread · {fmtCount(state.messages.length)} held
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="btn"
          disabled={!selected}
          // An already-read message keeps the button focusable (aria-disabled,
          // not disabled): a native disabled button drops keyboard focus to
          // the page the moment Mark read succeeds.
          aria-disabled={!selected || selected.message.read}
          onClick={() => selected && !selected.message.read && session.markRead(selected.id)}
        >
          Mark read
        </button>
        <button type="button" className="btn" disabled={!selected || correlated === null} onClick={() => void onDrill()}>
          Open in Obligations
        </button>
        {missText ? (
          <span role="status" className="tone-warning" data-testid="messages-drill-note">
            {missText}
          </span>
        ) : null}
      </div>
      {/* Spec 60 §What the client holds: the window never drops an unread
          message; the line cap does, oldest first. */}
      <p className="tone-muted m-0 text-xs" data-testid="messages-window-note">
        Unread messages are kept until read; read messages leave with the history window (last{' '}
        {fmtCount(state.historyTicks)} ticks). The list holds at most {fmtCount(state.lineCap)} messages, oldest dropped
        first. Mark read stays in this browser. Payment actions are in Obligations.
      </p>
      <div className="grid min-h-0 flex-1 grid-rows-[minmax(8rem,3fr)_minmax(6rem,2fr)] gap-2">
        <SelectList
          label="Messages"
          items={items}
          selectedKey={selected ? selected.id : null}
          onSelect={onSelect}
          placeholder={state.messages.length ? '(no messages matching current filters)' : '(no messages)'}
        />
        {/* Spec 60 §In-app links, Detail panes: the invoice id is the same
            drill-through; party and product ids open the World view. */}
        <DetailPane label="Messages detail" title={title} record={record} links />
      </div>
    </div>
  )
}
