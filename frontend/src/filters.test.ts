// Handoff 94 criteria 1–7 for the shared filter engine (spec 60 §Web client
// filters and World layout: Filter rules and the filter list of every view),
// and criterion 10 for which detail-pane fields are links (§In-app links,
// Detail panes). The field lists below are written out from the spec text,
// not read from the engine, so a change to either shows here. Ids are fixture
// data of an invented world.

import { describe, expect, it } from 'vitest'
import {
  CLIENT_NOTICE,
  FILTER_VIEWS,
  filterKey,
  filterKeys,
  filterOptions,
  filterOptionsFor,
  filterSelectors,
  heldFilterValues,
  isOverdue,
  isTickInput,
  linkKindOf,
  matchRow,
  readFilters,
} from './filters'
import type { FilterRow, FilterValues, FilterView } from './filters'
import { SCOPE_ALL } from './scope'
import { makeSnapshot } from './test/harness'
import type { Payload } from './types'

const VIEWS: FilterView[] = ['books', 'accounts', 'pipeline', 'logs', 'obligations', 'messages']

/** Spec 60: the selectors of each view, in the order the bar shows them. */
const SPEC_SELECTORS: Record<FilterView, string[]> = {
  books: ['product', 'ledger', 'counterparty', 'category', 'status'],
  accounts: ['product', 'container', 'counterparty', 'holder', 'claim', 'status'],
  pipeline: ['product', 'counterparty', 'kind', 'rootKind', 'messageKind', 'category', 'status', 'root'],
  logs: ['event'],
  obligations: ['category', 'hold', 'due'],
  messages: ['severity', 'agent', 'show', 'type', 'correlation'],
}

/** Spec 60: the payload fields each field selector looks at. */
const SPEC_FIELDS: Partial<Record<FilterView, Record<string, string[]>>> = {
  books: {
    product: ['product_id'],
    ledger: ['source_ledger_ref', 'destination_ledger_ref'],
    counterparty: ['creditor_agent_id', 'debtor_agent_id'],
    status: ['status', 'final_status'],
  },
  accounts: {
    product: ['product_id', 'source_product_id', 'destination_product_id'],
    container: ['source_container_ref', 'destination_container_ref'],
    counterparty: ['source_agent_id', 'destination_agent_id'],
    holder: ['pop_id', 'source_holder_id', 'destination_holder_id'],
    claim: ['source_claim_ref', 'destination_claim_ref'],
    status: ['status'],
  },
  pipeline: {
    product: ['product_id', 'destination_product_id'],
    counterparty: [
      'creditor_agent_id',
      'debtor_agent_id',
      'beneficiary_agent_id',
      'payer_agent_id',
      'destination_vendor_id',
      'instrument_vendor_id',
      'instrument_product_id',
      'pop_id',
    ],
    rootKind: ['root_kind'],
    messageKind: ['message_kind'],
    status: ['status'],
    root: ['root_intent_id'],
  },
  obligations: { category: ['invoice_category'] },
  messages: { severity: ['severity'], agent: ['agent_id'], type: ['message_type'] },
}

/** Spec 60: the payload ids the text box searches beside the visible line. */
const SPEC_TEXT: Record<Exclude<FilterView, 'logs'>, string[]> = {
  books: [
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
  accounts: [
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
  pipeline: ['intent_id', 'root_intent_id', 'fee_id', 'invoice_id', 'settlement_demand_id', 'trigger_id', 'reason_code'],
  obligations: ['invoice_id', 'fee_id', 'settlement_demand_id'],
  messages: ['message_type', 'body', 'invoice_id', 'settlement_demand_id', 'message_id'],
}

const LOGS_WINDOW = [
  'tick_intake_window_opened',
  'tick_intake_window_closed',
  'tick_user_inputs_processed',
  'tick_committed',
  'pause_requested',
  'pause_cancelled',
  'command_ack',
  'action_outcome',
  'operator_message_event',
  'operator_action_ack_event',
  'speed_changed',
]
const PIPELINE_KINDS = ['transaction_intent_event', 'fee_accrual_event', 'invoice_transaction_event', 'settlement_demand_event']

function row(data: Payload | null, event: string | null = 'some_event', text = 'line', extra: Partial<FilterRow> = {}): FilterRow {
  return { event, data, text, ...extra }
}

/** Filter values with the given filters set, read the way a view reads them. */
function values(view: FilterView, set: Record<string, string> = {}): FilterValues {
  const scope: Record<string, string | undefined> = {}
  for (const [key, value] of Object.entries(set)) scope[filterKey(view, key)] = value
  return readFilters(scope, view)
}

const matches = (view: FilterView, set: Record<string, string>, r: FilterRow, date?: string) =>
  matchRow(view, r, values(view, set), { simulationDate: date })

describe('filter keys (spec 60 §Filter rules)', () => {
  it('names the selectors of every view in the order of the spec', () => {
    for (const view of VIEWS) {
      expect(FILTER_VIEWS[view].selectors.map((s) => s.key), view).toEqual(SPEC_SELECTORS[view])
      expect(filterSelectors(view).map((s) => s.key), view).toEqual(SPEC_SELECTORS[view])
      for (const def of filterSelectors(view)) expect(def.label).not.toBe('')
    }
  })

  it('stores each filter under its own scope key, and no two filters share one', () => {
    const all = VIEWS.flatMap((view) => filterKeys(view))
    expect(new Set(all).size).toBe(all.length)
    expect(filterKey('pipeline', 'product')).not.toBe(filterKey('books', 'product'))
    expect(filterKey('accounts', 'product')).not.toBe(filterKey('books', 'product'))
    for (const view of VIEWS) {
      expect(filterKeys(view)).toHaveLength(SPEC_SELECTORS[view].length + 3)
      for (const key of [...SPEC_SELECTORS[view], 'text', 'tickFrom', 'tickTo']) {
        expect(filterKeys(view), `${view}/${key}`).toContain(filterKey(view, key))
      }
    }
  })

  it('keeps the three Messages scope keys of handoff 93', () => {
    expect(filterKey('messages', 'severity')).toBe('messagesSeverity')
    expect(filterKey('messages', 'agent')).toBe('messagesAgent')
    expect(filterKey('messages', 'show')).toBe('messagesRead')
  })

  it('does not list the Obligations switches among what Clear filters resets', () => {
    // Status is a switch; agent, role-side and queue are the scope of handoff 93.
    for (const key of ['obligationsStatus', 'obligationsAgent', 'obligationsRole', 'obligationsQueue']) {
      expect(filterKeys('obligations')).not.toContain(key)
    }
    // Nor any scope selector of World, Books or Accounts.
    for (const view of VIEWS) {
      for (const key of ['worldAgent', 'worldProduct', 'worldCounterparty', 'worldPop', 'booksProduct', 'accountsProduct', 'accountsPop']) {
        expect(filterKeys(view)).not.toContain(key)
      }
    }
  })
})

describe('readFilters (spec 60 §Filter rules)', () => {
  it.each(VIEWS)('%s: every selector is All and nothing is active by default', (view) => {
    const read = readFilters({}, view)
    expect(Object.keys(read.selectors)).toEqual(SPEC_SELECTORS[view])
    expect(Object.values(read.selectors).every((value) => value === SCOPE_ALL)).toBe(true)
    expect(read).toMatchObject({ text: '', tickFrom: null, tickTo: null, active: false })
  })

  it('reads an absent key, an undefined value, an empty value and the All token as All', () => {
    const key = filterKey('books', 'product')
    for (const scope of [{}, { [key]: undefined }, { [key]: '' }, { [key]: SCOPE_ALL }]) {
      const read = readFilters(scope, 'books')
      expect(read.selectors.product).toBe(SCOPE_ALL)
      expect(read.active).toBe(false)
    }
  })

  it('reads a set selector, the text and both bounds, and says that a filter is active', () => {
    expect(values('books', { product: 'p_card' })).toMatchObject({ selectors: { product: 'p_card' }, active: true })
    expect(values('books', { text: 'Post' })).toMatchObject({ text: 'Post', active: true })
    expect(values('books', { tickFrom: '3' })).toMatchObject({ tickFrom: 3, tickTo: null, active: true })
    expect(values('books', { tickTo: '0' })).toMatchObject({ tickFrom: null, tickTo: 0, active: true })
  })

  it('reads the filters of its own view only', () => {
    const scope = { [filterKey('books', 'product')]: 'p_card', [filterKey('books', 'text')]: 'x' }
    expect(readFilters(scope, 'accounts').active).toBe(false)
    expect(readFilters(scope, 'pipeline').selectors.product).toBe(SCOPE_ALL)
  })

  it.each(['', ' ', '-1', '-0', '1.5', '1e3', '+2', 'abc', '5 ', '0x10', 'NaN', 'Infinity'])(
    'takes "%s" as no tick bound: a tick is a non-negative integer',
    (raw) => {
      const read = values('pipeline', { tickFrom: raw, tickTo: raw })
      expect(read.tickFrom).toBeNull()
      expect(read.tickTo).toBeNull()
      expect(read.active).toBe(false)
      if (raw !== '') expect(isTickInput(raw)).toBe(false)
    },
  )

  it.each([
    ['0', 0],
    ['7', 7],
    ['007', 7],
    ['12345', 12345],
  ])('takes "%s" as the bound %d', (raw, bound) => {
    expect(values('pipeline', { tickFrom: raw }).tickFrom).toBe(bound)
    expect(isTickInput(raw)).toBe(true)
  })

  it('lets a tick box be emptied', () => {
    expect(isTickInput('')).toBe(true)
  })
})

describe('selector filters: the named fields (spec 60 §Filter rules and per-view lists)', () => {
  it('names exactly the fields of the spec for every field selector', () => {
    for (const view of VIEWS) {
      for (const [key, fields] of Object.entries(SPEC_FIELDS[view] ?? {})) {
        const def = FILTER_VIEWS[view].selectors.find((s) => s.key === key)
        expect(def?.fields, `${view}/${key}`).toEqual(fields)
        expect(def?.match, `${view}/${key}`).toBeUndefined()
      }
    }
  })

  const cases = VIEWS.flatMap((view) =>
    Object.entries(SPEC_FIELDS[view] ?? {}).flatMap(([key, fields]) => fields.map((field) => [view, key, field] as const)),
  )

  it.each(cases)('%s / %s matches a row whose %s equals the selected value', (view, key, field) => {
    expect(matches(view, { [key]: 'wanted' }, row({ [field]: 'wanted' }))).toBe(true)
    // Another value in that field does not match.
    expect(matches(view, { [key]: 'wanted' }, row({ [field]: 'other' }))).toBe(false)
    // Equality, not a substring and not another letter case.
    expect(matches(view, { [key]: 'wanted' }, row({ [field]: 'wanted_2' }))).toBe(false)
    expect(matches(view, { [key]: 'wanted' }, row({ [field]: 'WANTED' }))).toBe(false)
    // All matches whatever the field holds.
    expect(matches(view, { [key]: SCOPE_ALL }, row({ [field]: 'other' }))).toBe(true)
  })

  it.each(VIEWS.flatMap((view) => Object.keys(SPEC_FIELDS[view] ?? {}).map((key) => [view, key] as const)))(
    '%s / %s hides a row that carries none of its fields',
    (view, key) => {
      const set = { [key]: 'wanted' }
      expect(matches(view, set, row({ unrelated_id: 'wanted', tick_id: 1 }))).toBe(false)
      expect(matches(view, set, row({}))).toBe(false)
      expect(matches(view, set, row(null, null))).toBe(false)
      // A field that is present but null or empty is not carried.
      const fields = SPEC_FIELDS[view]?.[key] ?? []
      expect(matches(view, set, row(Object.fromEntries(fields.map((f) => [f, null]))))).toBe(false)
      expect(matches(view, set, row(Object.fromEntries(fields.map((f) => [f, '']))))).toBe(false)
    },
  )

  it('matches when any one of several named fields equals the value', () => {
    const transfer = row({ source_product_id: 'p_card', destination_product_id: 'p_scheme' })
    expect(matches('accounts', { product: 'p_card' }, transfer)).toBe(true)
    expect(matches('accounts', { product: 'p_scheme' }, transfer)).toBe(true)
    expect(matches('accounts', { product: 'p_other' }, transfer)).toBe(false)
  })

  it('does not look at a field the spec names for another selector or another view', () => {
    // Books product is `product_id` alone; the Accounts ends are not Books fields.
    expect(matches('books', { product: 'p_card' }, row({ source_product_id: 'p_card' }))).toBe(false)
    // Pipeline product does not read the beneficiary product.
    expect(matches('pipeline', { product: 'p_card' }, row({ beneficiary_product_id: 'p_card' }))).toBe(false)
    // An Accounts holder is not an Accounts counterparty.
    expect(matches('accounts', { counterparty: 'pop_a' }, row({ source_holder_id: 'pop_a' }))).toBe(false)
  })

  it('Books ledger hides a settlement: it carries no ledger ref (spec 60 §In-app links, Books)', () => {
    const posting = row({ source_ledger_ref: 'fee_payable', destination_ledger_ref: 'fee_receivable' }, 'posting_entry_event')
    const settlement = row({ invoice_id: 'inv_fee_1', final_status: 'paid' }, 'settlement_resolution_event')
    expect(matches('books', { ledger: 'fee_payable' }, posting)).toBe(true)
    expect(matches('books', { ledger: 'fee_receivable' }, posting)).toBe(true)
    expect(matches('books', { ledger: 'fee_payable' }, settlement)).toBe(false)
  })

  it('Books status reads `status` of a posting and `final_status` of a settlement', () => {
    expect(matches('books', { status: 'posted' }, row({ status: 'posted' }, 'posting_entry_event'))).toBe(true)
    expect(matches('books', { status: 'paid' }, row({ final_status: 'paid' }, 'settlement_resolution_event'))).toBe(true)
    expect(matches('books', { status: 'paid' }, row({ final_status: 'failed' }, 'settlement_resolution_event'))).toBe(false)
  })

  it('combines selectors: a row must pass every one that is not All', () => {
    const transfer = row({ product_id: 'p_card', source_container_ref: 'own_funds', status: 'executed', tick_id: 4 })
    expect(matches('accounts', { product: 'p_card', container: 'own_funds', status: 'executed' }, transfer)).toBe(true)
    expect(matches('accounts', { product: 'p_card', container: 'own_funds', status: 'failed' }, transfer)).toBe(false)
    expect(matches('accounts', { product: 'p_card', container: 'scheme_vault' }, transfer)).toBe(false)
    expect(matches('accounts', { product: 'p_card', tickFrom: '5' }, transfer)).toBe(false)
    expect(matches('accounts', { product: 'p_card', tickFrom: '4', text: 'LINE' }, transfer)).toBe(true)
    expect(matches('accounts', { product: 'p_card', tickFrom: '4', text: 'nothing' }, transfer)).toBe(false)
  })
})

describe('Books category (spec 60 §Books / Movements)', () => {
  const posting = row({ posting_id: 'post-1' }, 'posting_entry_event')
  const feeSettlement = row({ invoice_category: 'fee' }, 'settlement_resolution_event')
  const demandSettlement = row({ invoice_category: 'settlement_demand' }, 'settlement_resolution_event')
  const bareSettlement = row({ invoice_id: 'inv_1' }, 'settlement_resolution_event')

  it('offers All, posting, fee, settlement_demand, in that order', () => {
    const options = filterOptions('books', [], null, values('books')).category
    expect(options.map((o) => o.value)).toEqual([SCOPE_ALL, 'posting', 'fee', 'settlement_demand'])
  })

  it('posting matches posting_entry_event and nothing else', () => {
    expect(matches('books', { category: 'posting' }, posting)).toBe(true)
    expect(matches('books', { category: 'posting' }, feeSettlement)).toBe(false)
    // The event decides, not a field a posting may carry.
    expect(matches('books', { category: 'fee' }, row({ invoice_category: 'fee' }, 'posting_entry_event'))).toBe(false)
  })

  it('fee and settlement_demand match a settlement with that invoice_category', () => {
    expect(matches('books', { category: 'fee' }, feeSettlement)).toBe(true)
    expect(matches('books', { category: 'fee' }, demandSettlement)).toBe(false)
    expect(matches('books', { category: 'settlement_demand' }, demandSettlement)).toBe(true)
    expect(matches('books', { category: 'settlement_demand' }, feeSettlement)).toBe(false)
    expect(matches('books', { category: 'fee' }, posting)).toBe(false)
    expect(matches('books', { category: 'settlement_demand' }, posting)).toBe(false)
  })

  it('hides a settlement that carries no invoice_category under fee and settlement_demand', () => {
    expect(matches('books', { category: 'fee' }, bareSettlement)).toBe(false)
    expect(matches('books', { category: 'settlement_demand' }, bareSettlement)).toBe(false)
    expect(matches('books', {}, bareSettlement)).toBe(true)
  })
})

describe('Pipeline kind and category (spec 60 §Pipeline)', () => {
  const intent = row({ intent_id: 'Spend', root_kind: 'Spend' }, 'transaction_intent_event')
  const fee = row({ fee_id: 'fee_scheme' }, 'fee_accrual_event')
  const feeInvoice = row({ invoice_id: 'inv_fee_1', invoice_category: 'fee' }, 'invoice_transaction_event')
  const demandInvoice = row({ invoice_id: 'inv_sd_1', invoice_category: 'settlement_demand' }, 'invoice_transaction_event')
  const demand = row({ settlement_demand_id: 'sd_clearing' }, 'settlement_demand_event')
  const feeDemand = row({ settlement_demand_id: 'sd_x', invoice_category: 'fee' }, 'settlement_demand_event')
  const all = [intent, fee, feeInvoice, demandInvoice, demand, feeDemand]

  it('offers the four event names as kinds, in window order, and each matches its own event only', () => {
    const options = filterOptions('pipeline', [], null, values('pipeline')).kind
    expect(options.map((o) => o.value)).toEqual([SCOPE_ALL, ...PIPELINE_KINDS])
    for (const kind of PIPELINE_KINDS) {
      const shown = all.filter((r) => matches('pipeline', { kind }, r))
      expect(shown.length).toBeGreaterThan(0)
      expect(shown.every((r) => r.event === kind)).toBe(true)
      expect(shown).toEqual(all.filter((r) => r.event === kind))
    }
  })

  it('offers All, fee, settlement_demand as categories', () => {
    const options = filterOptions('pipeline', [], null, values('pipeline')).category
    expect(options.map((o) => o.value)).toEqual([SCOPE_ALL, 'fee', 'settlement_demand'])
  })

  it('fee matches a fee accrual, and an invoice or demand whose invoice_category is fee', () => {
    const shown = all.filter((r) => matches('pipeline', { category: 'fee' }, r))
    expect(shown).toEqual([fee, feeInvoice, feeDemand])
  })

  it('settlement_demand matches a demand event, and an invoice or demand of that category', () => {
    const shown = all.filter((r) => matches('pipeline', { category: 'settlement_demand' }, r))
    expect(shown).toEqual([demandInvoice, demand, feeDemand])
  })

  it('hides an intent whenever category is not All, whatever it carries', () => {
    for (const category of ['fee', 'settlement_demand']) {
      expect(matches('pipeline', { category }, intent)).toBe(false)
      expect(matches('pipeline', { category }, row({ invoice_category: category }, 'transaction_intent_event'))).toBe(false)
    }
    expect(matches('pipeline', { category: SCOPE_ALL }, intent)).toBe(true)
  })

  it('hides an invoice that carries no invoice_category under either category', () => {
    const bare = row({ invoice_id: 'inv_2' }, 'invoice_transaction_event')
    expect(matches('pipeline', { category: 'fee' }, bare)).toBe(false)
    expect(matches('pipeline', { category: 'settlement_demand' }, bare)).toBe(false)
  })

  it('root kind, message kind and root intent hide a row that is not an intent of that value', () => {
    const auth = row({ root_kind: 'Spend', message_kind: 'authorization', root_intent_id: 'root-1' }, 'transaction_intent_event')
    expect(matches('pipeline', { rootKind: 'Spend' }, auth)).toBe(true)
    expect(matches('pipeline', { messageKind: 'authorization' }, auth)).toBe(true)
    expect(matches('pipeline', { root: 'root-1' }, auth)).toBe(true)
    expect(matches('pipeline', { rootKind: 'Return' }, auth)).toBe(false)
    expect(matches('pipeline', { messageKind: 'clearing' }, auth)).toBe(false)
    expect(matches('pipeline', { root: 'root-2' }, auth)).toBe(false)
    for (const key of ['rootKind', 'messageKind', 'root']) expect(matches('pipeline', { [key]: 'Spend' }, fee)).toBe(false)
  })
})

describe('Logs event (spec 60 §Logs)', () => {
  const notice = row(null, null, 'event stream connected')

  it('offers All, the eleven event names of the Logs window, then client notice', () => {
    const options = filterOptions('logs', [], null, values('logs')).event
    expect(options.map((o) => o.value)).toEqual([SCOPE_ALL, ...LOGS_WINDOW, CLIENT_NOTICE])
    expect(CLIENT_NOTICE).toBe('client notice')
  })

  it.each(LOGS_WINDOW)('%s matches the lines of that event only', (name) => {
    expect(matches('logs', { event: name }, row({ tick_id: 5 }, name))).toBe(true)
    expect(matches('logs', { event: name }, notice)).toBe(false)
    const other = LOGS_WINDOW.find((n) => n !== name) as string
    expect(matches('logs', { event: name }, row({ tick_id: 5 }, other))).toBe(false)
  })

  it('client notice matches a line with no stream payload, and no event line', () => {
    expect(matches('logs', { event: CLIENT_NOTICE }, notice)).toBe(true)
    for (const name of LOGS_WINDOW) expect(matches('logs', { event: CLIENT_NOTICE }, row({}, name))).toBe(false)
  })

  it('offers a held event name outside the window list too, after the fixed ones', () => {
    const rows = [row({}, 'world_restarted'), row({}, 'tick_committed'), row({}, 'an_event_this_client_does_not_know'), notice]
    const options = filterOptions('logs', rows, null, values('logs')).event.map((o) => o.value)
    expect(options).toEqual([SCOPE_ALL, ...LOGS_WINDOW, CLIENT_NOTICE, 'an_event_this_client_does_not_know', 'world_restarted'])
    expect(matches('logs', { event: 'world_restarted' }, rows[0])).toBe(true)
    expect(matches('logs', { event: 'world_restarted' }, rows[1])).toBe(false)
  })
})

describe('Obligations hold and due (spec 60 §Obligations)', () => {
  const TODAY = '2030-03-06'

  it('offers All, held, not held and All, overdue, not overdue', () => {
    const options = filterOptions('obligations', [], null, values('obligations'))
    expect(options.category.map((o) => o.value)).toEqual([SCOPE_ALL, 'fee', 'settlement_demand'])
    expect(options.hold.map((o) => o.label)).toEqual(['All', 'held', 'not held'])
    expect(options.due.map((o) => o.label)).toEqual(['All', 'overdue', 'not overdue'])
  })

  it('held matches an open row on hold; not held matches every other row', () => {
    const held = row({ invoice_id: 'inv_sd_1', on_hold: true })
    const free = row({ invoice_id: 'inv_fee_1', on_hold: false })
    const silent = row({ invoice_id: 'inv_2' })
    const hold = (r: FilterRow) => ['held', 'not_held'].filter((value) => matches('obligations', { hold: value }, r))
    expect(hold(held)).toEqual(['held'])
    expect(hold(free)).toEqual(['not_held'])
    expect(hold(silent)).toEqual(['not_held'])
    expect(matches('obligations', { hold: 'held' }, free)).toBe(false)
    expect(matches('obligations', { hold: 'not_held' }, held)).toBe(false)
  })

  it('a closed row is not held, even when its retained payload says on_hold', () => {
    const closed = row({ invoice_id: 'inv_old', on_hold: true }, null, 'line', { closed: true })
    expect(matches('obligations', { hold: 'held' }, closed)).toBe(false)
    expect(matches('obligations', { hold: 'not_held' }, closed)).toBe(true)
  })

  it('overdue means payment_due_date earlier than the snapshot simulation_date', () => {
    expect(isOverdue({ payment_due_date: '2030-03-05' }, TODAY)).toBe(true)
    // Due today is not earlier than today.
    expect(isOverdue({ payment_due_date: '2030-03-06' }, TODAY)).toBe(false)
    expect(isOverdue({ payment_due_date: '2030-03-09' }, TODAY)).toBe(false)
    // Across a month and a year boundary.
    expect(isOverdue({ payment_due_date: '2030-02-28' }, '2030-03-01')).toBe(true)
    expect(isOverdue({ payment_due_date: '2029-12-31' }, '2030-01-01')).toBe(true)
  })

  it('a row with no due date is not overdue, and nothing is overdue without a snapshot date', () => {
    for (const data of [{}, { payment_due_date: null }, { payment_due_date: '' }, null]) {
      expect(isOverdue(data, TODAY)).toBe(false)
    }
    expect(isOverdue({ payment_due_date: '2030-03-05' }, undefined)).toBe(false)
    expect(isOverdue({ payment_due_date: '2030-03-05' }, '')).toBe(false)
  })

  it('the due filter splits the rows by that rule', () => {
    const late = row({ payment_due_date: '2030-03-05' })
    const onTime = row({ payment_due_date: '2030-03-09' })
    const undated = row({ invoice_id: 'inv_2' })
    expect([late, onTime, undated].map((r) => matches('obligations', { due: 'overdue' }, r, TODAY))).toEqual([true, false, false])
    expect([late, onTime, undated].map((r) => matches('obligations', { due: 'not_overdue' }, r, TODAY))).toEqual([false, true, true])
    // A closed row is judged by the same dates.
    const closed = row({ payment_due_date: '2030-03-01' }, null, 'line', { closed: true })
    expect(matches('obligations', { due: 'overdue' }, closed, TODAY)).toBe(true)
  })

  it('the tick range is on the invoice tick_id', () => {
    const invoice = row({ invoice_id: 'inv_fee_1', tick_id: 4 })
    expect(matches('obligations', { tickFrom: '4', tickTo: '4' }, invoice)).toBe(true)
    expect(matches('obligations', { tickFrom: '5' }, invoice)).toBe(false)
  })
})

describe('Messages unread and correlation (spec 60 §Messages)', () => {
  it('offers the severities of the contract, then any other held severity', () => {
    const rows = [row({ severity: 'notice' }), row({ severity: 'warning' })]
    const options = filterOptions('messages', rows, null, values('messages')).severity
    expect(options.map((o) => o.value)).toEqual([SCOPE_ALL, 'info', 'warning', 'critical', 'notice'])
  })

  it('unread hides a read message and nothing else', () => {
    const unread = row({ message_id: 'm1' }, null, 'line', { read: false })
    const read = row({ message_id: 'm2' }, null, 'line', { read: true })
    expect(matches('messages', { show: 'unread' }, unread)).toBe(true)
    expect(matches('messages', { show: 'unread' }, read)).toBe(false)
    expect(matches('messages', {}, read)).toBe(true)
    expect(filterOptions('messages', [], null, values('messages')).show.map((o) => o.value)).toEqual([SCOPE_ALL, 'unread'])
  })

  it('correlation splits messages by whether they name an invoice or a demand', () => {
    const withInvoice = row({ invoice_id: 'inv_fee_1', settlement_demand_id: null })
    const withDemand = row({ invoice_id: null, settlement_demand_id: 'sd_clearing' })
    const withBoth = row({ invoice_id: 'inv_sd_1', settlement_demand_id: 'sd_clearing' })
    const without = row({ invoice_id: null, settlement_demand_id: '' })
    const bare = row({ message_id: 'm9' })
    const all = [withInvoice, withDemand, withBoth, without, bare]
    expect(all.filter((r) => matches('messages', { correlation: 'with' }, r))).toEqual([withInvoice, withDemand, withBoth])
    expect(all.filter((r) => matches('messages', { correlation: 'without' }, r))).toEqual([without, bare])
    const options = filterOptions('messages', [], null, values('messages')).correlation
    expect(options.map((o) => o.label)).toEqual(['All', 'with invoice or demand', 'without correlation'])
  })

  it('the agent selector is named All agents and lists vendors, then MAL, then Pops from the snapshot', () => {
    const options = filterOptions('messages', [], makeSnapshot(), values('messages')).agent
    expect(options[0]).toEqual({ value: SCOPE_ALL, label: 'All agents' })
    expect(options.slice(1).map((o) => o.value)).toEqual(['v_issuer', 'v_scheme', 'MAL_X', 'pop_a'])
    // An agent only a held message names, and one set from elsewhere, follow.
    const rows = [row({ agent_id: 'v_gone' }), row({ agent_id: 'pop_a' }), row({ agent_id: 'a_gone' })]
    const more = filterOptions('messages', rows, makeSnapshot(), values('messages', { agent: 'b_set' })).agent
    expect(more.slice(1).map((o) => o.value)).toEqual(['v_issuer', 'v_scheme', 'MAL_X', 'pop_a', 'a_gone', 'v_gone', 'b_set'])
  })
})

describe('tick range (spec 60 §Filter rules)', () => {
  const at = (tick: unknown) => row({ tick_id: tick })

  it.each(VIEWS)('%s: the range is inclusive at both ends', (view) => {
    const set = { tickFrom: '3', tickTo: '5' }
    expect([2, 3, 4, 5, 6].map((tick) => matches(view, set, at(tick)))).toEqual([false, true, true, true, false])
  })

  it('an empty bound means no bound on that side', () => {
    expect([0, 3, 4, 99].map((tick) => matches('pipeline', { tickFrom: '4' }, at(tick)))).toEqual([false, false, true, true])
    expect([0, 3, 4, 99].map((tick) => matches('pipeline', { tickTo: '3' }, at(tick)))).toEqual([true, true, false, false])
    expect([0, 3, 4, 99].map((tick) => matches('pipeline', { tickFrom: '', tickTo: '' }, at(tick)))).toEqual([true, true, true, true])
  })

  it('tick 0 is a tick and a bound', () => {
    expect(matches('books', { tickTo: '0' }, at(0))).toBe(true)
    expect(matches('books', { tickTo: '0' }, at(1))).toBe(false)
    expect(matches('books', { tickFrom: '0' }, at(0))).toBe(true)
  })

  it('hides a row with no tick_id when either bound is set, and shows it when none is', () => {
    const untimed = [row({ command_id: 'c1' }), row({ tick_id: null }), row({}), row(null, null, 'a client notice')]
    for (const r of untimed) {
      expect(matches('logs', { tickFrom: '0' }, r)).toBe(false)
      expect(matches('logs', { tickTo: '999' }, r)).toBe(false)
      expect(matches('logs', { tickFrom: '0', tickTo: '999' }, r)).toBe(false)
      expect(matches('logs', {}, r)).toBe(true)
    }
  })

  it('an input that is not a tick sets no bound, so it hides nothing', () => {
    for (const raw of ['-1', '1.5', 'abc']) {
      expect(matches('logs', { tickFrom: raw }, at(0))).toBe(true)
      expect(matches('logs', { tickTo: raw }, at(7))).toBe(true)
      expect(matches('logs', { tickFrom: raw }, row(null, null))).toBe(true)
    }
  })

  it('a reversed range matches nothing', () => {
    expect([3, 4, 5].map((tick) => matches('accounts', { tickFrom: '5', tickTo: '3' }, at(tick)))).toEqual([false, false, false])
  })
})

describe('text (spec 60 §Filter rules and per-view lists)', () => {
  it.each(VIEWS)('%s: an empty text box matches every row', (view) => {
    for (const r of [row({ tick_id: 1 }), row({}), row(null, null, '')]) expect(matches(view, { text: '' }, r)).toBe(true)
  })

  it.each(VIEWS)('%s: matches a case-insensitive substring of the visible line', (view) => {
    const r = row({}, 'some_event', 'post T5 id=Post-1 [Payables][p_card] amt=12.50 USD')
    for (const text of ['post-1', 'POST-1', 'ayables][P_', '12.50 usd', 'post T5']) expect(matches(view, { text }, r), text).toBe(true)
    for (const text of ['post-2', 'payables p_card', 'zz']) expect(matches(view, { text }, r), text).toBe(false)
  })

  it('names exactly the payload ids of the spec for every view', () => {
    for (const [view, fields] of Object.entries(SPEC_TEXT)) {
      expect(FILTER_VIEWS[view as FilterView].textFields, view).toEqual(fields)
    }
  })

  const cases = Object.entries(SPEC_TEXT).flatMap(([view, fields]) => fields.map((field) => [view as FilterView, field] as const))

  it.each(cases)('%s: searches %s even when the line does not show it', (view, field) => {
    const r = row({ [field]: 'Needle-[X]-42' }, 'some_event', 'a line without it')
    expect(matches(view, { text: 'needle-[x]' }, r)).toBe(true)
    expect(matches(view, { text: 'NEEDLE' }, r)).toBe(true)
    expect(matches(view, { text: 'needle-43' }, r)).toBe(false)
  })

  it.each(Object.keys(SPEC_TEXT) as FilterView[])('%s: does not search a payload field the spec does not name', (view) => {
    const r = row({ pipeline_profile_id: 'needle', some_other_id: 'needle', nested: { invoice_id: 'needle' } }, 'some_event', 'line')
    expect(matches(view, { text: 'needle' }, r)).toBe(false)
  })

  it('Logs searches every payload id, and no other payload field', () => {
    const outcome = row(
      { command_id: 'c0ffee00-1111', pop_id: 'pop_a', vendor_id: 'v_scheme', entity_id: 'inv_fee_1', reason_code: 'HIDDEN_REASON', body: 'hidden body' },
      'action_outcome',
      'a line without ids',
    )
    for (const text of ['c0ffee00-1111', 'POP_A', 'v_scheme', 'inv_fee_1']) expect(matches('logs', { text }, outcome), text).toBe(true)
    expect(matches('logs', { text: 'hidden_reason' }, outcome)).toBe(false)
    expect(matches('logs', { text: 'hidden body' }, outcome)).toBe(false)
    // A nested or null id is not text to search.
    expect(matches('logs', { text: 'needle' }, row({ entity_id: null, owner_id: { x: 'needle' } }, 'x', 'line'))).toBe(false)
  })

  it('a client notice is searched by its line alone', () => {
    const notice = row(null, null, 'pause: accepted=true effect=pause_immediate')
    expect(matches('logs', { text: 'PAUSE_immediate' }, notice)).toBe(true)
    expect(matches('logs', { text: 'resume' }, notice)).toBe(false)
  })

  it('a match never spans the line and an id, or two ids', () => {
    const r = row({ invoice_id: 'inv_fee_1', fee_id: 'fee_scheme' }, 'some_event', 'settle T5')
    expect(matches('books', { text: 'T5inv' }, r)).toBe(false)
    expect(matches('books', { text: 'inv_fee_1fee_scheme' }, r)).toBe(false)
  })

  it('gives the same answer when the same row is matched again with another text', () => {
    // The search text of a row is kept between calls.
    const r = row({ invoice_id: 'inv_fee_1' }, 'some_event', 'settle T5')
    expect(matches('books', { text: 'inv_fee' }, r)).toBe(true)
    expect(matches('books', { text: 'settle' }, r)).toBe(true)
    expect(matches('books', { text: 'absent' }, r)).toBe(false)
    expect(matches('books', { text: 'INV_FEE_1' }, r)).toBe(true)
    // Another view searches its own ids for the same row object.
    expect(matches('messages', { text: 'inv_fee_1' }, r)).toBe(true)
    expect(matches('accounts', { text: 'inv_fee_1' }, r)).toBe(false)
  })
})

describe('filter options (spec 60 §Filter rules)', () => {
  const rows: FilterRow[] = [
    row({ product_id: 'p_zeta', source_ledger_ref: 'b_ledger', destination_ledger_ref: 'a_ledger', status: 'posted' }, 'posting_entry_event'),
    row({ product_id: 'p_card', source_ledger_ref: 'a_ledger', destination_ledger_ref: null, status: '' }, 'posting_entry_event'),
    row({ creditor_agent_id: 'v_scheme', debtor_agent_id: 'v_issuer', final_status: 'paid' }, 'settlement_resolution_event'),
    row(null, null, 'a notice'),
  ]

  it.each(VIEWS)('%s: All is the first option of every selector', (view) => {
    const options = filterOptions(view, [], null, values(view))
    expect(Object.keys(options)).toEqual(SPEC_SELECTORS[view])
    for (const key of SPEC_SELECTORS[view]) expect(options[key][0].value, `${view}/${key}`).toBe(SCOPE_ALL)
  })

  it('builds the options from the held rows, sorted, each value once, empty values left out', () => {
    const options = filterOptions('books', rows, null, values('books'))
    expect(options.product.map((o) => o.value)).toEqual([SCOPE_ALL, 'p_card', 'p_zeta'])
    expect(options.ledger.map((o) => o.value)).toEqual([SCOPE_ALL, 'a_ledger', 'b_ledger'])
    expect(options.counterparty.map((o) => o.value)).toEqual([SCOPE_ALL, 'v_issuer', 'v_scheme'])
    expect(options.status.map((o) => o.value)).toEqual([SCOPE_ALL, 'paid', 'posted'])
    // The label of an id is the literal id.
    for (const option of options.product.slice(1)) expect(option.label).toBe(option.value)
  })

  it('adds the products the snapshot carries to a product selector', () => {
    for (const view of ['books', 'accounts', 'pipeline'] as const) {
      const options = filterOptions(view, rows.slice(0, 1), makeSnapshot(), values(view))
      expect(options.product.map((o) => o.value), view).toEqual([SCOPE_ALL, 'p_card', 'p_scheme', 'p_zeta'])
    }
  })

  it('offers nothing but All and the fixed values when nothing is held and there is no snapshot', () => {
    expect(filterOptions('accounts', [], null, values('accounts'))).toEqual(
      Object.fromEntries(SPEC_SELECTORS.accounts.map((key) => [key, [{ value: SCOPE_ALL, label: 'All' }]])),
    )
  })

  it('still shows a value set by a link that no held row carries, in its sorted place', () => {
    const set = values('books', { product: 'p_not_held', ledger: 'aa_ledger' })
    const options = filterOptions('books', rows, null, set)
    expect(options.product.map((o) => o.value)).toEqual([SCOPE_ALL, 'p_card', 'p_not_held', 'p_zeta'])
    expect(options.ledger.map((o) => o.value)).toEqual([SCOPE_ALL, 'a_ledger', 'aa_ledger', 'b_ledger'])
    // With nothing held at all the value is still there.
    expect(filterOptions('books', [], null, set).product.map((o) => o.value)).toEqual([SCOPE_ALL, 'p_not_held'])
  })

  it('does not repeat a value that is held, or that is one of the fixed values', () => {
    expect(filterOptions('books', rows, null, values('books', { product: 'p_card' })).product.map((o) => o.value)).toEqual([
      SCOPE_ALL,
      'p_card',
      'p_zeta',
    ])
    expect(filterOptions('books', rows, null, values('books', { category: 'fee' })).category.map((o) => o.value)).toEqual([
      SCOPE_ALL,
      'posting',
      'fee',
      'settlement_demand',
    ])
    const held = [row({ invoice_category: 'fee' }), row({ invoice_category: 'penalty' })]
    expect(filterOptions('obligations', held, null, values('obligations')).category.map((o) => o.value)).toEqual([
      SCOPE_ALL,
      'fee',
      'settlement_demand',
      'penalty',
    ])
  })

  it('gives the same options from kept held values as from the rows', () => {
    const snapshot = makeSnapshot()
    for (const view of VIEWS) {
      const set = values(view, { [SPEC_SELECTORS[view][0]]: 'set_by_a_link' })
      const held = heldFilterValues(view, rows, snapshot)
      const whole = filterOptions(view, rows, snapshot, set)
      expect(filterOptions(view, [], null, set, held)).toEqual(whole)
      for (const key of SPEC_SELECTORS[view]) {
        expect(filterOptionsFor(view, key, held[key], set.selectors[key])).toEqual(whole[key])
      }
    }
  })

  it('does not change the rows or the held values it is given', () => {
    const held = heldFilterValues('books', rows, null)
    const before = JSON.stringify(held)
    expect(filterOptionsFor('books', 'product', held.product, 'p_not_held').map((o) => o.value)).toContain('p_not_held')
    expect(JSON.stringify(held)).toBe(before)
    // A selector the view does not have offers All alone.
    expect(filterOptionsFor('books', 'no_such_filter', [], undefined)).toEqual([{ value: SCOPE_ALL, label: 'All' }])
  })

  it('writes no world id into the engine: every fixed value is a contract token', () => {
    const fixed = VIEWS.flatMap((view) => FILTER_VIEWS[view].selectors.flatMap((s) => (s.values ?? []).map((v) => v.value)))
    const tokens = new Set([
      'posting',
      'fee',
      'settlement_demand',
      ...PIPELINE_KINDS,
      ...LOGS_WINDOW,
      CLIENT_NOTICE,
      'held',
      'not_held',
      'overdue',
      'not_overdue',
      'info',
      'warning',
      'critical',
      'unread',
      'with',
      'without',
    ])
    expect(fixed.filter((value) => !tokens.has(value))).toEqual([])
  })
})

describe('which detail-pane fields are links (spec 60 §In-app links, Detail panes)', () => {
  it.each([
    'agent_id',
    'creditor_agent_id',
    'debtor_agent_id',
    'beneficiary_agent_id',
    'payer_agent_id',
    'source_agent_id',
    'destination_agent_id',
    'vendor_id',
    'destination_vendor_id',
    'instrument_vendor_id',
    'pop_id',
    'counterparty_id',
    'mal_id',
  ])('%s names a party', (key) => {
    expect(linkKindOf(key)).toBe('party')
  })

  it.each([
    'product_id',
    'source_product_id',
    'destination_product_id',
    'beneficiary_product_id',
    'instrument_product_id',
    'creditor_product_id',
    'debtor_product_id',
  ])('%s names a product', (key) => {
    expect(linkKindOf(key)).toBe('product')
  })

  it.each(['invoice_id', 'penalty_invoice_id'])('%s names an invoice', (key) => {
    expect(linkKindOf(key)).toBe('invoice')
  })

  it.each(['holder_id', 'source_holder_id', 'destination_holder_id'])('%s may be a Pop or an instrument', (key) => {
    expect(linkKindOf(key)).toBe('any')
  })

  it.each([
    'settlement_demand_id',
    'fee_id',
    'intent_id',
    'root_intent_id',
    'trigger_id',
    'transfer_id',
    'backing_of_transfer_id',
    'posting_id',
    'message_id',
    'command_id',
    'entity_id',
    'pipeline_profile_id',
    'tick_id',
    'penalty_fee_id',
    'source_claim_ref',
    'source_container_ref',
    'source_ledger_ref',
    'product_label',
    'vendor_label',
    'amount',
    'status',
    'transfer_ids',
    'agent',
    'pop',
    'product',
    'invoice',
  ])('%s is not a link', (key) => {
    expect(linkKindOf(key)).toBeNull()
  })
})
