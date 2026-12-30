// Handoff 94 criteria 7, 9 and 10, store side: filters as session state and
// the in-app links (spec 60 §Web client filters and World layout, Filter
// rules and World / Agents on the web client; §In-app links).
//
// A link is one call: the session resolves the id from the snapshot, sets
// section, sub-tab, scopes and filters, and records where keyboard focus
// lands. Nothing here sends a request, except the closed-obligation read an
// invoice link may need.
//
// The ids below are fixture data of an invented world.

import { beforeEach, describe, expect, it } from 'vitest'
import { FILTER_VIEWS, filterKey, filterKeys } from '../filters'
import type { FilterView } from '../filters'
import { closedObligations, initialUi, obligationStatus } from './session'
import type { Session } from './session'
import {
  MockEventSource,
  closedReads,
  connect,
  createServer,
  historyResponse,
  holdClosedReads,
  invoiceRec,
  makeSnapshot,
  newSession,
  rec,
  resolutionRec,
  settle,
} from '../test/harness'
import type { MockServer } from '../test/harness'
import type { FocusTarget, HistoryRecord, Payload, SessionState } from '../types'

const notices = (session: Session): string[] =>
  session
    .getState()
    .logs.logs.filter((e) => e.event === null)
    .map((e) => e.text)

const FOCUS_TARGETS: FocusTarget[] = [
  'obligations',
  'pipeline',
  'books-movements',
  'books-ledgers',
  'accounts-movements',
  'accounts-balances',
  'world-agents',
  'world-pops',
]

/** The pending focus request, taken: at most one target answers. */
function takeFocus(session: Session): FocusTarget | null {
  const taken = FOCUS_TARGETS.filter((target) => session.consumeFocus(target))
  expect(taken.length).toBeLessThanOrEqual(1)
  return taken[0] ?? null
}

const message = (id: string, extra: Payload = {}): Payload => ({
  message_id: id,
  severity: 'warning',
  message_type: 'insufficient_funds',
  agent_id: 'v_issuer',
  body: `body of ${id}`,
  ...extra,
})

/** Tick 5 of a world whose history holds two closed invoices of one demand
 *  (`inv_c1` issued first, `inv_c2` last), one closed fee invoice of another
 *  creditor, and four messages. */
function linkRecords(): HistoryRecord[] {
  const demand = { invoice_category: 'settlement_demand', settlement_demand_id: 'sd_net', fee_id: null }
  return [
    invoiceRec(1, 3, 'inv_c1', demand),
    resolutionRec(2, 3, 'inv_c1'),
    invoiceRec(3, 4, 'inv_c2', demand),
    resolutionRec(4, 4, 'inv_c2'),
    invoiceRec(5, 4, 'inv_c3', { creditor_agent_id: 'v_issuer', debtor_agent_id: 'pop_a' }),
    resolutionRec(6, 5, 'inv_c3'),
    rec(7, 5, 'operator_message_event', message('m-open', { invoice_id: 'inv_fee_1' })),
    rec(8, 5, 'operator_message_event', message('m-closed', { invoice_id: 'inv_c3', settlement_demand_id: 'sd_clearing' })),
    rec(9, 5, 'operator_message_event', message('m-open-demand', { settlement_demand_id: 'sd_clearing' })),
    rec(10, 5, 'operator_message_event', message('m-closed-demand', { settlement_demand_id: 'sd_net' })),
    rec(11, 5, 'tick_committed', {}),
  ]
}

async function scene(records: HistoryRecord[] = linkRecords()) {
  const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: records.length }), records })
  const { session, es } = await connect(server)
  const messageId = (id: string): number => {
    const entry = session.getState().messages.find((m) => m.message.message_id === id)
    if (!entry) throw new Error(`no message ${id}`)
    return entry.id
  }
  return { server, session, es, messageId }
}

/** Every filter of a view set to something, plus scopes of other kinds. */
function fillEveryFilter(session: Session): Record<string, string> {
  const set: Record<string, string> = {}
  for (const view of Object.keys(FILTER_VIEWS) as FilterView[]) {
    for (const key of filterKeys(view)) set[key] = key.endsWith('tickFrom') ? '1' : key.endsWith('tickTo') ? '9' : `x-${key}`
  }
  Object.assign(set, {
    booksProduct: 'p_scheme',
    accountsProduct: 'p_scheme',
    accountsPop: 'pop_a',
    worldAgent: 'v_scheme',
    worldPop: 'pop_a',
    obligationsAgent: 'v_issuer',
    obligationsRole: 'debtor',
    obligationsQueue: 'received',
  })
  for (const [key, value] of Object.entries(set)) session.setScope(key, value)
  // `worldAgent` was set last among the World keys: nothing was cleared.
  expect(session.getState().ui.scope).toEqual(set)
  return set
}

/** The scope after a link: `before`, less the keys of `cleared`, plus `set`. */
function expectScope(session: Session, before: Record<string, string>, cleared: string[], set: Record<string, string>): void {
  const expected: Record<string, string> = { ...before }
  for (const key of cleared) delete expected[key]
  Object.assign(expected, set)
  expect(session.getState().ui.scope).toEqual(expected)
}

beforeEach(() => MockEventSource.reset())

describe('filters are session state', () => {
  it('setFilter stores one value under the key of its view; empty or undefined removes it', async () => {
    const { server, session } = await scene()
    const calls = server.calls.length
    session.setFilter('books', 'product', 'p_card')
    session.setFilter('books', 'text', 'Fee')
    session.setFilter('books', 'tickFrom', '3')
    session.setFilter('pipeline', 'product', 'p_scheme')
    // Messages keeps the keys it had before handoff 94.
    session.setFilter('messages', 'severity', 'warning')
    session.setFilter('messages', 'type', 'insufficient_funds')
    expect(session.getState().ui.scope).toEqual({
      'f:books:product': 'p_card',
      'f:books:text': 'Fee',
      'f:books:tickFrom': '3',
      'f:pipeline:product': 'p_scheme',
      messagesSeverity: 'warning',
      'f:messages:type': 'insufficient_funds',
    })
    expect(filterKey('books', 'product')).toBe('f:books:product')
    expect(filterKey('messages', 'severity')).toBe('messagesSeverity')

    session.setFilter('books', 'text', '')
    session.setFilter('books', 'tickFrom', undefined)
    session.setFilter('messages', 'severity', undefined)
    expect(session.getState().ui.scope).toEqual({
      'f:books:product': 'p_card',
      'f:pipeline:product': 'p_scheme',
      'f:messages:type': 'insufficient_funds',
    })
    // A removed filter leaves no key behind.
    expect(Object.keys(session.getState().ui.scope).sort()).toEqual(['f:books:product', 'f:messages:type', 'f:pipeline:product'])
    // A filter never asks the server for anything.
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a filter changes nothing the session holds: lines, snapshot and totals stay', async () => {
    const { session } = await scene()
    const before = session.getState()
    session.setFilter('pipeline', 'product', 'p_nowhere')
    session.setFilter('books', 'category', 'fee')
    session.setFilter('accounts', 'text', 'zzz')
    session.setFilter('obligations', 'hold', 'held')
    session.setObligationStatus('open')
    const after = session.getState()
    expect(after.snapshot).toBe(before.snapshot)
    expect(after.logs).toEqual(before.logs)
    expect(after.messages).toEqual(before.messages)
    expect(after.closed).toBe(before.closed)
    session.clearFilters('pipeline')
    expect(session.getState().logs.pipeline).toEqual(before.logs.pipeline)
    session.stop()
  })

  it('a filter, a cleared filter, the status switch and a link keep the stored selections', async () => {
    // Spec 60 §Selected-row detail: a row hidden by a filter shows as no
    // selection, and the stored selection returns when the row is shown again.
    const { session } = await scene()
    const st = session.getState()
    session.select('pipeline', st.logs.pipeline[0].id)
    session.select('books', st.logs.books[0].id)
    session.select('logs', st.logs.logs[0].id)
    session.select('obligation', 'inv_sd_1')
    session.select('message', st.messages[0].id)
    const selected = session.getState().ui.selected

    for (const view of Object.keys(FILTER_VIEWS) as FilterView[]) {
      session.setFilter(view, 'text', 'matches-no-row')
      session.setFilter(view, 'tickFrom', '999')
    }
    session.setObligationStatus('closed')
    expect(session.getState().ui.selected).toEqual(selected)
    for (const view of Object.keys(FILTER_VIEWS) as FilterView[]) session.clearFilters(view)
    session.setObligationStatus('open')
    session.openBooksMovements({ product: 'p_nothing_held' })
    session.openAccountsMovements({ product: 'p_nothing_held' })
    session.openPipelineForProduct('p_nothing_held')
    session.openParty('pop_a')
    expect(session.getState().ui.selected).toEqual(selected)
    await settle()
    expect(session.getState().ui.selected).toEqual(selected)
    session.stop()
  })

  for (const view of Object.keys(FILTER_VIEWS) as FilterView[]) {
    it(`clearFilters('${view}') removes exactly the filters of that view`, async () => {
      const { server, session } = await scene()
      const set = fillEveryFilter(session)
      session.setScope('obligationsStatus', 'all')
      const calls = server.calls.length
      const states: SessionState[] = []
      const unsubscribe = session.subscribe(() => states.push(session.getState()))

      session.clearFilters(view)
      expectScope(session, { ...set, obligationsStatus: 'all' }, filterKeys(view), {})
      expect(states).toHaveLength(1)
      // Every selector, the text box and both tick bounds of the view.
      expect(filterKeys(view)).toHaveLength(FILTER_VIEWS[view].selectors.length + 3)
      for (const key of filterKeys(view)) expect(key in session.getState().ui.scope).toBe(false)
      // Nothing left to clear: nobody is told again.
      session.clearFilters(view)
      expect(states).toHaveLength(1)
      expect(server.calls).toHaveLength(calls)
      unsubscribe()
      session.stop()
    })
  }

  it('Clear filters on Obligations keeps the status switch, agent, role and queue', async () => {
    const { session } = await scene()
    session.setObligationStatus('closed')
    session.setScope('obligationsAgent', 'v_issuer')
    session.setScope('obligationsRole', 'debtor')
    session.setScope('obligationsQueue', 'received')
    session.setFilter('obligations', 'category', 'fee')
    session.setFilter('obligations', 'hold', 'held')
    session.setFilter('obligations', 'due', 'overdue')
    session.setFilter('obligations', 'text', 'inv')
    session.setFilter('obligations', 'tickFrom', '2')
    session.setFilter('obligations', 'tickTo', '4')
    session.clearFilters('obligations')
    expect(session.getState().ui.scope).toEqual({
      obligationsStatus: 'closed',
      obligationsAgent: 'v_issuer',
      obligationsRole: 'debtor',
      obligationsQueue: 'received',
    })
    session.stop()
  })
})

describe('World / Agents: the vendor, the product and the counterparty', () => {
  it('changing the vendor clears the product and the counterparty', async () => {
    const { session } = await scene()
    session.setWorldAgent('v_issuer')
    session.selectWorldProduct('p_card')
    session.setScope('worldCounterparty', 'pop_a')
    session.setScope('worldPop', 'pop_a')
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'v_issuer', worldProduct: 'p_card', worldCounterparty: 'pop_a', worldPop: 'pop_a' })

    session.setWorldAgent('v_scheme')
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'v_scheme', worldPop: 'pop_a' })

    // The same vendor again changes nothing.
    session.selectWorldProduct('p_scheme')
    session.setScope('worldCounterparty', 'v_issuer')
    const state = session.getState()
    session.setWorldAgent('v_scheme')
    expect(session.getState()).toBe(state)

    // `MAL` has no product and no gate: selecting it clears both too.
    session.setWorldAgent('MAL_X')
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'MAL_X', worldPop: 'pop_a' })
    session.stop()
  })

  it('no caller can change the vendor and keep the product: the selector default included', async () => {
    const { session } = await scene()
    session.setWorldAgent('v_issuer')
    session.selectWorldProduct('p_card')
    session.setScope('worldCounterparty', 'pop_a')
    // What a selector does when its vendor left the snapshot.
    session.setScope('worldAgent', undefined)
    expect(session.getState().ui.scope).toEqual({})
    session.stop()
  })

  it('selecting another product, or none, clears the counterparty and keeps the vendor', async () => {
    const { session } = await scene()
    // No product is selected until the operator selects one.
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()
    session.setWorldAgent('v_issuer')
    session.selectWorldProduct('p_card')
    session.setScope('worldCounterparty', 'pop_a')

    const state = session.getState()
    session.selectWorldProduct('p_card')
    expect(session.getState()).toBe(state)

    session.selectWorldProduct('p_other')
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'v_issuer', worldProduct: 'p_other' })
    session.setScope('worldCounterparty', 'v_scheme')
    session.selectWorldProduct(null)
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'v_issuer' })
    session.stop()
  })

  it('the product selection survives leaving World and returning', async () => {
    const { session } = await scene()
    session.setSubtab('world', 'agents')
    session.setWorldAgent('v_issuer')
    session.selectWorldProduct('p_card')
    session.setSection('books')
    session.setSection('world')
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'v_issuer', worldProduct: 'p_card' })
    session.stop()
  })
})

describe('party and product links resolve from the snapshot', () => {
  it('a vendor id opens Agents with that vendor selected and no product', async () => {
    const { session } = await scene()
    session.setSection('obligations')
    const before = fillEveryFilter(session)
    session.selectWorldProduct('p_scheme')
    session.setScope('worldCounterparty', 'pop_a')

    expect(session.openParty('v_issuer')).toBe(true)
    const st = session.getState()
    expect(st.ui.section).toBe('world')
    expect(st.ui.subtab).toEqual({ world: 'agents', books: 'ledgers', accounts: 'balances' })
    expectScope(session, before, ['worldProduct', 'worldCounterparty'], { worldAgent: 'v_issuer' })
    expect(st.linkNotice).toBeNull()
    expect(takeFocus(session)).toBe('world-agents')
    session.stop()
  })

  it('the MAL id opens Agents with MAL selected', async () => {
    const { session } = await scene()
    session.selectWorldProduct('p_card')
    expect(session.openParty('MAL_X')).toBe(true)
    expect(session.getState().ui.section).toBe('world')
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'MAL_X' })
    expect(takeFocus(session)).toBe('world-agents')
    session.stop()
  })

  it('a Pop id opens Pops with that Pop selected, and leaves the Agents selection alone', async () => {
    const { session } = await scene()
    session.setSection('accounts')
    session.setWorldAgent('v_issuer')
    session.selectWorldProduct('p_card')
    expect(session.openParty('pop_a')).toBe(true)
    const st = session.getState()
    expect(st.ui.section).toBe('world')
    expect(st.ui.subtab.world).toBe('pops')
    expect(st.ui.scope).toEqual({ worldAgent: 'v_issuer', worldProduct: 'p_card', worldPop: 'pop_a' })
    expect(takeFocus(session)).toBe('world-pops')
    session.stop()
  })

  it('a vendor product id opens Agents with its vendor and that product selected', async () => {
    const { session } = await scene()
    session.setSection('pipeline')
    session.setWorldAgent('v_scheme')
    session.selectWorldProduct('p_scheme')
    session.setScope('worldCounterparty', 'pop_a')
    expect(session.openProduct('p_card')).toBe(true)
    const st = session.getState()
    expect(st.ui.section).toBe('world')
    expect(st.ui.subtab.world).toBe('agents')
    // The gate target is that product; a counterparty is never carried over.
    expect(st.ui.scope).toEqual({ worldAgent: 'v_issuer', worldProduct: 'p_card' })
    expect(takeFocus(session)).toBe('world-agents')
    session.stop()
  })

  it('a built-in container product is its party: a Pop id opens Pops, the MAL id opens MAL', async () => {
    const { session } = await scene()
    expect(session.openProduct('pop_a')).toBe(true)
    expect(session.getState().ui.subtab.world).toBe('pops')
    expect(session.getState().ui.scope).toEqual({ worldPop: 'pop_a' })
    expect(takeFocus(session)).toBe('world-pops')

    expect(session.openProduct('MAL_X')).toBe(true)
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope).toEqual({ worldPop: 'pop_a', worldAgent: 'MAL_X' })
    expect(takeFocus(session)).toBe('world-agents')
    session.stop()
  })

  it('an id of either kind resolves as a party first, then as a product', async () => {
    const snapshot = makeSnapshot({ tick_id: 5, last_event_seq: 0 })
    // One id names a vendor and, under another vendor, a product.
    snapshot.vendors = {
      ...snapshot.vendors,
      twin: { vendor_id: 'twin', vendor_label: 'Twin', operational: true, products: {} },
      v_host: { vendor_id: 'v_host', products: { twin: { product_id: 'twin' } } },
    }
    const server = createServer({ snapshot })
    const { session } = await connect(server)

    expect(session.openId('twin')).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'twin' })
    expect(session.openProduct('twin')).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'v_host', worldProduct: 'twin' })
    expect(session.openParty('twin')).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'twin' })

    // A holder id: a Pop, or an instrument.
    expect(session.openId('pop_a')).toBe(true)
    expect(session.getState().ui.subtab.world).toBe('pops')
    expect(session.openId('p_card')).toBe(true)
    expect(session.getState().ui.scope).toMatchObject({ worldAgent: 'v_issuer', worldProduct: 'p_card' })
    session.stop()
  })

  it('an id the snapshot does not carry stays, and says so', async () => {
    const { server, session } = await scene()
    session.setSection('books')
    session.setSubtab('books', 'movements')
    session.setWorldAgent('v_scheme')
    const ui = session.getState().ui
    const calls = server.calls.length

    expect(session.openParty('v_gone')).toBe(false)
    let st = session.getState()
    expect(st.ui).toEqual(ui)
    expect(st.linkNotice).toBe('v_gone is not in the snapshot: no party has that id.')
    const line = st.logs.logs[st.logs.logs.length - 1]
    expect(line).toMatchObject({ event: null, data: null, tone: 'warning', text: st.linkNotice })

    // A product id is not a party.
    expect(session.openParty('p_card')).toBe(false)
    expect(session.getState().linkNotice).toBe('p_card is not in the snapshot: no party has that id.')

    expect(session.openProduct('p_gone')).toBe(false)
    expect(session.getState().linkNotice).toBe('p_gone is not in the snapshot: no party or product has that id.')
    expect(session.openId('x_gone')).toBe(false)
    st = session.getState()
    expect(st.linkNotice).toBe('x_gone is not in the snapshot: no party or product has that id.')
    expect(st.ui).toEqual(ui)
    expect(takeFocus(session)).toBeNull()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a name every object carries is not an id of the snapshot', async () => {
    const { session } = await scene()
    const ui = session.getState().ui
    for (const id of ['constructor', '__proto__', 'toString', 'hasOwnProperty', 'valueOf', 'prototype', '']) {
      expect(session.openParty(id)).toBe(false)
      expect(session.openProduct(id)).toBe(false)
      expect(session.openId(id)).toBe(false)
    }
    expect(session.getState().ui).toEqual(ui)
    expect(takeFocus(session)).toBeNull()
    session.stop()
  })

  it('before the first snapshot nothing resolves', () => {
    const session = newSession(createServer())
    expect(session.getState().snapshot).toBeNull()
    expect(session.openParty('v_issuer')).toBe(false)
    expect(session.openProduct('p_card')).toBe(false)
    expect(session.getState().ui).toEqual(initialUi())
    expect(session.getState().linkNotice).toBe('p_card is not in the snapshot: no party or product has that id.')
  })
})

describe('links to the movements of a line', () => {
  it('Books: a product heading sets product; a ledger row sets product and ledger; the rest is All', async () => {
    const { server, session } = await scene()
    const before = fillEveryFilter(session)
    const calls = server.calls.length

    session.openBooksMovements({ product: 'p_card' })
    let st = session.getState()
    expect(st.ui.section).toBe('books')
    expect(st.ui.subtab).toEqual({ world: 'summary', books: 'movements', accounts: 'balances' })
    // Every Books filter is All, text and tick bounds empty; product is set.
    // The filters of the other views, and every scope, are untouched.
    expectScope(session, before, filterKeys('books'), { 'f:books:product': 'p_card' })
    expect(takeFocus(session)).toBe('books-movements')

    session.setFilter('books', 'status', 'posted')
    session.setFilter('books', 'text', 'abc')
    session.openBooksMovements({ product: 'p_scheme', ledger: 'fee_receivable' })
    expectScope(session, before, filterKeys('books'), { 'f:books:product': 'p_scheme', 'f:books:ledger': 'fee_receivable' })
    expect(takeFocus(session)).toBe('books-movements')

    // A heading after a row: the ledger of the row does not linger.
    session.openBooksMovements({ product: 'p_card' })
    st = session.getState()
    expectScope(session, before, filterKeys('books'), { 'f:books:product': 'p_card' })
    expect(st.linkNotice).toBeNull()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('Accounts: product, container, holder and claim as the row names them; the rest is All', async () => {
    const { server, session } = await scene()
    const before = fillEveryFilter(session)
    const calls = server.calls.length

    session.openAccountsMovements({ product: 'p_card', container: 'customer_funds', holder: 'pop_a', claim: 'settlement' })
    const st = session.getState()
    expect(st.ui.section).toBe('accounts')
    expect(st.ui.subtab).toEqual({ world: 'summary', books: 'ledgers', accounts: 'movements' })
    expectScope(session, before, filterKeys('accounts'), {
      'f:accounts:product': 'p_card',
      'f:accounts:container': 'customer_funds',
      'f:accounts:holder': 'pop_a',
      'f:accounts:claim': 'settlement',
    })
    expect(takeFocus(session)).toBe('accounts-movements')

    // A row that names no holder and no claim: both are All again.
    session.openAccountsMovements({ product: 'p_scheme', container: 'scheme_vault' })
    expectScope(session, before, filterKeys('accounts'), { 'f:accounts:product': 'p_scheme', 'f:accounts:container': 'scheme_vault' })

    // A product heading: product alone, also for a built-in container.
    session.openAccountsMovements({ product: 'pop_a' })
    expectScope(session, before, filterKeys('accounts'), { 'f:accounts:product': 'pop_a' })
    expect(takeFocus(session)).toBe('accounts-movements')
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a link may set a value no held row carries: the filter holds it', async () => {
    const { session } = await scene()
    session.openBooksMovements({ product: 'p_nothing_held', ledger: 'no_such_ledger' })
    expect(session.getState().ui.scope).toEqual({ 'f:books:product': 'p_nothing_held', 'f:books:ledger': 'no_such_ledger' })
    // The lines the list holds are still held.
    expect(session.getState().logs.books.length).toBeGreaterThan(0)
    session.stop()
  })
})

describe('the jumps of a selected product', () => {
  it('Pipeline with product set to that product; the rest is All', async () => {
    const { session } = await scene()
    const before = fillEveryFilter(session)
    session.openPipelineForProduct('p_card')
    expect(session.getState().ui.section).toBe('pipeline')
    expectScope(session, before, filterKeys('pipeline'), { 'f:pipeline:product': 'p_card' })
    expect(takeFocus(session)).toBe('pipeline')
    session.stop()
  })

  it('Books / Ledgers scoped to that product; the Movements filters stay', async () => {
    const { session } = await scene()
    session.setSubtab('books', 'movements')
    const before = fillEveryFilter(session)
    session.openBooksLedgers('p_card')
    expect(session.getState().ui.section).toBe('books')
    expect(session.getState().ui.subtab.books).toBe('ledgers')
    expectScope(session, before, [], { booksProduct: 'p_card' })
    expect(takeFocus(session)).toBe('books-ledgers')
    session.stop()
  })

  it('Accounts / Balances scoped to that product, the Pop selector back on its default', async () => {
    const { session } = await scene()
    session.setSubtab('accounts', 'movements')
    const before = fillEveryFilter(session)
    session.openAccountsBalances('p_card')
    expect(session.getState().ui.section).toBe('accounts')
    expect(session.getState().ui.subtab.accounts).toBe('balances')
    expectScope(session, before, ['accountsPop'], { accountsProduct: 'p_card' })
    expect(takeFocus(session)).toBe('accounts-balances')
    session.stop()
  })
})

describe('invoice links and the Messages drill-through', () => {
  it('an open invoice: selected at once, scope on its creditor, further filters All, nothing requested', async () => {
    const { server, session } = await scene()
    session.setSection('pipeline')
    const before = fillEveryFilter(session)
    const calls = server.calls.length

    const going = session.openInvoice('inv_fee_1')
    const st = session.getState()
    expect(st.ui.section).toBe('obligations')
    expect(st.ui.selected.obligation).toBe('inv_fee_1')
    expectScope(session, before, filterKeys('obligations'), {
      obligationsAgent: 'v_scheme',
      obligationsRole: 'creditor',
      obligationsQueue: 'issued',
    })
    expect(obligationStatus(st)).toBe('open')
    expect(await going).toBe(true)
    expect(takeFocus(session)).toBe('obligations')
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('the status switch moves only as far as the row needs', async () => {
    const { session } = await scene()
    const cases: ['open' | 'closed' | 'all', string, 'open' | 'closed' | 'all'][] = [
      // An open row.
      ['open', 'inv_fee_1', 'open'],
      ['closed', 'inv_fee_1', 'open'],
      ['all', 'inv_fee_1', 'all'],
      // A closed row of retained history.
      ['open', 'inv_c3', 'closed'],
      ['closed', 'inv_c3', 'closed'],
      ['all', 'inv_c3', 'all'],
    ]
    for (const [from, invoice, to] of cases) {
      session.setObligationStatus(from)
      session.setSection('messages')
      await settle()
      expect(await session.openInvoice(invoice)).toBe(true)
      const st = session.getState()
      expect([from, invoice, obligationStatus(st)]).toEqual([from, invoice, to])
      expect(st.ui.section).toBe('obligations')
      expect(st.ui.selected.obligation).toBe(invoice)
      // Open is the absent key.
      expect('obligationsStatus' in st.ui.scope).toBe(to !== 'open')
      await settle()
    }
    session.stop()
  })

  it('a closed row held from history: selected at once, on its own creditor', async () => {
    const { server, session } = await scene()
    session.setSection('books')
    const before = fillEveryFilter(session)
    session.setObligationStatus('all')
    await settle()
    const calls = server.calls.length

    const going = session.openInvoice('inv_c3')
    const st = session.getState()
    expect(st.ui.section).toBe('obligations')
    expect(st.ui.selected.obligation).toBe('inv_c3')
    expectScope(session, before, filterKeys('obligations'), {
      obligationsStatus: 'all',
      obligationsAgent: 'v_issuer',
      obligationsRole: 'creditor',
      obligationsQueue: 'issued',
    })
    expect(await going).toBe(true)
    expect(takeFocus(session)).toBe('obligations')
    // All was shown and kept current: the link asks for nothing.
    await settle()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('a link that moves the switch from Open to Closed reads the closed rows again', async () => {
    const { server, session } = await scene()
    // Since connect the server retained two more closed invoices.
    server.records.push(invoiceRec(12, 5, 'inv_c4', { payable: false }))
    const reads = closedReads(server).length
    expect(await session.openInvoice('inv_c3')).toBe(true)
    expect(obligationStatus(session.getState())).toBe('closed')
    await settle()
    expect(closedReads(server)).toHaveLength(reads + 1)
    expect(closedObligations(session.getState()).map((o) => o.invoice_id)).toContain('inv_c4')
    expect(session.getState().ui.selected.obligation).toBe('inv_c3')
    session.stop()
  })

  it('an invoice not among the rows held: one read, then the closed row is selected', async () => {
    const { server, session } = await scene()
    session.setSection('messages')
    // Closed after the connect read: the rows held do not have it.
    server.records.push(invoiceRec(12, 5, 'inv_late'), resolutionRec(13, 5, 'inv_late'))
    const held = holdClosedReads(server)
    const reads = closedReads(server).length

    const going = session.openInvoice('inv_late')
    await settle()
    // Nothing is decided while the read is in flight.
    expect(session.getState().ui.section).toBe('messages')
    expect(session.getState().linkNotice).toBeNull()
    expect(takeFocus(session)).toBeNull()
    expect(held).toHaveLength(1)

    held[0].answer()
    expect(await going).toBe(true)
    const st = session.getState()
    expect(st.ui.section).toBe('obligations')
    expect(st.ui.selected.obligation).toBe('inv_late')
    expect(obligationStatus(st)).toBe('closed')
    expect(takeFocus(session)).toBe('obligations')
    await settle()
    // One read decided it; the switch moving to Closed asks for no second.
    expect(closedReads(server)).toHaveLength(reads + 1)
    session.stop()
  })

  it('a read sent before the link does not decide a miss: the link reads once more', async () => {
    const { server, session } = await scene()
    session.setSection('messages')
    const held = holdClosedReads(server)
    // A read is in flight when the invoice closes at the server. Its answer
    // was built before that.
    void session.readClosedObligations()
    await settle()
    const builtBefore = { body: historyResponse(server, held[0].call.query) }
    server.records.push(invoiceRec(12, 5, 'inv_just_closed'), resolutionRec(13, 5, 'inv_just_closed'))

    const going = session.openInvoice('inv_just_closed')
    const missing = session.openInvoice('inv_nowhere')
    await settle()
    expect(held).toHaveLength(1)
    held[0].answer(builtBefore)
    await settle()
    // Nothing is said yet: the read that may say it is the next one, and both
    // links share it.
    expect(session.getState().linkNotice).toBeNull()
    expect(session.getState().ui.section).toBe('messages')
    expect(held).toHaveLength(2)

    held[1].answer()
    expect(await going).toBe(true)
    expect(await missing).toBe(false)
    await settle()
    // The miss came last: it leaves the operator where the first link led.
    const st = session.getState()
    expect(st.ui.section).toBe('obligations')
    expect(st.ui.selected.obligation).toBe('inv_just_closed')
    expect(st.linkNotice).toBe('No obligation matches inv_nowhere: it is not open and retained history does not hold it.')
    expect(held).toHaveLength(2)
    session.stop()
  })

  it('no match: one read, then it stays and says so', async () => {
    const { server, session } = await scene()
    session.setSection('pipeline')
    session.select('obligation', 'inv_sd_1')
    session.setFilter('obligations', 'category', 'fee')
    const ui = session.getState().ui
    const calls = server.calls.length

    expect(await session.openInvoice('inv_nowhere')).toBe(false)
    const st = session.getState()
    expect(st.ui).toEqual(ui)
    expect(st.linkNotice).toBe('No obligation matches inv_nowhere: it is not open and retained history does not hold it.')
    expect(notices(session)).toContain(st.linkNotice)
    expect(takeFocus(session)).toBeNull()
    expect(server.calls.slice(calls).map((c) => `${c.method} ${c.path}`)).toEqual(['GET /history/events'])
    expect(closedReads(server)).toContain(server.calls[calls])
    session.stop()
  })

  it('no match because the read failed, or because no stream is live: the sentence says which', async () => {
    const { server, session } = await scene()
    server.handlers['GET /history/events'] = () => ({ status: 503, body: {} })
    expect(await session.openInvoice('inv_nowhere')).toBe(false)
    expect(session.getState().linkNotice).toBe(
      'No obligation matches inv_nowhere: it is not open, and closed obligations could not be read (GET /history/events returned HTTP 503).',
    )
    delete server.handlers['GET /history/events']

    session.exit()
    const calls = server.calls.length
    expect(await session.openInvoice('inv_nowhere')).toBe(false)
    expect(session.getState().linkNotice).toBe(
      'No obligation matches inv_nowhere: it is not open, and closed obligations are not read while no stream is live.',
    )
    // Rows already held still open without a stream, and send nothing.
    expect(await session.openInvoice('inv_c1')).toBe(true)
    expect(session.getState().ui.selected.obligation).toBe('inv_c1')
    expect(await session.openInvoice('inv_sd_1')).toBe(true)
    expect(session.getState().ui.selected.obligation).toBe('inv_sd_1')
    await settle()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('the world is replaced while the read is in flight: the link of the old world does nothing', async () => {
    const { server, session, es } = await scene()
    session.setSection('messages')
    const held = holdClosedReads(server)
    const going = session.openInvoice('inv_nowhere')
    await settle()
    es.emit({
      event: 'world_restarted',
      data: { world_generation: 1, snapshot: makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0 }) },
      seq: 12,
    })
    expect(await going).toBe(false)
    held[0].answer()
    await settle()
    const st = session.getState()
    expect(st.ui.section).toBe('messages')
    expect(st.linkNotice).toBeNull()
    expect(notices(session).some((t) => t.includes('inv_nowhere'))).toBe(false)
    expect(takeFocus(session)).toBeNull()
    session.stop()
  })

  it('drill-through by invoice_id selects an open row or a closed retained row', async () => {
    const { session, messageId } = await scene()
    session.setSection('messages')
    expect(await session.drillToObligation(messageId('m-open'))).toBe(true)
    expect(session.getState().ui.selected.obligation).toBe('inv_fee_1')
    expect(obligationStatus(session.getState())).toBe('open')
    expect(takeFocus(session)).toBe('obligations')

    // The message names a closed invoice. Its demand id has an open invoice,
    // which is another invoice and is not selected.
    session.setSection('messages')
    expect(await session.drillToObligation(messageId('m-closed'))).toBe(true)
    const st = session.getState()
    expect(st.ui.section).toBe('obligations')
    expect(st.ui.selected.obligation).toBe('inv_c3')
    expect(obligationStatus(st)).toBe('closed')
    expect(st.ui.scope).toMatchObject({ obligationsAgent: 'v_issuer', obligationsRole: 'creditor', obligationsQueue: 'issued' })
    expect(takeFocus(session)).toBe('obligations')
    session.stop()
  })

  it('drill-through by settlement_demand_id: an open invoice of the demand, else its latest closed one', async () => {
    const { session, messageId } = await scene()
    session.setObligationStatus('all')
    await settle()
    session.setSection('messages')
    expect(await session.drillToObligation(messageId('m-open-demand'))).toBe(true)
    expect(session.getState().ui.selected.obligation).toBe('inv_sd_1')

    session.setSection('messages')
    expect(await session.drillToObligation(messageId('m-closed-demand'))).toBe(true)
    // Two closed invoices share the demand: the one issued last.
    expect(session.getState().ui.selected.obligation).toBe('inv_c2')
    expect(obligationStatus(session.getState())).toBe('all')
    session.stop()
  })

  it('a drill-through that misses names the message, stays in Messages and sets the notice', async () => {
    const { session, es, messageId } = await scene()
    es.emit({ event: 'operator_message_event', data: { tick_id: 5, ...message('m-gone', { invoice_id: 'inv_nowhere' }) }, seq: 12 })
    es.emit({ event: 'operator_message_event', data: { tick_id: 5, ...message('m-none') }, seq: 13 })
    await settle()
    session.setSection('messages')

    expect(await session.drillToObligation(messageId('m-gone'))).toBe(false)
    expect(session.getState().linkNotice).toBe(
      'message m-gone: no obligation matches inv_nowhere: it is not open and retained history does not hold it.',
    )
    expect(await session.drillToObligation(messageId('m-none'))).toBe(false)
    expect(session.getState().linkNotice).toBe('message m-none: no obligation matches (no correlation id)')
    expect(session.getState().ui.section).toBe('messages')
    expect(takeFocus(session)).toBeNull()
    session.stop()
  })
})

describe('a closed row held while Open is shown is read again before the link navigates', () => {
  // Spec 60 §Web client filters and World layout, Obligations: closed rows
  // outside retention are not shown. Under Open the closed rows held are those
  // of the connect read, however old. §Web client, Sections: when no matching
  // obligation is found, the page stays in Messages and says so.

  /** The server now retains ticks `from` and later, and the world moved on
   *  one tick. Under Open no read follows the snapshot. */
  async function pruneBelow(server: MockServer, es: MockEventSource, from: number): Promise<void> {
    server.records = server.records.filter((r) => r.tick_id >= from)
    server.snapshot = makeSnapshot({ tick_id: 6, last_event_seq: 12 })
    es.emit({ event: 'tick_committed', data: { tick_id: 6, inter_tick_wait_ms: 0 }, seq: 12 })
    es.emit({ event: 'state_snapshot', data: server.snapshot, seq: 13 })
    await settle()
  }

  it('still retained: nothing moves while the read is in flight, then the row is selected, for one read', async () => {
    const { server, session } = await scene()
    session.setSection('messages')
    expect(obligationStatus(session.getState())).toBe('open')
    expect(closedObligations(session.getState()).map((o) => o.invoice_id)).toContain('inv_c3')
    const held = holdClosedReads(server)
    const calls = server.calls.length

    const going = session.openInvoice('inv_c3')
    await settle()
    // The row is of the connect read: the link waits for what the server
    // retains now.
    expect(held).toHaveLength(1)
    let st = session.getState()
    expect(st.ui.section).toBe('messages')
    expect(obligationStatus(st)).toBe('open')
    expect(st.ui.selected.obligation).toBeNull()
    expect(st.linkNotice).toBeNull()
    expect(takeFocus(session)).toBeNull()

    held[0].answer()
    expect(await going).toBe(true)
    st = session.getState()
    expect(st.ui.section).toBe('obligations')
    expect(st.ui.selected.obligation).toBe('inv_c3')
    expect(obligationStatus(st)).toBe('closed')
    expect(takeFocus(session)).toBe('obligations')
    await settle()
    // Exactly one request after the click: the read. The switch moving to
    // Closed asks for no second one.
    expect(held).toHaveLength(1)
    expect(server.calls.slice(calls)).toEqual([held[0].call])
    expect(closedReads(server)).toContain(held[0].call)
    session.stop()
  })

  it('pruned since the connect read: the link stays, the switch stays on Open, and it says so', async () => {
    const { server, session, es } = await scene()
    session.setSection('pipeline')
    session.select('obligation', 'inv_sd_1')
    const reads = closedReads(server).length
    // The invoice event of `inv_c3` was of tick 4. Its paid resolution, of
    // tick 5, is still retained: alone it makes no row.
    await pruneBelow(server, es, 5)
    expect(closedReads(server)).toHaveLength(reads)
    // The rows held still have it.
    expect(closedObligations(session.getState()).map((o) => o.invoice_id)).toContain('inv_c3')
    const ui = session.getState().ui

    expect(await session.openInvoice('inv_c3')).toBe(false)
    const st = session.getState()
    expect(st.ui).toEqual(ui)
    expect(st.ui.section).toBe('pipeline')
    expect(obligationStatus(st)).toBe('open')
    expect(st.ui.selected.obligation).toBe('inv_sd_1')
    expect(st.linkNotice).toBe('No obligation matches inv_c3: it is not open and retained history does not hold it.')
    expect(notices(session)).toContain(st.linkNotice)
    expect(takeFocus(session)).toBeNull()
    expect(closedReads(server)).toHaveLength(reads + 1)
    // The read also brought the rows up to date.
    expect(closedObligations(st)).toEqual([])
    session.stop()
  })

  it('a drill-through to a pruned invoice stays in Messages and says so', async () => {
    const { server, session, es, messageId } = await scene()
    session.setSection('messages')
    await pruneBelow(server, es, 5)
    const ui = session.getState().ui

    expect(await session.drillToObligation(messageId('m-closed'))).toBe(false)
    const st = session.getState()
    expect(st.ui).toEqual(ui)
    expect(st.ui.section).toBe('messages')
    expect(obligationStatus(st)).toBe('open')
    expect(st.linkNotice).toBe(
      'message m-closed: no obligation matches inv_c3: it is not open and retained history does not hold it.',
    )
    expect(notices(session)).toContain(st.linkNotice)
    expect(takeFocus(session)).toBeNull()
    session.stop()
  })

  it('by demand id: the latest closed invoice of the demand the server still retains', async () => {
    const { server, session, es, messageId } = await scene()
    session.setSection('messages')
    // `inv_c2` (tick 4) was the latest closed invoice of the demand at
    // connect. The server has pruned it and closed a newer one since.
    server.records.push(
      invoiceRec(14, 6, 'inv_c9', { invoice_category: 'settlement_demand', settlement_demand_id: 'sd_net', fee_id: null }),
      resolutionRec(15, 6, 'inv_c9'),
    )
    await pruneBelow(server, es, 5)

    expect(await session.drillToObligation(messageId('m-closed-demand'))).toBe(true)
    expect(session.getState().ui.selected.obligation).toBe('inv_c9')
    expect(obligationStatus(session.getState())).toBe('closed')
    session.stop()
  })

  it('a read that fails keeps the rows held: the link navigates, and the state says the read failed', async () => {
    const { server, session } = await scene()
    session.setSection('messages')
    const reads = closedReads(server).length
    server.handlers['GET /history/events'] = () => ({ status: 503, body: {} })

    expect(await session.openInvoice('inv_c3')).toBe(true)
    const st = session.getState()
    expect(st.ui.section).toBe('obligations')
    expect(st.ui.selected.obligation).toBe('inv_c3')
    expect(obligationStatus(st)).toBe('closed')
    expect(st.closed.status).toBe('failed')
    expect(st.linkNotice).toBeNull()
    expect(takeFocus(session)).toBe('obligations')
    await settle()
    expect(closedReads(server)).toHaveLength(reads + 1)
    session.stop()
  })

  it('the stream is lost while the read is in flight: the row as last read, and nothing more is sent', async () => {
    const { server, session, es } = await scene()
    session.setSection('messages')
    const held = holdClosedReads(server)
    const going = session.openInvoice('inv_c3')
    await settle()
    const calls = server.calls.length

    es.fail()
    expect(await going).toBe(true)
    expect(session.getState().conn).toBe('waiting')
    expect(session.getState().ui.selected.obligation).toBe('inv_c3')
    expect(obligationStatus(session.getState())).toBe('closed')
    held[0].answer()
    await settle()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('while Closed or All is shown the rows follow every tick: the link asks for nothing', async () => {
    for (const status of ['closed', 'all'] as const) {
      const { server, session } = await scene()
      session.setObligationStatus(status)
      await settle()
      session.setSection('messages')
      const calls = server.calls.length
      void session.openInvoice('inv_c3')
      // At once, before any answer could arrive.
      expect(session.getState().ui.section).toBe('obligations')
      expect(session.getState().ui.selected.obligation).toBe('inv_c3')
      await settle()
      expect(server.calls).toHaveLength(calls)
      session.stop()
    }
  })
})

describe('the answer of a read does not move an operator who has moved on', () => {
  // Spec 60 §In-app links: a link moves the operator. An invoice link whose
  // invoice is not among the rows held waits for the closed-obligation read.

  const DROPPED = 'dropped: the section or sub-tab was changed while closed obligations were read'

  /** In Messages, the read held, a link waiting on it for `invoice`. */
  async function waiting(invoice: string, records?: HistoryRecord[]) {
    const s = await scene()
    s.session.setSection('messages')
    if (records) s.server.records.push(...records)
    const held = holdClosedReads(s.server)
    const going = s.session.openInvoice(invoice)
    await settle()
    expect(held).toHaveLength(1)
    return { ...s, held, going }
  }

  const late = [invoiceRec(12, 5, 'inv_late'), resolutionRec(13, 5, 'inv_late')]

  it('a section change while the read is in flight: the link is dropped, and Logs says so', async () => {
    const { session, held, going } = await waiting('inv_late', late)
    session.setSection('books')
    const ui = session.getState().ui

    held[0].answer()
    expect(await going).toBe(false)
    await settle()
    const st = session.getState()
    expect(st.ui).toEqual(ui)
    expect(st.ui.section).toBe('books')
    expect(st.ui.selected.obligation).toBeNull()
    expect(obligationStatus(st)).toBe('open')
    expect(takeFocus(session)).toBeNull()
    expect(st.linkNotice).toBeNull()
    expect(notices(session)).toContain(`link to inv_late ${DROPPED}`)
    // The read itself was written: the row is there for the next link.
    expect(closedObligations(st).map((o) => o.invoice_id)).toContain('inv_late')
    session.stop()
  })

  it('a sub-tab change counts too, also one of another section', async () => {
    const { session, held, going } = await waiting('inv_late', late)
    session.setSubtab('books', 'movements')
    held[0].answer()
    expect(await going).toBe(false)
    expect(session.getState().ui.section).toBe('messages')
    expect(takeFocus(session)).toBeNull()
    expect(session.getState().linkNotice).toBeNull()
    expect(notices(session)).toContain(`link to inv_late ${DROPPED}`)
    session.stop()
  })

  it('leaving and coming back is still a move', async () => {
    const { session, held, going } = await waiting('inv_late', late)
    session.setSection('logs')
    session.setSection('messages')
    held[0].answer()
    expect(await going).toBe(false)
    expect(session.getState().ui.section).toBe('messages')
    expect(takeFocus(session)).toBeNull()
    session.stop()
  })

  it('a miss is not said to an operator who has moved on: Logs only', async () => {
    const { session, held, going } = await waiting('inv_nowhere')
    session.setSection('accounts')
    held[0].answer()
    expect(await going).toBe(false)
    await settle()
    expect(session.getState().ui.section).toBe('accounts')
    expect(session.getState().linkNotice).toBeNull()
    expect(notices(session)).toContain(`link to inv_nowhere ${DROPPED}`)
    expect(notices(session).some((t) => t.startsWith('No obligation matches'))).toBe(false)
    session.stop()
  })

  it('a link that navigates at once is a move of the operator: its focus request stays its own', async () => {
    const { session, held, going } = await waiting('inv_late', late)
    expect(session.openParty('pop_a')).toBe(true)
    held[0].answer()
    expect(await going).toBe(false)
    const st = session.getState()
    expect(st.ui.section).toBe('world')
    expect(st.ui.subtab.world).toBe('pops')
    expect(st.ui.selected.obligation).toBeNull()
    expect(st.linkNotice).toBeNull()
    expect(takeFocus(session)).toBe('world-pops')
    expect(notices(session)).toContain(`link to inv_late ${DROPPED}`)
    session.stop()
  })

  it('a closed row waiting to be read again is dropped the same way', async () => {
    const { session, held, going } = await waiting('inv_c3')
    session.setSection('logs')
    held[0].answer()
    expect(await going).toBe(false)
    const st = session.getState()
    expect(st.ui.section).toBe('logs')
    expect(obligationStatus(st)).toBe('open')
    expect(st.ui.selected.obligation).toBeNull()
    expect(takeFocus(session)).toBeNull()
    expect(notices(session)).toContain(`link to inv_c3 ${DROPPED}`)
    session.stop()
  })

  it('a dropped drill-through names its message', async () => {
    const { server, session, messageId } = await scene()
    session.setSection('messages')
    const held = holdClosedReads(server)
    const byInvoice = session.drillToObligation(messageId('m-closed'))
    const byDemand = session.drillToObligation(messageId('m-closed-demand'))
    await settle()
    session.setSection('world')
    held[0].answer()
    expect(await byInvoice).toBe(false)
    expect(await byDemand).toBe(false)
    expect(session.getState().ui.section).toBe('world')
    expect(session.getState().linkNotice).toBeNull()
    expect(notices(session)).toContain(`message m-closed: link to inv_c3 ${DROPPED}`)
    expect(notices(session)).toContain(`message m-closed-demand: link to sd_net ${DROPPED}`)
    session.stop()
  })

  it('a dropped link asks for no further read', async () => {
    const { server, session } = await scene()
    session.setSection('messages')
    const held = holdClosedReads(server)
    // A read sent before the link: a miss would be decided by one more.
    void session.readClosedObligations()
    const going = session.openInvoice('inv_nowhere')
    await settle()
    session.setSection('pipeline')
    held[0].answer()
    await settle()
    expect(held).toHaveLength(1)
    expect(await going).toBe(false)
    session.stop()
  })

  it('filters, selections, scopes, Dismiss and the section already shown are no move: the link navigates', async () => {
    const { session, held, going } = await waiting('inv_late', late)
    session.setSection('messages')
    session.setSubtab('books', 'ledgers')
    session.setFilter('messages', 'text', 'x')
    session.setScope('booksProduct', 'p_card')
    session.select('message', null)
    session.select('pipeline', null)
    session.dismissLinkNotice()
    held[0].answer()
    expect(await going).toBe(true)
    expect(session.getState().ui.section).toBe('obligations')
    expect(session.getState().ui.selected.obligation).toBe('inv_late')
    expect(takeFocus(session)).toBe('obligations')
    expect(notices(session).some((t) => t.includes('dropped'))).toBe(false)
    session.stop()
  })
})

describe('the focus request and the link notice', () => {
  const links: [string, (session: Session) => unknown, FocusTarget][] = [
    ['openParty (vendor)', (s) => s.openParty('v_scheme'), 'world-agents'],
    ['openParty (Pop)', (s) => s.openParty('pop_a'), 'world-pops'],
    ['openProduct', (s) => s.openProduct('p_card'), 'world-agents'],
    ['openId', (s) => s.openId('p_scheme'), 'world-agents'],
    ['openBooksMovements', (s) => s.openBooksMovements({ product: 'p_card' }), 'books-movements'],
    ['openAccountsMovements', (s) => s.openAccountsMovements({ product: 'p_card' }), 'accounts-movements'],
    ['openPipelineForProduct', (s) => s.openPipelineForProduct('p_card'), 'pipeline'],
    ['openBooksLedgers', (s) => s.openBooksLedgers('p_card'), 'books-ledgers'],
    ['openAccountsBalances', (s) => s.openAccountsBalances('p_card'), 'accounts-balances'],
    ['openInvoice (open)', (s) => s.openInvoice('inv_fee_1'), 'obligations'],
    ['openInvoice (closed, held)', (s) => s.openInvoice('inv_c1'), 'obligations'],
  ]

  for (const [name, open, target] of links) {
    it(`${name}: tells listeners at once, sets one request for ${target}, clears the notice`, async () => {
      const server = createServer({ snapshot: makeSnapshot({ tick_id: 5, last_event_seq: 11 }), records: linkRecords() })
      // The coalesced notification is 10 s away: a listener call here is the
      // link's own.
      const { session } = await connect(server, { notifyDelayMs: 10_000 })
      session.setObligationStatus('all')
      await settle()
      session.setSection('logs')
      session.openParty('v_gone')
      expect(session.getState().linkNotice).not.toBeNull()
      const calls = server.calls.length
      const seen: SessionState[] = []
      const unsubscribe = session.subscribe(() => seen.push(session.getState()))

      void open(session)
      // Synchronously: before any timer or promise could run.
      expect(seen).toHaveLength(1)
      expect(seen[0].ui.section).not.toBe('logs')
      expect(seen[0].linkNotice).toBeNull()
      // The request is for that target only, and is taken once.
      for (const other of FOCUS_TARGETS) if (other !== target) expect(session.consumeFocus(other)).toBe(false)
      expect(session.consumeFocus(target)).toBe(true)
      expect(session.consumeFocus(target)).toBe(false)
      // Taking it changes no state.
      expect(session.getState()).toBe(seen[0])

      // The same link again asks for focus again, also when nothing moved.
      void open(session)
      expect(seen).toHaveLength(2)
      expect(session.consumeFocus(target)).toBe(true)
      await settle()
      // A link is navigation: it sent nothing.
      expect(server.calls).toHaveLength(calls)
      unsubscribe()
      session.stop()
      session.flush()
    })
  }

  it('a request nobody took is spent when the operator changes section or sub-tab', async () => {
    const { session } = await scene()
    session.openBooksMovements({ product: 'p_card' })
    session.setSection('world')
    session.setSection('books')
    expect(takeFocus(session)).toBeNull()

    session.openParty('pop_a')
    session.setSubtab('world', 'agents')
    session.setSubtab('world', 'pops')
    expect(takeFocus(session)).toBeNull()

    // Selecting, filtering and scoping are not navigation: the request stays.
    session.openPipelineForProduct('p_card')
    session.setFilter('pipeline', 'text', 'x')
    session.select('pipeline', null)
    session.setScope('booksProduct', 'p_card')
    expect(takeFocus(session)).toBe('pipeline')
    session.stop()
  })

  it('the link notice: set by a miss, cleared by Dismiss, by a section change and by a link that works', async () => {
    const { session } = await scene()
    const states: SessionState[] = []
    const unsubscribe = session.subscribe(() => states.push(session.getState()))

    session.dismissLinkNotice()
    expect(states).toHaveLength(0)

    session.openParty('v_gone')
    expect(states).toHaveLength(1)
    expect(states[0].linkNotice).toMatch(/^v_gone is not in the snapshot/)
    session.dismissLinkNotice()
    expect(states).toHaveLength(2)
    expect(session.getState().linkNotice).toBeNull()

    session.openProduct('p_gone')
    session.setSection('logs')
    expect(session.getState().linkNotice).toBeNull()
    // The sentence stays in Logs.
    expect(notices(session).filter((t) => t.includes('is not in the snapshot'))).toHaveLength(2)

    session.openParty('v_gone')
    session.openParty('v_issuer')
    expect(session.getState().linkNotice).toBeNull()

    // Filters, selections and sub-tabs of the view the operator stayed on
    // leave the sentence where it is.
    session.openParty('v_gone')
    session.setFilter('logs', 'text', 'x')
    session.setSubtab('books', 'movements')
    expect(session.getState().linkNotice).not.toBeNull()
    unsubscribe()
    session.stop()
  })
})

describe('filters and links without a live stream', () => {
  it('stay available after Exit and send nothing', async () => {
    // Spec 60 §Web client, Shell: commands are disabled while no stream is
    // live. Filters, links and the status switch are client-local.
    const { server, session } = await scene()
    session.exit()
    const calls = server.calls.length

    session.setFilter('pipeline', 'text', 'fee')
    session.setFilter('logs', 'tickFrom', '4')
    session.clearFilters('logs')
    expect(session.getState().ui.scope).toEqual({ 'f:pipeline:text': 'fee' })

    expect(session.openParty('pop_a')).toBe(true)
    expect(takeFocus(session)).toBe('world-pops')
    expect(session.openProduct('p_card')).toBe(true)
    session.selectWorldProduct('p_other')
    session.setWorldAgent('v_scheme')
    expect(session.getState().ui.scope).toMatchObject({ worldAgent: 'v_scheme', worldPop: 'pop_a' })
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()

    session.openBooksMovements({ product: 'p_card', ledger: 'fee_receivable' })
    expect(session.getState().ui.subtab.books).toBe('movements')
    session.openAccountsMovements({ product: 'p_card' })
    expect(session.getState().ui.section).toBe('accounts')
    session.openPipelineForProduct('p_card')
    expect(session.getState().ui.scope['f:pipeline:product']).toBe('p_card')
    expect(session.getState().ui.scope['f:pipeline:text']).toBeUndefined()
    session.openBooksLedgers('p_card')
    session.openAccountsBalances('p_card')
    expect(takeFocus(session)).toBe('accounts-balances')

    // The switch moves; the rows read before Exit are what it shows.
    const read = session.getState().closed
    session.setObligationStatus('all')
    expect(obligationStatus(session.getState())).toBe('all')
    expect(session.getState().closed).toBe(read)
    expect(closedObligations(session.getState()).map((o) => o.invoice_id)).toEqual(['inv_c1', 'inv_c2', 'inv_c3'])

    expect(session.openParty('v_gone')).toBe(false)
    expect(session.getState().linkNotice).not.toBeNull()
    session.dismissLinkNotice()
    await settle()
    expect(session.getState().conn).toBe('exited')
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })
})

describe('a world reset', () => {
  it('clears the closed rows, the link notice, every filter, the status switch and the World selections', async () => {
    const { session, es } = await scene()
    fillEveryFilter(session)
    session.setObligationStatus('all')
    session.selectWorldProduct('p_scheme')
    session.setScope('worldCounterparty', 'pop_a')
    session.setSubtab('world', 'agents')
    await settle()
    await session.openInvoice('inv_c1')
    session.openParty('v_gone')
    expect(session.getState().closed.records.length).toBeGreaterThan(0)
    expect(session.getState().linkNotice).not.toBeNull()
    const resets = session.getState().resetCount

    es.emit({
      event: 'world_restarted',
      data: { world_generation: 1, snapshot: makeSnapshot({ tick_id: 0, world_generation: 1, last_event_seq: 0 }) },
      seq: 12,
    })
    await settle()
    const st = session.getState()
    expect(st.resetCount).toBe(resets + 1)
    expect(st.closed).toEqual({ status: 'none', records: [], retainedFromTick: null, error: null })
    expect(closedObligations(st)).toEqual([])
    expect(st.linkNotice).toBeNull()
    // The section stays; everything else of the view state is as at the start.
    expect(st.ui).toEqual(initialUi('obligations'))
    expect(st.ui.scope).toEqual({})
    expect(obligationStatus(st)).toBe('open')
    expect(takeFocus(session)).toBeNull()
    session.stop()
  })
})
