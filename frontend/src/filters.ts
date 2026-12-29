// Client-side filters of the web client (spec 60 §Web client filters and
// World layout, Filter rules). A filter hides rows. It never drops them from
// the session and never touches a snapshot total. Options are built from the
// rows a view holds and from the snapshot; no world id is written here. The
// field names below are payload contract tokens of spec 52.

import { SECTION_EVENTS } from './format'
import { SCOPE_ALL, agentOptions, productIds } from './scope'
import type { Option } from './scope'
import type { Payload, Snapshot } from './types'

export type FilterView = 'books' | 'accounts' | 'pipeline' | 'logs' | 'obligations' | 'messages'

/** What a filter looks at: one list row of any view. */
export interface FilterRow {
  /** Event name; null for a client notice or a row that is not an event. */
  event: string | null
  data: Payload | null
  /** The row's visible line. */
  text: string
  /** Obligations: the row is a closed obligation read from history. */
  closed?: boolean
  /** Messages: the client-local read flag. */
  read?: boolean
}

export interface FilterContext {
  /** Snapshot `simulation_date`, for the Obligations due filter. */
  simulationDate?: string
}

interface SelectorDef {
  key: string
  label: string
  /** A row matches when one of these payload fields equals the value. */
  fields?: readonly string[]
  /** Fixed values (contract tokens), in display order. */
  values?: readonly { value: string; label: string }[]
  /** Replaces the field rule. */
  match?: (row: FilterRow, value: string, ctx: FilterContext) => boolean
  /** Options also offered from the snapshot. */
  fromSnapshot?: 'products' | 'agents'
  /** Options also offered from the event names of the held rows. */
  fromEvents?: boolean
  /** Scope key kept from handoff 93 (Messages), in place of the derived key. */
  scopeKey?: string
}

interface ViewDef {
  selectors: readonly SelectorDef[]
  /** Payload ids the text box also searches. `*_id` means every top-level id. */
  textFields: readonly string[]
}

export const CLIENT_NOTICE = 'client notice'

const PIPELINE_EVENTS = SECTION_EVENTS.pipeline
const CATEGORY_VALUES = [
  { value: 'fee', label: 'fee' },
  { value: 'settlement_demand', label: 'settlement_demand' },
] as const

function str(value: unknown): string | null {
  if (typeof value === 'string') return value === '' ? null : value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return null
}

export const FILTER_VIEWS: Record<FilterView, ViewDef> = {
  books: {
    selectors: [
      { key: 'product', label: 'Product', fields: ['product_id'], fromSnapshot: 'products' },
      { key: 'ledger', label: 'Ledger', fields: ['source_ledger_ref', 'destination_ledger_ref'] },
      { key: 'counterparty', label: 'Counterparty', fields: ['creditor_agent_id', 'debtor_agent_id'] },
      {
        key: 'category',
        label: 'Category',
        values: [{ value: 'posting', label: 'posting' }, ...CATEGORY_VALUES],
        match: (row, value) =>
          value === 'posting'
            ? row.event === 'posting_entry_event'
            : row.event === 'settlement_resolution_event' && row.data?.invoice_category === value,
      },
      { key: 'status', label: 'Status', fields: ['status', 'final_status'] },
    ],
    textFields: [
      'posting_id',
      'trigger_id',
      'source_ledger_ref',
      'destination_ledger_ref',
      'source_ledger_path',
      'destination_ledger_path',
      'invoice_id',
      'fee_id',
      'settlement_demand_id',
    ],
  },
  accounts: {
    selectors: [
      {
        key: 'product',
        label: 'Product',
        fields: ['product_id', 'source_product_id', 'destination_product_id'],
        fromSnapshot: 'products',
      },
      { key: 'container', label: 'Container', fields: ['source_container_ref', 'destination_container_ref'] },
      { key: 'counterparty', label: 'Counterparty', fields: ['source_agent_id', 'destination_agent_id'] },
      { key: 'holder', label: 'Holder', fields: ['pop_id', 'source_holder_id', 'destination_holder_id'] },
      { key: 'claim', label: 'Claim', fields: ['source_claim_ref', 'destination_claim_ref'] },
      { key: 'status', label: 'Status', fields: ['status'] },
    ],
    textFields: [
      'transfer_id',
      'source_container_ref',
      'destination_container_ref',
      'source_container_path',
      'destination_container_path',
      'source_claim_ref',
      'destination_claim_ref',
      'reason_code',
      'backing_of_transfer_id',
    ],
  },
  pipeline: {
    selectors: [
      { key: 'product', label: 'Product', fields: ['product_id', 'destination_product_id'], fromSnapshot: 'products' },
      {
        key: 'counterparty',
        label: 'Counterparty',
        fields: [
          'creditor_agent_id',
          'debtor_agent_id',
          'beneficiary_agent_id',
          'payer_agent_id',
          'destination_vendor_id',
          'instrument_vendor_id',
          'instrument_product_id',
          'pop_id',
        ],
      },
      {
        key: 'kind',
        label: 'Kind',
        values: PIPELINE_EVENTS.map((name) => ({ value: name, label: name })),
        match: (row, value) => row.event === value,
      },
      { key: 'rootKind', label: 'Root kind', fields: ['root_kind'] },
      { key: 'messageKind', label: 'Message kind', fields: ['message_kind'] },
      {
        key: 'category',
        label: 'Category',
        values: CATEGORY_VALUES,
        // An intent has no category and is hidden while one is chosen.
        match: (row, value) => {
          if (row.event === 'transaction_intent_event') return false
          if (value === 'fee' && row.event === 'fee_accrual_event') return true
          if (value === 'settlement_demand' && row.event === 'settlement_demand_event') return true
          const invoiceOrDemand = row.event === 'invoice_transaction_event' || row.event === 'settlement_demand_event'
          return invoiceOrDemand && row.data?.invoice_category === value
        },
      },
      { key: 'status', label: 'Status', fields: ['status'] },
      { key: 'root', label: 'Root intent', fields: ['root_intent_id'] },
    ],
    textFields: ['intent_id', 'root_intent_id', 'fee_id', 'invoice_id', 'settlement_demand_id', 'trigger_id', 'reason_code'],
  },
  logs: {
    selectors: [
      {
        key: 'event',
        label: 'Event',
        values: [...SECTION_EVENTS.logs.map((name) => ({ value: name, label: name })), { value: CLIENT_NOTICE, label: CLIENT_NOTICE }],
        // The Logs list also holds lifecycle events and events this client
        // does not know: a held name outside the window list is offered too.
        fromEvents: true,
        // A client notice is a line with no stream payload.
        match: (row, value) => (value === CLIENT_NOTICE ? row.event === null : row.event === value),
      },
    ],
    textFields: ['*_id'],
  },
  obligations: {
    selectors: [
      { key: 'category', label: 'Category', values: CATEGORY_VALUES, fields: ['invoice_category'] },
      {
        key: 'hold',
        label: 'Hold',
        values: [
          { value: 'held', label: 'held' },
          { value: 'not_held', label: 'not held' },
        ],
        // A closed row is not held.
        match: (row, value) => (!row.closed && row.data?.on_hold === true) === (value === 'held'),
      },
      {
        key: 'due',
        label: 'Due',
        values: [
          { value: 'overdue', label: 'overdue' },
          { value: 'not_overdue', label: 'not overdue' },
        ],
        match: (row, value, ctx) => isOverdue(row.data, ctx.simulationDate) === (value === 'overdue'),
      },
    ],
    textFields: ['invoice_id', 'fee_id', 'settlement_demand_id'],
  },
  messages: {
    selectors: [
      {
        key: 'severity',
        label: 'Severity',
        scopeKey: 'messagesSeverity',
        fields: ['severity'],
        values: [
          { value: 'info', label: 'info' },
          { value: 'warning', label: 'warning' },
          { value: 'critical', label: 'critical' },
        ],
      },
      { key: 'agent', label: 'Agent', scopeKey: 'messagesAgent', fields: ['agent_id'], fromSnapshot: 'agents' },
      {
        key: 'show',
        label: 'Show',
        scopeKey: 'messagesRead',
        values: [{ value: 'unread', label: 'unread' }],
        // Only `unread` hides a row; any other stored value shows every message.
        match: (row, value) => value !== 'unread' || row.read !== true,
      },
      { key: 'type', label: 'Message type', fields: ['message_type'] },
      {
        key: 'correlation',
        label: 'Correlation',
        values: [
          { value: 'with', label: 'with invoice or demand' },
          { value: 'without', label: 'without correlation' },
        ],
        match: (row, value) => (str(row.data?.invoice_id) !== null || str(row.data?.settlement_demand_id) !== null) === (value === 'with'),
      },
    ],
    textFields: ['message_type', 'body', 'invoice_id', 'settlement_demand_id', 'message_id'],
  },
}

/** `payment_due_date` earlier than the snapshot date. No due date is not overdue. */
export function isOverdue(data: Payload | null, simulationDate: string | undefined): boolean {
  const due = str(data?.payment_due_date)
  return due !== null && Boolean(simulationDate) && due < String(simulationDate)
}

/** The scope key that stores one filter value of a view. */
export function filterKey(view: FilterView, key: string): string {
  const def = FILTER_VIEWS[view].selectors.find((s) => s.key === key)
  return def?.scopeKey ?? `f:${view}:${key}`
}

/** Every scope key of a view's filters: what Clear filters resets. */
export function filterKeys(view: FilterView): string[] {
  return [...FILTER_VIEWS[view].selectors.map((s) => filterKey(view, s.key)), filterKey(view, 'text'), filterKey(view, 'tickFrom'), filterKey(view, 'tickTo')]
}

export interface FilterValues {
  selectors: Record<string, string>
  text: string
  tickFrom: number | null
  tickTo: number | null
  /** True when at least one filter is not at its default. */
  active: boolean
}

/**
 * One tick bound. A tick is a non-negative integer, so only digits make a
 * bound. Anything else (empty, a sign, a fraction, an exponent) is no bound
 * on that side: the filter bar stores no such value and shows none.
 */
function bound(raw: string | undefined): number | null {
  if (raw === undefined || !/^\d+$/.test(raw)) return null
  return Number(raw)
}

/** Whether a tick box may hold this input: empty, or digits only. */
export function isTickInput(raw: string): boolean {
  return raw === '' || /^\d+$/.test(raw)
}

export function readFilters(scope: Record<string, string | undefined>, view: FilterView): FilterValues {
  const selectors: Record<string, string> = {}
  let active = false
  for (const def of FILTER_VIEWS[view].selectors) {
    const value = scope[filterKey(view, def.key)]
    selectors[def.key] = value === undefined || value === '' ? SCOPE_ALL : value
    if (selectors[def.key] !== SCOPE_ALL) active = true
  }
  const text = scope[filterKey(view, 'text')] ?? ''
  const tickFrom = bound(scope[filterKey(view, 'tickFrom')])
  const tickTo = bound(scope[filterKey(view, 'tickTo')])
  if (text !== '' || tickFrom !== null || tickTo !== null) active = true
  return { selectors, text, tickFrom, tickTo, active }
}

function fieldValues(row: FilterRow, fields: readonly string[]): string[] {
  const out: string[] = []
  for (const field of fields) {
    const value = str(row.data?.[field])
    if (value !== null) out.push(value)
  }
  return out
}

// The lower-cased search text of a row, kept per row object: a held line is
// never changed in place, and a list of 2000 lines is matched again on every
// key typed in the text box (spec 60 §Display rules, bounded work).
const SEARCH_TEXT: Record<FilterView, WeakMap<FilterRow, string>> = {
  books: new WeakMap(),
  accounts: new WeakMap(),
  pipeline: new WeakMap(),
  logs: new WeakMap(),
  obligations: new WeakMap(),
  messages: new WeakMap(),
}

function searchText(view: FilterView, row: FilterRow): string {
  const cache = SEARCH_TEXT[view]
  let text = cache.get(row)
  if (text === undefined) {
    text = buildSearchText(view, row)
    cache.set(row, text)
  }
  return text
}

function buildSearchText(view: FilterView, row: FilterRow): string {
  const parts = [row.text]
  const data = row.data
  if (data) {
    for (const field of FILTER_VIEWS[view].textFields) {
      if (field === '*_id') {
        for (const key of Object.keys(data)) {
          if (key.endsWith('_id') || key === 'id') {
            const value = str(data[key])
            if (value !== null) parts.push(value)
          }
        }
      } else {
        const value = str(data[field])
        if (value !== null) parts.push(value)
      }
    }
  }
  return parts.join('\n').toLowerCase()
}

/** Whether one row passes every filter of its view. */
export function matchRow(view: FilterView, row: FilterRow, values: FilterValues, ctx: FilterContext = {}): boolean {
  for (const def of FILTER_VIEWS[view].selectors) {
    const value = values.selectors[def.key]
    if (value === undefined || value === SCOPE_ALL) continue
    // A row that carries none of the named fields is hidden.
    const ok = def.match ? def.match(row, value, ctx) : fieldValues(row, def.fields ?? []).includes(value)
    if (!ok) return false
  }
  if (values.tickFrom !== null || values.tickTo !== null) {
    // A row with no `tick_id` is hidden when either bound is set.
    const tick = row.data?.tick_id
    if (typeof tick !== 'number' || !Number.isInteger(tick)) return false
    if (values.tickFrom !== null && tick < values.tickFrom) return false
    if (values.tickTo !== null && tick > values.tickTo) return false
  }
  if (values.text !== '' && !searchText(view, row).includes(values.text.toLowerCase())) return false
  return true
}

/** What the snapshot and the held rows offer for each selector, sorted,
 *  without the fixed values. */
export type HeldValues = Record<string, readonly string[]>

/**
 * The values each selector can offer beyond its fixed ones: the ids the
 * snapshot carries and what the named fields of the held rows carry, sorted.
 * This is the one step that walks every held row, so a caller that renders
 * often keeps the result until the rows or the snapshot change.
 */
export function heldFilterValues(view: FilterView, rows: readonly FilterRow[], snapshot: Snapshot | null): HeldValues {
  const out: HeldValues = {}
  for (const def of FILTER_VIEWS[view].selectors) {
    const found = new Set<string>()
    if (def.fromSnapshot === 'products') for (const id of productIds(snapshot)) found.add(id)
    const fields = def.fields ?? []
    if (fields.length || def.fromEvents) {
      for (const row of rows) {
        for (const field of fields) {
          const value = str(row.data?.[field])
          if (value !== null) found.add(value)
        }
        if (def.fromEvents && row.event) found.add(row.event)
      }
    }
    for (const option of def.values ?? []) found.delete(option.value)
    // An agent selector lists vendors, then `MAL`, then Pops, as the snapshot
    // names them (spec 60 §Web client, Sections); an id only a held row
    // carries follows, sorted.
    const agents = def.fromSnapshot === 'agents' ? agentOptions(snapshot).map((option) => option.value) : []
    for (const id of agents) found.delete(id)
    out[def.key] = [...agents, ...[...found].sort()]
  }
  return out
}

/** The options of one selector: `All`, the fixed values, then the held ones.
 *  A value set by a link that no held row carries is still an option, so the
 *  control never misstates the filter (spec 60 §Filter rules). */
function selectorOptions(def: SelectorDef, held: readonly string[], current: string | undefined): Option[] {
  const fixed = def.values ?? []
  let values = held
  if (
    current !== undefined &&
    current !== SCOPE_ALL &&
    !fixed.some((option) => option.value === current) &&
    !held.includes(current)
  ) {
    // In its sorted place, except after the snapshot order of an agent list.
    values = def.fromSnapshot === 'agents' ? [...held, current] : [...held, current].sort()
  }
  return [
    { value: SCOPE_ALL, label: def.key === 'agent' ? 'All agents' : 'All' },
    ...fixed.map((option) => ({ value: option.value, label: option.label })),
    ...values.map((value) => ({ value, label: value })),
  ]
}

/**
 * The options of each selector: `All` first, then the fixed values in their
 * order, then what the snapshot and the held rows carry, sorted. `held` is
 * the result of `heldFilterValues` when the caller has kept it.
 */
export function filterOptions(
  view: FilterView,
  rows: readonly FilterRow[],
  snapshot: Snapshot | null,
  values: FilterValues,
  held: HeldValues = heldFilterValues(view, rows, snapshot),
): Record<string, Option[]> {
  const out: Record<string, Option[]> = {}
  for (const def of FILTER_VIEWS[view].selectors) {
    out[def.key] = selectorOptions(def, held[def.key] ?? [], values.selectors[def.key])
  }
  return out
}

/** The options of one selector of a view, from the values `heldFilterValues`
 *  gave for it; see `filterOptions`. */
export function filterOptionsFor(view: FilterView, key: string, held: readonly string[], current: string | undefined): Option[] {
  const def = FILTER_VIEWS[view].selectors.find((s) => s.key === key)
  return def ? selectorOptions(def, held, current) : [{ value: SCOPE_ALL, label: 'All' }]
}

/** Selector definitions of a view, in display order. */
export function filterSelectors(view: FilterView): readonly { key: string; label: string }[] {
  return FILTER_VIEWS[view].selectors.map((s) => ({ key: s.key, label: s.label }))
}

// ---------------------------------------------------------------- in-app links

export type LinkKind = 'party' | 'product' | 'invoice' | 'any'

/**
 * Whether a detail-pane field names a party, a product or an invoice (spec 60
 * §In-app links, Detail panes). Decided by the field name alone. A holder id
 * may be a Pop or an instrument, so it resolves either way.
 */
export function linkKindOf(key: string): LinkKind | null {
  if (key === 'invoice_id' || key.endsWith('_invoice_id')) return 'invoice'
  if (key === 'holder_id' || key.endsWith('_holder_id')) return 'any'
  if (key === 'product_id' || key.endsWith('_product_id')) return 'product'
  if (key === 'counterparty_id') return 'party'
  for (const stem of ['agent_id', 'vendor_id', 'pop_id', 'mal_id']) {
    if (key === stem || key.endsWith(`_${stem}`)) return 'party'
  }
  return null
}
