import { useMemo, useState } from 'react'
import { DetailPane } from '../components/DetailPane'
import { ScopeSelect } from '../components/ScopeSelect'
import { SelectList } from '../components/SelectList'
import type { ListItem } from '../components/SelectList'
import { fmtCount } from '../format'
import { SCOPE_ALL, agentOptions, resolveScope } from '../scope'
import { useScope } from '../useScope'
import type { Option } from '../scope'
import { useSession, useSessionState } from '../session/context'
import type { Message, MessageEntry, Payload, Tone } from '../types'

// The severity set is the contract itself (spec 52 §Message and action
// acknowledgement contract), not a world id.
const SEVERITY_OPTIONS: readonly Option[] = [
  { value: SCOPE_ALL, label: 'All' },
  { value: 'info', label: 'info' },
  { value: 'warning', label: 'warning' },
  { value: 'critical', label: 'critical' },
]

const SHOW_ALL = 'all'
const SHOW_UNREAD = 'unread'
const SHOW_OPTIONS: readonly Option[] = [
  { value: SHOW_ALL, label: 'All' },
  { value: SHOW_UNREAD, label: 'Unread' },
]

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

/**
 * Messages: the operator attention queue (spec 60 View F, criterion 12).
 * Informational and navigation only: mark read is client-local and the one
 * way out is the drill-through to Obligations, where the entity-bound
 * actions live. No payment or control action is offered here.
 */
export function Messages() {
  const session = useSession()
  const state = useSessionState()
  // The message whose drill-through found no open obligation. Shown only
  // while that message stays selected.
  const [drillMiss, setDrillMiss] = useState<number | null>(null)

  // Spec 60 §Scope selectors: agent options are the ids the snapshot carries.
  const agentChoices = useMemo<Option[]>(
    () => [{ value: SCOPE_ALL, label: 'All agents' }, ...agentOptions(state.snapshot)],
    [state.snapshot],
  )
  const severity = resolveScope(state.ui.scope.messagesSeverity, SEVERITY_OPTIONS, SCOPE_ALL)
  const [agent] = useScope('messagesAgent', agentChoices, SCOPE_ALL)
  const show = resolveScope(state.ui.scope.messagesRead, SHOW_OPTIONS, SHOW_ALL)

  const filtered = useMemo(
    () =>
      state.messages.filter(({ message }) => {
        if (severity !== SCOPE_ALL && message.severity !== severity) return false
        if (agent !== SCOPE_ALL && message.agent_id !== agent) return false
        if (show === SHOW_UNREAD && message.read) return false
        return true
      }),
    [state.messages, severity, agent, show],
  )
  const items = useMemo<ListItem<number>[]>(
    () => filtered.map((entry) => ({ key: entry.id, text: rowText(entry), tone: rowTone(entry.message) })),
    [filtered],
  )
  const unread = useMemo(() => state.messages.filter((entry) => !entry.message.read).length, [state.messages])

  // A selection the filters hide counts as no selection: the controls are
  // selection-scoped and must act on a row the operator can see.
  const selectedId = state.ui.selected.message
  const selected = selectedId === null ? undefined : filtered.find((entry) => entry.id === selectedId)
  const correlated = selected ? correlationId(selected.message) : null

  const onSelect = (id: number) => {
    setDrillMiss(null)
    session.select('message', id)
  }
  const onDrill = () => {
    if (!selected) return
    setDrillMiss(session.drillToObligation(selected.id) ? null : selected.id)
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

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-3">
        <ScopeSelect
          label="Severity"
          value={severity}
          options={SEVERITY_OPTIONS}
          onChange={(value) => session.setScope('messagesSeverity', value)}
        />
        <ScopeSelect
          label="Agent"
          value={agent}
          options={agentChoices}
          onChange={(value) => session.setScope('messagesAgent', value)}
        />
        <ScopeSelect
          label="Show"
          value={show}
          options={SHOW_OPTIONS}
          onChange={(value) => session.setScope('messagesRead', value)}
        />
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
        <button type="button" className="btn" disabled={!selected || correlated === null} onClick={onDrill}>
          Open in Obligations
        </button>
        {selected && drillMiss === selected.id ? (
          <span role="status" className="tone-warning" data-testid="messages-drill-note">
            No open obligation matches {correlated ?? '(no correlation id)'}. It may already be paid.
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
      <div className="grid min-h-0 flex-1 grid-rows-[minmax(0,3fr)_minmax(0,2fr)] gap-2">
        <SelectList
          label="Messages"
          items={items}
          selectedKey={selected ? selected.id : null}
          onSelect={onSelect}
          placeholder={state.messages.length ? '(no messages matching current filters)' : '(no messages)'}
        />
        <DetailPane label="Messages detail" title={title} record={record} />
      </div>
    </div>
  )
}
