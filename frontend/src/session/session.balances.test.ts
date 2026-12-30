// Handoff 96 criteria 6, 7 and 9, store side: the link that opens Accounts /
// Balances on one row (spec 60 §Gate actions and container kinds, Container
// kinds: backing cash, a Pop's cash in hand, bank claim and instrument
// balance; §In-app links).
//
// `openBalancesRow` is one call: section, sub-tab, the two Balances scopes,
// the row to show, and where keyboard focus lands. It sends nothing. The row
// is client view state in `ui.scope.accountsRow`; it is marked until the
// Balances product or Pop scope changes, and a world reset clears it.
//
// The ids below are fixture data of an invented world.

import { beforeEach, describe, expect, it } from 'vitest'
import { backingCashTarget, instrumentBalanceTarget, popCashTarget, popClaimTarget, rowKey } from '../containers'
import { FILTER_VIEWS, filterKey, filterKeys } from '../filters'
import type { FilterView } from '../filters'
import { initialUi } from './session'
import type { Session } from './session'
import {
  MockEventSource,
  connect,
  createServer,
  holdClosedReads,
  invoiceRec,
  makeSnapshot,
  newSession,
  resolutionRec,
  settle,
} from '../test/harness'
import type { ContainerRow, FocusTarget, SessionState, Snapshot } from '../types'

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

const notices = (session: Session): string[] =>
  session
    .getState()
    .logs.logs.filter((e) => e.event === null)
    .map((e) => e.text)

const scopeOf = (session: Session) => session.getState().ui.scope

function row(productId: string, containerRef: string, extra: Partial<ContainerRow> = {}): ContainerRow {
  return {
    product_id: productId,
    container_ref: containerRef,
    pop_id: null,
    holder_id: null,
    claim_ref: null,
    path: `[Container][${productId}][${containerRef}]`,
    currency: 'USD',
    is_sink: false,
    current_balance: 100,
    ...extra,
  }
}

const ROWS = {
  popCash: row('pop_a', 'pop_cash'),
  bankCash: row('p_bank', 'custodian_cash_container'),
  claimPop: row('p_bank', 'deposit_container', { pop_id: 'pop_a', holder_id: 'pop_a', claim_ref: 'own_funds' }),
  claimFees: row('p_bank', 'deposit_container', { holder_id: 'p_card', claim_ref: 'fees' }),
  issuerCash: row('p_card', 'customer_funds_cash_container'),
  balance: row('p_card', 'customer_funds_container', { pop_id: 'pop_a', holder_id: 'pop_a' }),
}

/** The harness world with a bank added: the Pop keeps its money there. */
function bankWorld(overrides: Partial<Snapshot> = {}): Snapshot {
  const base = makeSnapshot()
  return makeSnapshot({
    vendors: {
      ...base.vendors,
      v_bank: {
        vendor_id: 'v_bank',
        vendor_label: 'Bank One',
        operational: true,
        products: { p_bank: { product_id: 'p_bank', product_class: 'CustodianProduct', accepting_onboard: true, accepting_transact: true } },
      },
    },
    pops: { pop_a: { ...base.pops?.pop_a, custodian_product_id: 'p_bank', custodian_vendor_id: 'v_bank' } },
    containers: Object.values(ROWS),
    ...overrides,
  })
}

async function scene(snapshot: Snapshot = bankWorld()) {
  const server = createServer({ snapshot })
  const { session, es } = await connect(server)
  return { server, session, es }
}

/** Every filter of every view set to something, plus scopes of other kinds. */
function fillScopes(session: Session): Record<string, string> {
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
  })
  for (const [key, value] of Object.entries(set)) session.setScope(key, value)
  expect(scopeOf(session)).toEqual(set)
  return set
}

/** The scope after a link: `before`, less the keys of `cleared`, plus `set`. */
function expectScope(session: Session, before: Record<string, string>, cleared: string[], set: Record<string, string>): void {
  const expected: Record<string, string> = { ...before }
  for (const key of cleared) delete expected[key]
  Object.assign(expected, set)
  expect(scopeOf(session)).toEqual(expected)
}

const KEY = rowKey(ROWS.claimPop)

beforeEach(() => MockEventSource.reset())

describe('openBalancesRow: one navigation to Accounts / Balances', () => {
  it('sets the section, the sub-tab, the product, the Pop and the row, and asks for focus on Balances', async () => {
    const { session } = await scene()
    session.setSection('world')
    session.setSubtab('accounts', 'movements')
    const before = fillScopes(session)

    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    const ui = session.getState().ui
    expect(ui.section).toBe('accounts')
    expect(ui.subtab.accounts).toBe('balances')
    // Every other scope and every filter is as it was: the Accounts /
    // Movements filters included.
    expectScope(session, before, [], { accountsProduct: 'p_bank', accountsPop: 'pop_a', accountsRow: KEY })
    for (const key of filterKeys('accounts')) expect(scopeOf(session)[key]).toBe(before[key])
    expect(takeFocus(session)).toBe('accounts-balances')
    // The other sub-tabs and every selection stay.
    expect(ui.subtab).toEqual({ ...initialUi('world').subtab, accounts: 'balances' })
    expect(ui.selected).toEqual(initialUi('world').selected)
    session.stop()
  })

  it('a target with no Pop removes the Pop scope; one with no row removes the row', async () => {
    const { session } = await scene()
    const before = fillScopes(session)
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    expect(scopeOf(session)).toMatchObject({ accountsProduct: 'p_bank', accountsPop: 'pop_a', accountsRow: KEY })

    // Backing cash: the product and the row, no Pop.
    const cash = rowKey(ROWS.bankCash)
    session.openBalancesRow({ productId: 'p_bank', row: cash })
    expectScope(session, before, ['accountsPop'], { accountsProduct: 'p_bank', accountsRow: cash })
    expect('accountsPop' in scopeOf(session)).toBe(false)

    // Several rows answer the link: the product and the Pop, no row.
    session.openBalancesRow({ productId: 'p_card', popId: 'pop_a' })
    expectScope(session, before, [], { accountsProduct: 'p_card', accountsPop: 'pop_a' })
    expect('accountsRow' in scopeOf(session)).toBe(false)

    // The product alone.
    session.openBalancesRow({ productId: 'p_scheme' })
    expectScope(session, before, ['accountsPop'], { accountsProduct: 'p_scheme' })
    expect('accountsRow' in scopeOf(session)).toBe(false)
    expect(takeFocus(session)).toBe('accounts-balances')
    session.stop()
  })

  it('keys given as undefined or empty are removed, not stored', async () => {
    const { session } = await scene()
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    session.openBalancesRow({ productId: 'p_bank', popId: undefined, row: undefined })
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank' })
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    session.openBalancesRow({ productId: 'p_bank', popId: '', row: '' })
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank' })
    session.stop()
  })

  it('tells listeners at once, sets one request for Balances, clears the link notice, sends nothing', async () => {
    const server = createServer({ snapshot: bankWorld() })
    // The coalesced notification is 10 s away: a listener call here is the link's own.
    const { session } = await connect(server, { notifyDelayMs: 10_000 })
    session.setSection('logs')
    session.openParty('v_gone')
    expect(session.getState().linkNotice).not.toBeNull()
    const calls = server.calls.length
    const seen: SessionState[] = []
    const unsubscribe = session.subscribe(() => seen.push(session.getState()))

    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    // Synchronously: before any timer or promise could run.
    expect(seen).toHaveLength(1)
    expect(seen[0].ui.section).toBe('accounts')
    expect(seen[0].ui.scope.accountsRow).toBe(KEY)
    expect(seen[0].linkNotice).toBeNull()
    for (const other of FOCUS_TARGETS) if (other !== 'accounts-balances') expect(session.consumeFocus(other)).toBe(false)
    expect(session.consumeFocus('accounts-balances')).toBe(true)
    expect(session.consumeFocus('accounts-balances')).toBe(false)
    // Taking the request changes no state.
    expect(session.getState()).toBe(seen[0])

    // The same link again asks for focus again, also when nothing moved.
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    expect(seen).toHaveLength(2)
    expect(session.consumeFocus('accounts-balances')).toBe(true)
    await settle()
    expect(server.calls).toHaveLength(calls)
    unsubscribe()
    session.stop()
    session.flush()
  })

  it('a request nobody took is spent when the operator changes section or sub-tab', async () => {
    const { session } = await scene()
    session.openBalancesRow({ productId: 'p_bank', row: rowKey(ROWS.bankCash) })
    session.setSection('world')
    session.setSection('accounts')
    expect(takeFocus(session)).toBeNull()

    session.openBalancesRow({ productId: 'p_bank', row: rowKey(ROWS.bankCash) })
    session.setSubtab('accounts', 'movements')
    session.setSubtab('accounts', 'balances')
    expect(takeFocus(session)).toBeNull()
    // The row asked for is still the row shown: leaving Balances keeps it.
    expect(scopeOf(session).accountsRow).toBe(rowKey(ROWS.bankCash))
    session.stop()
  })

  it('counts as a move of the operator: an invoice link still waiting for its read is dropped', async () => {
    const { server, session } = await scene()
    session.setSection('messages')
    server.records.push(invoiceRec(1, 5, 'inv_late'), resolutionRec(2, 5, 'inv_late'))
    const held = holdClosedReads(server)
    const going = session.openInvoice('inv_late')
    await settle()
    expect(held).toHaveLength(1)

    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    const ui = session.getState().ui
    held[0].answer()
    expect(await going).toBe(false)
    await settle()
    // The late answer moved nobody: Balances, its row and its focus request stay.
    expect(session.getState().ui).toEqual(ui)
    expect(session.getState().ui.section).toBe('accounts')
    expect(session.getState().ui.selected.obligation).toBeNull()
    expect(notices(session).some((text) => text.startsWith('link to inv_late dropped'))).toBe(true)
    expect(takeFocus(session)).toBe('accounts-balances')
    session.stop()
  })

  it('does not look the ids up: the product, the Pop and the row are stored as given', async () => {
    const { session } = await scene()
    session.openBalancesRow({ productId: 'p_ghost', popId: 'pop_ghost', row: 'no such row' })
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_ghost', accountsPop: 'pop_ghost', accountsRow: 'no such row' })
    expect(session.getState().linkNotice).toBeNull()
    session.stop()
  })
})

describe('openBalancesRow needs no live stream', () => {
  it('before the first connect: the view state moves and nothing is requested', () => {
    const server = createServer({ snapshot: bankWorld() })
    const session = newSession(server)
    expect(session.getState().conn).toBe('idle')
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    const ui = session.getState().ui
    expect(ui.section).toBe('accounts')
    expect(ui.subtab.accounts).toBe('balances')
    expect(ui.scope).toEqual({ accountsProduct: 'p_bank', accountsPop: 'pop_a', accountsRow: KEY })
    expect(takeFocus(session)).toBe('accounts-balances')
    expect(server.calls).toHaveLength(0)
    expect(MockEventSource.instances).toHaveLength(0)
    session.stop()
  })

  it('after the stream is lost and after Exit: the last frame stays and the link still navigates', async () => {
    const { server, session, es } = await scene()
    es.fail()
    await settle()
    expect(session.getState().conn).not.toBe('live')
    const calls = server.calls.length
    session.openBalancesRow({ productId: 'p_bank', row: rowKey(ROWS.bankCash) })
    expect(session.getState().ui.section).toBe('accounts')
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank', accountsRow: rowKey(ROWS.bankCash) })
    expect(takeFocus(session)).toBe('accounts-balances')
    expect(server.calls).toHaveLength(calls)

    session.exit()
    await settle()
    expect(session.getState().conn).toBe('exited')
    const after = server.calls.length
    session.setSection('logs')
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    expect(session.getState().ui.section).toBe('accounts')
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank', accountsPop: 'pop_a', accountsRow: KEY })
    expect(takeFocus(session)).toBe('accounts-balances')
    await settle()
    expect(server.calls).toHaveLength(after)
    expect(session.getState().conn).toBe('exited')
    session.stop()
  })
})

describe('the links of spec 60 §Container kinds, target and navigation together', () => {
  it('backing cash: Balances on the custodian product, on its one cash row, with no Pop scope', async () => {
    const { session } = await scene()
    session.setScope('accountsPop', 'pop_a')
    session.openBalancesRow(backingCashTarget(session.getState().snapshot, 'p_bank'))
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank', accountsRow: rowKey(ROWS.bankCash) })
    session.stop()
  })

  it('backing cash with several cash rows: Balances stays on the product and no row is marked', async () => {
    const { session } = await scene(bankWorld({ containers: [...Object.values(ROWS), row('p_bank', 'reserve')] }))
    session.openBalancesRow({ productId: 'p_card', popId: 'pop_a', row: rowKey(ROWS.balance) })
    session.openBalancesRow(backingCashTarget(session.getState().snapshot, 'p_bank'))
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank' })
    session.stop()
  })

  it("a Pop's cash in hand: Balances on that Pop's cash-in-hand row", async () => {
    const { session } = await scene()
    const target = popCashTarget(session.getState().snapshot, 'pop_a')
    expect(target).not.toBeNull()
    if (target) session.openBalancesRow(target)
    expect(scopeOf(session)).toEqual({ accountsProduct: 'pop_a', accountsRow: rowKey(ROWS.popCash) })
    session.stop()
  })

  it("a Pop's bank claim: Balances on the custodian product with the Pop scope set to that Pop", async () => {
    const { session } = await scene()
    const target = popClaimTarget(session.getState().snapshot, 'pop_a')
    expect(target).not.toBeNull()
    if (target) session.openBalancesRow(target)
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank', accountsPop: 'pop_a', accountsRow: KEY })
    session.stop()
  })

  it('an instrument balance: Balances on that instrument with the Pop scope set to that Pop', async () => {
    const { session } = await scene()
    const target = instrumentBalanceTarget(session.getState().snapshot, 'pop_a', 'p_card')
    expect(target).not.toBeNull()
    if (target) session.openBalancesRow(target)
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_card', accountsPop: 'pop_a', accountsRow: rowKey(ROWS.balance) })
    session.stop()
  })

  it('an instrument with no balance row of that Pop has no target: there is nothing to open', async () => {
    // The instrument keeps no row for that Pop (no balance container).
    const { session } = await scene(bankWorld({ containers: Object.values(ROWS).filter((r) => r !== ROWS.balance) }))
    expect(instrumentBalanceTarget(session.getState().snapshot, 'pop_a', 'p_card')).toBeNull()
    // The Pop's other two stocks keep their targets in that world.
    expect(popCashTarget(session.getState().snapshot, 'pop_a')).not.toBeNull()
    expect(popClaimTarget(session.getState().snapshot, 'pop_a')).not.toBeNull()
    session.stop()
  })

  it('the row key of a marked row is the same after the next snapshot', async () => {
    const { server, session, es } = await scene()
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    const next = bankWorld({
      tick_id: 6,
      last_event_seq: 1,
      containers: Object.values(ROWS).map((r) => ({ ...r, current_balance: 5, movement_count: 3 })),
    })
    server.snapshot = next
    es.emit({ event: 'state_snapshot', data: next, seq: 2 })
    await settle()
    expect(session.getState().snapshot?.tick_id).toBe(6)
    // A tick changes no view state: the same row is still the one shown.
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank', accountsPop: 'pop_a', accountsRow: KEY })
    const marked = (session.getState().snapshot?.containers ?? []).filter((r) => rowKey(r) === scopeOf(session).accountsRow)
    expect(marked).toHaveLength(1)
    expect(marked[0]).toMatchObject({ product_id: 'p_bank', holder_id: 'pop_a', claim_ref: 'own_funds', current_balance: 5 })
    session.stop()
  })
})

describe('openHolder: the holder a Balances row names (spec 60 §Container kinds, Links)', () => {
  /** One id names a vendor and, under another vendor, a product that holds a claim. */
  function twinWorld(overrides: Partial<Snapshot> = {}): Snapshot {
    const base = bankWorld()
    return bankWorld({
      vendors: {
        ...base.vendors,
        twin: { vendor_id: 'twin', vendor_label: 'Twin', operational: true, products: {} },
        v_host: { vendor_id: 'v_host', products: { twin: { product_id: 'twin' } } },
      },
      ...overrides,
    })
  }

  it("a Pop opens that Pop's World view", async () => {
    const { session } = await scene()
    session.setSection('accounts')
    expect(session.openHolder('pop_a')).toBe(true)
    const ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('pops')
    expect(ui.scope).toEqual({ worldPop: 'pop_a' })
    expect(takeFocus(session)).toBe('world-pops')
    session.stop()
  })

  it('a product opens Agents with its vendor and that product selected', async () => {
    const { session } = await scene()
    session.setSection('accounts')
    session.setScope('worldCounterparty', 'pop_a')
    expect(session.openHolder('p_card')).toBe(true)
    const ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('agents')
    // The gate panel opens on that product, with no counterparty chosen.
    expect(ui.scope).toEqual({ worldAgent: 'v_issuer', worldProduct: 'p_card' })
    expect(takeFocus(session)).toBe('world-agents')
    session.stop()
  })

  it('a holder product whose id a vendor also carries opens the product, not that vendor', async () => {
    const { session } = await scene(twinWorld())
    session.setSection('accounts')
    expect(session.openHolder('twin')).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'v_host', worldProduct: 'twin' })
    expect(takeFocus(session)).toBe('world-agents')
    // The detail-pane holder link of handoff 94 is as it was: a party first.
    expect(session.openId('twin')).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'twin' })
    session.stop()
  })

  it('a holder product whose id is also the mal_id opens the product', async () => {
    const { session } = await scene(twinWorld({ mal: { mal_id: 'twin', mal_label: 'Market' } }))
    expect(session.openHolder('twin')).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'v_host', worldProduct: 'twin' })
    session.stop()
  })

  it('an id that is a Pop and a product opens the Pop', async () => {
    const base = bankWorld()
    const { session } = await scene(bankWorld({ pops: { ...base.pops, p_card: { pop_id: 'p_card' } } }))
    expect(session.openHolder('p_card')).toBe(true)
    expect(session.getState().ui.subtab.world).toBe('pops')
    expect(session.getState().ui.scope).toEqual({ worldPop: 'p_card' })
    session.stop()
  })

  /** The link landed on World / Pops with that Pop, and on nothing of Agents. */
  function expectPop(session: Session, popId: string): void {
    const ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('pops')
    expect(ui.scope).toEqual({ worldPop: popId })
    expect(session.getState().linkNotice).toBeNull()
    expect(takeFocus(session)).toBe('world-pops')
  }

  it('a Pop whose id a vendor also carries opens the Pop, not that vendor', async () => {
    // `twin` is a vendor (and a product of another vendor) in `twinWorld`.
    const base = twinWorld()
    const { session } = await scene(twinWorld({ pops: { ...base.pops, twin: { pop_id: 'twin', pop_label: 'Twin Pop' } } }))
    session.setSection('accounts')
    expect(session.openHolder('twin')).toBe(true)
    expectPop(session, 'twin')
    // The other links of that id are as they were: a party link and the
    // detail-pane holder link open the vendor, a product link the product.
    expect(session.openParty('twin')).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldPop: 'twin', worldAgent: 'twin' })
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.openHolder('twin')).toBe(true)
    expect(session.getState().ui.subtab.world).toBe('pops')
    expect(session.openId('twin')).toBe(true)
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope).toEqual({ worldPop: 'twin', worldAgent: 'twin' })
    expect(session.openProduct('twin')).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldPop: 'twin', worldAgent: 'v_host', worldProduct: 'twin' })
    session.stop()
  })

  it('a Pop whose id only a vendor carries (no product of that id) opens the Pop', async () => {
    const base = bankWorld()
    const { session } = await scene(bankWorld({ pops: { ...base.pops, v_bank: { pop_id: 'v_bank' } } }))
    session.setSection('accounts')
    expect(session.openHolder('v_bank')).toBe(true)
    expectPop(session, 'v_bank')
    session.stop()
  })

  it('a Pop whose id is also the mal_id opens the Pop, not MAL', async () => {
    const base = bankWorld()
    const { session } = await scene(
      bankWorld({ mal: { mal_id: 'shared', mal_label: 'Market' }, pops: { ...base.pops, shared: { pop_id: 'shared' } } }),
    )
    session.setSection('accounts')
    expect(session.openHolder('shared')).toBe(true)
    expectPop(session, 'shared')
    // A party link of that id still opens `MAL`.
    expect(session.openParty('shared')).toBe(true)
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope).toEqual({ worldPop: 'shared', worldAgent: 'shared' })
    session.stop()
  })

  it('a Pop whose id a vendor, a product and MAL all carry opens the Pop', async () => {
    const base = twinWorld()
    const { session } = await scene(
      twinWorld({ mal: { mal_id: 'twin', mal_label: 'Market' }, pops: { ...base.pops, twin: { pop_id: 'twin' } } }),
    )
    // A product and a counterparty chosen on Agents are left as they are.
    session.setScope('worldAgent', 'v_host')
    session.setScope('worldProduct', 'twin')
    session.setScope('worldCounterparty', 'pop_a')
    expect(session.openHolder('twin')).toBe(true)
    const ui = session.getState().ui
    expect(ui.subtab.world).toBe('pops')
    expect(ui.scope).toEqual({ worldAgent: 'v_host', worldProduct: 'twin', worldCounterparty: 'pop_a', worldPop: 'twin' })
    expect(takeFocus(session)).toBe('world-pops')
    session.stop()
  })

  it('a Pop id every object has is read as an own key of the Pop map only', async () => {
    const base = bankWorld()
    const pops: NonNullable<Snapshot['pops']> = { ...base.pops }
    Object.defineProperty(pops, 'constructor', { value: { pop_id: 'constructor' }, enumerable: true, configurable: true, writable: true })
    const { session } = await scene(bankWorld({ pops }))
    expect(session.openHolder('constructor')).toBe(true)
    expectPop(session, 'constructor')
    // Not a Pop of the snapshot: the usual notice, and the view stays.
    const ui = session.getState().ui
    expect(session.openHolder('toString')).toBe(false)
    expect(session.getState().linkNotice).toBe('toString is not in the snapshot: no party or product has that id.')
    expect(session.getState().ui).toEqual(ui)
    session.stop()
  })

  it('an id that is neither a Pop nor a product resolves as any id does', async () => {
    const { session } = await scene()
    // A vendor, and `MAL`: the party.
    expect(session.openHolder('v_bank')).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'v_bank' })
    const mal = session.getState().snapshot?.mal?.mal_id as string
    expect(typeof mal).toBe('string')
    expect(session.openHolder(mal)).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldAgent: mal })
    session.stop()
  })

  it('an id the snapshot does not carry stays, says so, and asks for no focus', async () => {
    const { server, session } = await scene()
    session.setSection('accounts')
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    expect(takeFocus(session)).toBe('accounts-balances')
    const ui = session.getState().ui
    const calls = server.calls.length
    for (const id of ['p_ghost', 'constructor', '__proto__', '']) {
      expect(session.openHolder(id)).toBe(false)
      expect(session.getState().linkNotice).toBe(`${id} is not in the snapshot: no party or product has that id.`)
      expect(session.getState().ui).toEqual(ui)
    }
    expect(takeFocus(session)).toBeNull()
    await settle()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('needs no live stream and no snapshot', async () => {
    const idle = newSession(createServer({ snapshot: bankWorld() }))
    expect(idle.openHolder('pop_a')).toBe(false)
    expect(idle.getState().ui).toEqual(initialUi())
    idle.stop()

    const { server, session, es } = await scene()
    es.fail()
    await settle()
    expect(session.getState().conn).not.toBe('live')
    const calls = server.calls.length
    expect(session.openHolder('p_card')).toBe(true)
    expect(session.getState().ui.scope).toEqual({ worldAgent: 'v_issuer', worldProduct: 'p_card' })
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })
})

describe('the row mark ends when the Balances scope changes', () => {
  it('openAccountsBalances (the product jump of handoffs 94 and 95) clears the row and the Pop', async () => {
    const { session } = await scene()
    const before = fillScopes(session)
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    session.setSection('world')

    session.openAccountsBalances('p_bank')
    expect(session.getState().ui.section).toBe('accounts')
    expect(session.getState().ui.subtab.accounts).toBe('balances')
    expectScope(session, before, ['accountsPop'], { accountsProduct: 'p_bank' })
    expect('accountsRow' in scopeOf(session)).toBe(false)
    // The filters of Accounts / Movements are untouched by it too.
    for (const key of filterKeys('accounts')) expect(scopeOf(session)[key]).toBe(before[key])
    expect(takeFocus(session)).toBe('accounts-balances')
    session.stop()
  })

  it('changing the Balances product or Pop selector removes the row', async () => {
    const { session } = await scene()
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    session.setScope('accountsProduct', 'p_card')
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_card', accountsPop: 'pop_a' })

    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    session.setScope('accountsPop', 'pop_b')
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank', accountsPop: 'pop_b' })

    // A selector returned to its default is a change too.
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    session.setScope('accountsPop', undefined)
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank' })
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    session.setScope('accountsProduct', undefined)
    expect(scopeOf(session)).toEqual({ accountsPop: 'pop_a' })
    session.stop()
  })

  it('a selector set to the value it already has changes nothing, the row included', async () => {
    const { session } = await scene()
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    const state = session.getState()
    session.setScope('accountsProduct', 'p_bank')
    session.setScope('accountsPop', 'pop_a')
    expect(session.getState()).toBe(state)
    expect(scopeOf(session).accountsRow).toBe(KEY)
    session.stop()
  })

  it('no other selector, filter, section or selection removes it', async () => {
    const { session } = await scene()
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    session.setScope('booksProduct', 'p_card')
    session.setScope('worldAgent', 'v_scheme')
    session.selectWorldProduct('p_scheme')
    session.setScope('worldPop', 'pop_a')
    session.setFilter('accounts', 'product', 'p_card')
    session.setFilter('accounts', 'holder', 'pop_a')
    session.clearFilters('accounts')
    session.setFilter('books', 'text', 'x')
    session.setSection('books')
    session.setSubtab('accounts', 'movements')
    session.select('accounts', 3)
    session.setFlowHops(4)
    expect(scopeOf(session)).toMatchObject({ accountsProduct: 'p_bank', accountsPop: 'pop_a', accountsRow: KEY })

    // Nor does a link to another view, or one to Accounts / Movements.
    session.openParty('pop_a')
    session.openProduct('p_card')
    session.openBooksLedgers('p_card')
    session.openAccountsMovements({ product: 'p_bank', container: 'deposit_container', holder: 'pop_a', claim: 'own_funds' })
    session.openFlow('money', 5)
    expect(scopeOf(session)).toMatchObject({ accountsProduct: 'p_bank', accountsPop: 'pop_a', accountsRow: KEY })
    session.stop()
  })

  it('the row can be removed by itself, leaving the product and the Pop', async () => {
    const { session } = await scene()
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    session.setScope('accountsRow', undefined)
    expect(scopeOf(session)).toEqual({ accountsProduct: 'p_bank', accountsPop: 'pop_a' })
    session.stop()
  })
})

describe('the filters of Accounts / Movements are untouched', () => {
  it('openBalancesRow and openAccountsBalances leave every filter of every view as it was', async () => {
    const { session } = await scene()
    const before = fillScopes(session)
    const filters = (Object.keys(FILTER_VIEWS) as FilterView[]).flatMap((view) => filterKeys(view))
    expect(filters).toContain(filterKey('accounts', 'product'))
    expect(filters).toContain(filterKey('accounts', 'holder'))

    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    for (const key of filters) expect(scopeOf(session)[key]).toBe(before[key])
    session.openBalancesRow({ productId: 'p_bank' })
    for (const key of filters) expect(scopeOf(session)[key]).toBe(before[key])
    session.openAccountsBalances('p_card')
    for (const key of filters) expect(scopeOf(session)[key]).toBe(before[key])
    session.stop()
  })
})

describe('a world reset', () => {
  it('clears the row with every other selector, and the focus request', async () => {
    const { session, es } = await scene()
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    const resets = session.getState().resetCount

    es.emit({
      event: 'world_restarted',
      data: { world_generation: 1, snapshot: bankWorld({ tick_id: 0, world_generation: 1, last_event_seq: 0 }) },
      seq: 1,
    })
    await settle()
    const st = session.getState()
    expect(st.resetCount).toBe(resets + 1)
    // The section stays; the row, the product and the Pop are gone.
    expect(st.ui).toEqual(initialUi('accounts'))
    expect(st.ui.scope).toEqual({})
    expect(takeFocus(session)).toBeNull()
    session.stop()
  })

  it('a reconnect after server_shutdown clears it too', async () => {
    const { server, session, es } = await scene()
    session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: KEY })
    es.emit({ event: 'server_shutdown', data: { reason: 'reload', reconnect_after_ms: 60_000, will_restart: true }, seq: 1 })
    es.fail()
    await settle()
    expect(session.getState().conn).not.toBe('live')
    // The last frame stays visible while the server is away: the row with it.
    expect(scopeOf(session).accountsRow).toBe(KEY)
    const resets = session.getState().resetCount

    server.snapshot = bankWorld({ tick_id: 0, last_event_seq: 0 })
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
    expect(session.getState().resetCount).toBe(resets + 1)
    expect(scopeOf(session)).toEqual({})
    session.stop()
  })
})
