// Accounts section (handoff 93 criterion 10; spec 60 View D, §Scope selectors,
// §Books and Accounts) and its handoff 94 additions: the Movements filters
// (criteria 2 and 7; spec 60 §Web client filters and World layout) and the
// links from Balances to Movements (criterion 9; spec 60 §In-app links,
// Accounts). The ids below are fixture data of an invented world.

import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { filterKey } from '../filters'
import { NO_ROW_SELECTED } from '../format'
import { SCOPE_ALL } from '../scope'
import { SessionContext } from '../session/context'
import { LINE_CAP } from '../session/session'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, rec, settle } from '../test/harness'
import type { ContainerRow, Envelope, Snapshot } from '../types'
import { Accounts } from './Accounts'

const money = (amount: string, currency = 'USD') => ({ amount, currency })

const PATH_CARD_A = '[Container][p_card][Customer][pop_a]'
const PATH_CARD_B = '[Container][p_card][Customer][pop_b]'
const PATH_CARD_OWN = '[Container][Own-Funds][v_issuer]'
const PATH_SCHEME = '[Vault][p_scheme]'
const PATH_BANK_POP = '[Deposits][p_bank][pop_a]'
const PATH_BANK_ISSUER = '[Deposits][p_bank][p_card]'
const PATH_POP_CASH = '[Cash][pop_a]'
const PATH_MAL = '[Sink][MAL_X]<b>literal</b>'
const PATH_BARE = '[Bare][p_bare]'

/** Rows of every kind the section shows: Pop-scoped, unscoped, custodian
 *  claims with `holder_id` / `claim_ref`, the Pop and MAL built-in containers
 *  carried as products of their own, and a row with almost no fields. */
function containers(): ContainerRow[] {
  return [
    {
      agent_id: 'v_issuer',
      product_id: 'p_card',
      container_ref: 'customer_funds',
      pop_id: 'pop_a',
      path: PATH_CARD_A,
      currency: 'USD',
      is_sink: false,
      current_balance: 9000,
      opening_balance: 500,
      scheduled_total: 12.5,
      scheduled_count: 2,
      movement_net: money('8800.00'),
      movement_count: 12,
    },
    {
      agent_id: 'v_issuer',
      product_id: 'p_card',
      container_ref: 'customer_funds',
      pop_id: 'pop_b',
      path: PATH_CARD_B,
      currency: 'USD',
      is_sink: false,
      current_balance: 321.5,
      movement_net: money('300.00'),
      movement_count: 3,
    },
    {
      agent_id: 'v_issuer',
      product_id: 'p_card',
      container_ref: 'own_funds',
      pop_id: null,
      path: PATH_CARD_OWN,
      currency: 'USD',
      is_sink: false,
      current_balance: 15100.25,
      movement_net: money('100.25'),
      movement_count: 4,
    },
    {
      agent_id: 'v_scheme',
      product_id: 'p_scheme',
      container_ref: 'scheme_vault',
      pop_id: null,
      path: PATH_SCHEME,
      currency: 'USD',
      is_sink: false,
      current_balance: 777,
      movement_net: money('777.00'),
      movement_count: 3,
    },
    {
      agent_id: 'v_bank',
      product_id: 'p_bank',
      container_ref: 'deposits',
      pop_id: 'pop_a',
      holder_id: 'pop_a',
      claim_ref: 'pop_a_deposit',
      path: PATH_BANK_POP,
      currency: 'EUR',
      is_sink: false,
      current_balance: 40000,
      movement_net: money('1500.00', 'EUR'),
      movement_count: 2,
    },
    {
      agent_id: 'v_bank',
      product_id: 'p_bank',
      container_ref: 'deposits',
      pop_id: null,
      holder_id: 'p_card',
      claim_ref: 'settlement_claim',
      path: PATH_BANK_ISSUER,
      currency: 'EUR',
      is_sink: false,
      current_balance: 250,
      movement_net: money('250.00', 'EUR'),
      movement_count: 1,
    },
    {
      agent_id: 'pop_a',
      product_id: 'pop_a',
      container_ref: 'pop_cash',
      pop_id: null,
      path: PATH_POP_CASH,
      currency: 'USD',
      is_sink: false,
      current_balance: 10000,
      movement_net: money('-2000.00'),
      movement_count: 20,
    },
    {
      agent_id: 'MAL_X',
      product_id: 'MAL_X',
      container_ref: 'mal_sink_container',
      pop_id: null,
      path: PATH_MAL,
      currency: 'USD',
      is_sink: true,
      current_balance: 14000,
      movement_net: money('14000.00'),
      movement_count: 700,
    },
    { product_id: 'p_bare', container_ref: 'bare_ref', path: PATH_BARE },
  ]
}

const ALL_IDS = ['MAL_X', 'p_bank', 'p_bare', 'p_card', 'p_scheme', 'pop_a']

async function mount(snapshot: Snapshot = makeSnapshot({ containers: containers() })) {
  const server = createServer({ snapshot })
  const { session, es } = await connect(server)
  const view = render(
    <SessionContext.Provider value={session}>
      <Accounts />
    </SessionContext.Provider>,
  )
  return { server, session, es, view }
}

/** Deliver stream envelopes and let the store notify the page. */
async function emit(es: MockEventSource, ...envelopes: Envelope[]): Promise<void> {
  await act(async () => {
    for (const envelope of envelopes) es.emit(envelope)
    await settle()
  })
}

function productSelect(): HTMLSelectElement {
  return screen.getByRole('combobox', { name: 'Product' }) as HTMLSelectElement
}

function popSelect(): HTMLSelectElement | null {
  return screen.queryByRole('combobox', { name: 'Pop' }) as HTMLSelectElement | null
}

function optionValues(select: HTMLSelectElement): string[] {
  return [...select.options].map((o) => o.textContent ?? '')
}

function groupIds(): string[] {
  return screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent ?? '')
}

function paths(): string[] {
  return screen.getAllByTestId('container-row').map((row) => row.querySelector('[data-field="path"]')?.textContent ?? '')
}

function rowOf(path: string): HTMLElement {
  const row = screen.getByText(path).closest('[data-testid="container-row"]')
  if (!(row instanceof HTMLElement)) throw new Error(`no container row for ${path}`)
  return row
}

async function choose(select: HTMLSelectElement, label: string, session: Session): Promise<void> {
  await userEvent.selectOptions(select, label)
  await act(async () => {
    session.flush()
    await settle(1)
  })
}

// ---- Custodian claims (ADR-0008; spec 52 §Money storage; spec 60 §Scope
// selectors, Accounts / Balances). An invented world with two Pops, one
// issuer instrument and three custodian products.

const BANK_CASH = '[Container][p_bank][Cash]'
const BANK_ISSUER = '[Container][p_bank][Deposit][p_card]'
const BANK_POP_A = '[Container][p_bank][Deposit][pop_a][own_funds]'
const BANK_POP_B = '[Container][p_bank][Deposit][pop_b][own_funds]'
const BANK_POP_B_HOLDER = '[Container][p_bank][Deposit][pop_b][savings]'
const TRUST_CASH = '[Container][p_trust][Cash]'
const TRUST_POP_B = '[Container][p_trust][Deposit][pop_b][escrow]'
const CORR_CASH = '[Container][p_corr][Cash]'
const CORR_ISSUER = '[Container][p_corr][Deposit][p_card][fees]'
const CORR_STRANGER = '[Container][p_corr][Deposit][pop_gone][own_funds]'
const CASH_POP_A = '[Cash][pop_a]'
const CASH_POP_B = '[Cash][pop_b]'

function claimRow(product: string, path: string, extra: Partial<ContainerRow>): ContainerRow {
  return {
    agent_id: 'v_bank',
    product_id: product,
    container_ref: 'deposit_container',
    pop_id: null,
    holder_id: null,
    claim_ref: null,
    path,
    currency: 'USD',
    is_sink: false,
    current_balance: 100,
    opening_balance: 0,
    movement_net: money('100.00'),
    movement_count: 1,
    ...extra,
  }
}

/** The rows spec 52 §Money storage lists: custodian cash, one deposit row per
 *  `(holder_id, claim_ref)`, the Pops' own cash. A Pop claim names the Pop in
 *  `pop_id` and `holder_id`; an issuer claim names the instrument in
 *  `holder_id` with a null `pop_id`. One row names a Pop through `holder_id`
 *  alone. The order is not the display order. */
function claimContainers(): ContainerRow[] {
  return [
    claimRow('p_bank', BANK_POP_B_HOLDER, { holder_id: 'pop_b', claim_ref: 'savings', current_balance: null }),
    claimRow('p_bank', BANK_POP_B, { pop_id: 'pop_b', holder_id: 'pop_b', claim_ref: 'own_funds', current_balance: 222 }),
    // Two issuer claims that differ in nothing but `claim_ref`.
    claimRow('p_bank', BANK_ISSUER, { holder_id: 'p_card', claim_ref: 'settlement' }),
    claimRow('p_bank', BANK_ISSUER, { holder_id: 'p_card', claim_ref: 'fees' }),
    claimRow('p_bank', BANK_POP_A, { pop_id: 'pop_a', holder_id: 'pop_a', claim_ref: 'own_funds', current_balance: 111 }),
    claimRow('p_bank', BANK_CASH, { container_ref: 'custodian_cash_container', current_balance: 5000 }),
    // A custodian where one Pop is named, and only through `holder_id`.
    claimRow('p_trust', TRUST_CASH, { container_ref: 'custodian_cash_container' }),
    claimRow('p_trust', TRUST_POP_B, { holder_id: 'pop_b', claim_ref: 'escrow' }),
    // A custodian whose holders are not Pops: an instrument, and an id the
    // snapshot's Pops do not carry.
    claimRow('p_corr', CORR_CASH, { container_ref: 'custodian_cash_container' }),
    claimRow('p_corr', CORR_ISSUER, { holder_id: 'p_card', claim_ref: 'fees' }),
    claimRow('p_corr', CORR_STRANGER, { holder_id: 'pop_gone', claim_ref: 'own_funds' }),
    // The built-in cash of each Pop, carried as a product of its own.
    claimRow('pop_a', CASH_POP_A, { agent_id: 'pop_a', container_ref: 'pop_cash' }),
    claimRow('pop_b', CASH_POP_B, { agent_id: 'pop_b', container_ref: 'pop_cash' }),
  ]
}

function claimWorld(rows: ContainerRow[] = claimContainers()): Snapshot {
  const base = makeSnapshot()
  return makeSnapshot({
    containers: rows,
    // Listed out of sort order.
    pops: { pop_b: { pop_id: 'pop_b', pop_label: 'Pop B', pop_count: 10 }, pop_a: base.pops!.pop_a },
  })
}

/** `holder/claim` of every shown row, in display order; `-` for an absent tag. */
function claimTags(): string[] {
  const tag = (row: HTMLElement, field: string) =>
    (row.querySelector(`[data-field="${field}"]`)?.textContent ?? '-').replace(/^[a-z]+=/, '')
  return screen.getAllByTestId('container-row').map((row) => `${tag(row, 'holder_id')}/${tag(row, 'claim_ref')}`)
}

describe('Accounts / Balances with custodian claims', () => {
  beforeEach(() => MockEventSource.reset())

  it('offers every Pop a row names through pop_id or holder_id, and defaults to the first', async () => {
    const { session } = await mount(claimWorld())
    await choose(productSelect(), 'p_bank', session)
    // pop_b is named by one row through pop_id and by another through holder_id
    // alone: it is one option. The instrument that holds a claim is not a Pop.
    expect(optionValues(popSelect()!)).toEqual(['All Pops', 'pop_a', 'pop_b'])
    expect(popSelect()!.value).toBe('pop_a')

    // A product on which a Pop is named only through holder_id has the selector.
    await choose(productSelect(), 'p_trust', session)
    expect(optionValues(popSelect()!)).toEqual(['All Pops', 'pop_b'])
    expect(popSelect()!.value).toBe('pop_b')
    expect(paths()).toEqual([TRUST_CASH, TRUST_POP_B])
    session.stop()
  })

  it('shows the selected Pop, the rows that name no Pop and the issuer claims, and hides the other Pop', async () => {
    const { session } = await mount(claimWorld())
    await choose(productSelect(), 'p_bank', session)
    expect(popSelect()!.value).toBe('pop_a')
    // Custodian cash, both issuer claim rows, Pop A's deposit. Neither of
    // Pop B's rows: not the one named by pop_id, not the one named by holder_id.
    expect(paths()).toEqual([BANK_CASH, BANK_ISSUER, BANK_ISSUER, BANK_POP_A])
    expect(screen.queryByText(BANK_POP_B)).toBeNull()
    expect(screen.queryByText(BANK_POP_B_HOLDER)).toBeNull()

    await choose(popSelect()!, 'pop_b', session)
    expect(paths()).toEqual([BANK_CASH, BANK_ISSUER, BANK_ISSUER, BANK_POP_B, BANK_POP_B_HOLDER])
    expect(screen.queryByText(BANK_POP_A)).toBeNull()

    await choose(popSelect()!, 'All Pops', session)
    expect(paths()).toEqual([BANK_CASH, BANK_ISSUER, BANK_ISSUER, BANK_POP_A, BANK_POP_B, BANK_POP_B_HOLDER])
    // A scope selector hides rows, it does not drop them.
    await choose(popSelect()!, 'pop_a', session)
    expect(paths()).toEqual([BANK_CASH, BANK_ISSUER, BANK_ISSUER, BANK_POP_A])
    session.stop()
  })

  it('shows one row per (holder_id, claim_ref), each with its holder and claim', async () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { session } = await mount(claimWorld())
    await choose(productSelect(), 'p_bank', session)
    await choose(popSelect()!, 'All Pops', session)
    // Two rows that differ only in claim_ref are two rows, in snapshot order.
    expect(claimTags()).toEqual([
      '-/-',
      'p_card/settlement',
      'p_card/fees',
      'pop_a/own_funds',
      'pop_b/own_funds',
      'pop_b/savings',
    ])
    const issuerRows = screen.getAllByTestId('container-row').filter((row) => row.textContent?.includes(BANK_ISSUER))
    expect(issuerRows).toHaveLength(2)
    for (const row of issuerRows) {
      expect(row.querySelector('[data-field="holder_id"]')).toHaveTextContent('holder=p_card')
      // An issuer claim names no Pop.
      expect(row.querySelector('[data-field="pop_id"]')).toBeNull()
      expect(within(row).getByTestId('current-balance')).toHaveTextContent('100.00 USD')
    }
    // A Pop claim carries the Pop in both fields.
    const popClaim = rowOf(BANK_POP_A)
    expect(popClaim.querySelector('[data-field="pop_id"]')).toHaveTextContent('pop=pop_a')
    expect(popClaim.querySelector('[data-field="holder_id"]')).toHaveTextContent('holder=pop_a')
    expect(popClaim.querySelector('[data-field="claim_ref"]')).toHaveTextContent('claim=own_funds')
    // Custodian cash names no holder and no claim.
    const cash = rowOf(BANK_CASH)
    expect(cash.querySelector('[data-field="holder_id"]')).toBeNull()
    expect(cash.querySelector('[data-field="claim_ref"]')).toBeNull()
    expect(within(cash).getByTestId('current-balance')).toHaveTextContent('5,000.00 USD')
    // A row whose current_balance is null shows no balance figure.
    const noBalance = rowOf(BANK_POP_B_HOLDER)
    expect(within(noBalance).queryByTestId('current-balance')).toBeNull()
    expect(within(noBalance).getByTestId('movement-net')).toHaveTextContent('100.00 USD · n=1')

    // Each scope renders without a React key collision.
    await choose(popSelect()!, 'pop_a', session)
    await choose(productSelect(), 'All', session)
    expect(screen.getAllByTestId('container-row')).toHaveLength(claimContainers().length)
    expect(errors).not.toHaveBeenCalled()
    errors.mockRestore()
    session.stop()
  })

  it('has no Pop selector for a product whose holders are not Pops', async () => {
    const { session } = await mount(claimWorld())
    // First give the Pop scope a stored value on another product.
    await choose(productSelect(), 'p_bank', session)
    await choose(popSelect()!, 'pop_b', session)

    // An instrument id and an id that is not a Pop of the snapshot are never
    // treated as Pops: no selector, and every row is shown.
    await choose(productSelect(), 'p_corr', session)
    expect(popSelect()).toBeNull()
    expect(paths()).toEqual([CORR_CASH, CORR_ISSUER, CORR_STRANGER])
    expect(rowOf(CORR_STRANGER).querySelector('[data-field="holder_id"]')).toHaveTextContent('holder=pop_gone')
    session.stop()
  })

  it('has no Pop selector for the built-in cash of a Pop, which names no Pop', async () => {
    const { session } = await mount(claimWorld())
    await choose(productSelect(), 'p_bank', session)
    await choose(popSelect()!, 'pop_b', session)

    // The row is carried as a product of its own (product_id is the Pop id)
    // with null pop_id and holder_id: the product selector already scopes it.
    await choose(productSelect(), 'pop_a', session)
    expect(popSelect()).toBeNull()
    expect(paths()).toEqual([CASH_POP_A])
    const cash = rowOf(CASH_POP_A)
    expect(cash.querySelector('[data-field="container_ref"]')).toHaveTextContent('ref=pop_cash')
    expect(cash.querySelector('[data-field="pop_id"]')).toBeNull()
    expect(cash.querySelector('[data-field="holder_id"]')).toBeNull()

    // All shows every product's rows whatever Pop was chosen on one product.
    await choose(productSelect(), 'All', session)
    expect(popSelect()).toBeNull()
    expect(screen.getAllByTestId('container-row')).toHaveLength(claimContainers().length)
    expect(screen.getByText(BANK_POP_A)).toBeInTheDocument()
    expect(screen.getByText(BANK_POP_B_HOLDER)).toBeInTheDocument()
    session.stop()
  })

  it('follows the Pops of the snapshot: a holder is a Pop only while the snapshot carries that Pop', async () => {
    const { session, es } = await mount(claimWorld())
    await choose(productSelect(), 'p_trust', session)
    expect(optionValues(popSelect()!)).toEqual(['All Pops', 'pop_b'])

    // The same rows in a snapshot whose pops no longer carry pop_b: the holder
    // of that row is no Pop of this world, so the product has no Pop scope.
    const withoutPopB = claimWorld()
    delete withoutPopB.pops!.pop_b
    await emit(es, { event: 'state_snapshot', seq: 1, data: withoutPopB })
    expect(popSelect()).toBeNull()
    expect(paths()).toEqual([TRUST_CASH, TRUST_POP_B])

    // The Pop is back in the next snapshot, and so is the selector.
    await emit(es, { event: 'state_snapshot', seq: 2, data: claimWorld() })
    expect(optionValues(popSelect()!)).toEqual(['All Pops', 'pop_b'])
    session.stop()
  })
})

describe('Accounts', () => {
  beforeEach(() => MockEventSource.reset())

  it('has Balances and Movements sub-tabs, kept in the session store', async () => {
    const { session, view } = await mount()
    const bar = screen.getByRole('tablist', { name: 'Accounts sub-tabs' })
    const tabs = within(bar).getAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual(['Balances', 'Movements'])
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('region', { name: 'Container balances' })).toBeInTheDocument()
    expect(screen.queryByRole('listbox', { name: 'Accounts movements' })).toBeNull()

    await userEvent.click(tabs[1])
    expect(await screen.findByRole('listbox', { name: 'Accounts movements' })).toBeInTheDocument()
    // The other sub-tab is hidden, not merely scrolled out of view.
    expect(screen.queryByRole('region', { name: 'Container balances' })).toBeNull()
    expect(session.getState().ui.subtab.accounts).toBe('movements')

    // Leaving the section and returning shows the same sub-tab.
    view.unmount()
    render(
      <SessionContext.Provider value={session}>
        <Accounts />
      </SessionContext.Provider>,
    )
    expect(screen.getByRole('tab', { name: 'Movements' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('listbox', { name: 'Accounts movements' })).toBeInTheDocument()
    session.stop()
  })

  it('builds the product selector from the snapshot and scopes rows by All or one product', async () => {
    const { session } = await mount()
    // Vendor products united with containers[].product_id, sorted, after All.
    expect(optionValues(productSelect())).toEqual(['All', ...ALL_IDS])
    // Default: the first id in sort order.
    expect(productSelect().value).toBe('MAL_X')
    expect(groupIds()).toEqual(['MAL_X'])
    expect(paths()).toEqual([PATH_MAL])

    await choose(productSelect(), 'All', session)
    expect(groupIds()).toEqual(ALL_IDS)
    expect(screen.getAllByTestId('container-row')).toHaveLength(9)
    // Rows of one product are sorted by path.
    const card = screen.getByRole('region', { name: 'Containers of p_card' })
    expect(within(card).getAllByTestId('container-row').map((r) => r.querySelector('[data-field="path"]')?.textContent)).toEqual(
      [PATH_CARD_OWN, PATH_CARD_A, PATH_CARD_B],
    )

    await choose(productSelect(), 'p_scheme', session)
    expect(groupIds()).toEqual(['p_scheme'])
    expect(paths()).toEqual([PATH_SCHEME])
    expect(session.getState().ui.scope.accountsProduct).toBe('p_scheme')
    session.stop()
  })

  it('shows the Pop selector only for a product with Pop-scoped rows and filters by it', async () => {
    const { session } = await mount()
    // The default product has no Pop-scoped row: no second selector.
    expect(popSelect()).toBeNull()
    await choose(productSelect(), 'All', session)
    expect(popSelect()).toBeNull()

    await choose(productSelect(), 'p_card', session)
    const pop = popSelect()
    expect(pop).not.toBeNull()
    expect(optionValues(pop!)).toEqual(['All Pops', 'pop_a', 'pop_b'])
    // Default: the first Pop id with a row on that product. That Pop's rows
    // are shown beside the product's unscoped rows.
    expect(pop!.value).toBe('pop_a')
    expect(paths()).toEqual([PATH_CARD_OWN, PATH_CARD_A])

    await choose(popSelect()!, 'pop_b', session)
    expect(paths()).toEqual([PATH_CARD_OWN, PATH_CARD_B])

    await choose(popSelect()!, 'All Pops', session)
    expect(paths()).toEqual([PATH_CARD_OWN, PATH_CARD_A, PATH_CARD_B])

    // Only Pops with a row on the selected product are options.
    await choose(productSelect(), 'p_bank', session)
    expect(optionValues(popSelect()!)).toEqual(['All Pops', 'pop_a'])

    await choose(productSelect(), 'p_scheme', session)
    expect(popSelect()).toBeNull()
    session.stop()
  })

  it('shows current_balance and movement_net in separate labelled elements', async () => {
    const { session } = await mount()
    await choose(productSelect(), 'p_card', session)
    const row = rowOf(PATH_CARD_A)
    const current = within(row).getByTestId('current-balance')
    const movement = within(row).getByTestId('movement-net')
    expect(current).not.toBe(movement)
    // A bare number takes the row's currency and amount_scale_dp.
    expect(current).toHaveTextContent('9,000.00 USD')
    expect(current.previousElementSibling).toHaveTextContent('Current balance')
    // The movement total is a count-and-net diagnostic, never the balance.
    expect(movement).toHaveTextContent('8,800.00 USD · n=12')
    expect(movement.previousElementSibling).toHaveTextContent('Movement net (diagnostic total)')
    expect(current.parentElement).toHaveClass('font-bold')
    expect(movement.parentElement).toHaveClass('tone-muted')
    expect(within(row).getByTestId('opening-balance')).toHaveTextContent('500.00 USD')
    expect(within(row).getByTestId('scheduled')).toHaveTextContent('12.50 USD · n=2')
    expect(row.querySelector('[data-field="container_ref"]')).toHaveTextContent('ref=customer_funds')
    expect(row.querySelector('[data-field="pop_id"]')).toHaveTextContent('pop=pop_a')
    expect(row.querySelector('[data-field="agent_id"]')).toHaveTextContent('agent=v_issuer')

    // The row's own currency is used, not the world default.
    await choose(productSelect(), 'p_bank', session)
    await choose(popSelect()!, 'All Pops', session)
    expect(within(rowOf(PATH_BANK_POP)).getByTestId('current-balance')).toHaveTextContent('40,000.00 EUR')
    session.stop()
  })

  it('shows ADR-0008 holder and claim fields and the sink marker when the row carries them', async () => {
    const { session, view } = await mount()
    const mal = rowOf(PATH_MAL)
    expect(mal.querySelector('[data-field="is_sink"]')).toHaveTextContent('sink')
    // Payload text is literal: markup characters in a path stay text.
    expect(view.container.querySelector('b')).toBeNull()

    await choose(productSelect(), 'p_bank', session)
    await choose(popSelect()!, 'All Pops', session)
    const popClaim = rowOf(PATH_BANK_POP)
    expect(popClaim.querySelector('[data-field="holder_id"]')).toHaveTextContent('holder=pop_a')
    expect(popClaim.querySelector('[data-field="claim_ref"]')).toHaveTextContent('claim=pop_a_deposit')
    expect(popClaim.querySelector('[data-field="is_sink"]')).toBeNull()
    const issuerClaim = rowOf(PATH_BANK_ISSUER)
    expect(issuerClaim.querySelector('[data-field="holder_id"]')).toHaveTextContent('holder=p_card')
    expect(issuerClaim.querySelector('[data-field="claim_ref"]')).toHaveTextContent('claim=settlement_claim')
    expect(issuerClaim.querySelector('[data-field="pop_id"]')).toBeNull()
    session.stop()
  })

  it('omits a container field the snapshot row does not carry', async () => {
    const { session } = await mount()
    await choose(productSelect(), 'p_bare', session)
    const bare = rowOf(PATH_BARE)
    expect(bare.querySelector('[data-field="container_ref"]')).toHaveTextContent('ref=bare_ref')
    for (const field of ['pop_id', 'holder_id', 'claim_ref', 'agent_id', 'is_sink']) {
      expect(bare.querySelector(`[data-field="${field}"]`)).toBeNull()
    }
    for (const figure of ['current-balance', 'movement-net', 'opening-balance', 'scheduled']) {
      expect(within(bare).queryByTestId(figure)).toBeNull()
    }
    expect(bare).not.toHaveTextContent('0.00')

    // A row before ADR-0008 has no holder or claim; optional figures are absent.
    await choose(productSelect(), 'p_scheme', session)
    const scheme = rowOf(PATH_SCHEME)
    expect(scheme.querySelector('[data-field="holder_id"]')).toBeNull()
    expect(scheme.querySelector('[data-field="claim_ref"]')).toBeNull()
    expect(within(scheme).queryByTestId('opening-balance')).toBeNull()
    expect(within(scheme).queryByTestId('scheduled')).toBeNull()
    expect(within(scheme).getByTestId('current-balance')).toHaveTextContent('777.00 USD')
    session.stop()
  })

  it('changes balances only with a new snapshot, never from a transfer event', async () => {
    const { session, es } = await mount()
    await choose(productSelect(), 'p_card', session)
    const figures = () => {
      const row = rowOf(PATH_CARD_A)
      return [within(row).getByTestId('current-balance').textContent, within(row).getByTestId('movement-net').textContent]
    }
    expect(figures()).toEqual(['9,000.00 USD', '8,800.00 USD · n=12'])

    await emit(es, {
      event: 'value_transfer_event',
      seq: 1,
      data: {
        tick_id: 5,
        transfer_id: 'xfer_1',
        product_id: 'p_card',
        source_container_path: PATH_CARD_A,
        destination_container_path: PATH_SCHEME,
        amount: money('500.00'),
        status: 'executed',
      },
    })
    // The event was applied as a movement line and changed no figure.
    expect(session.getState().logs.accounts).toHaveLength(1)
    expect(figures()).toEqual(['9,000.00 USD', '8,800.00 USD · n=12'])

    const next = containers()
    next[0] = { ...next[0], current_balance: 8500, movement_net: money('8300.00'), movement_count: 13 }
    await emit(es, { event: 'state_snapshot', seq: 2, data: makeSnapshot({ containers: next, last_event_seq: 1 }) })
    expect(figures()).toEqual(['8,500.00 USD', '8,300.00 USD · n=13'])
    session.stop()
  })

  it('lists value_transfer_event only in Movements and shows the payload with both owners', async () => {
    const { session, es } = await mount()
    await userEvent.click(screen.getByRole('tab', { name: 'Movements' }))
    const list = await screen.findByRole('listbox', { name: 'Accounts movements' })
    const detail = screen.getByRole('region', { name: 'Accounts detail' })
    expect(detail).toHaveTextContent(NO_ROW_SELECTED)

    await emit(
      es,
      { event: 'posting_entry_event', seq: 1, data: { tick_id: 5, posting_id: 'post_1' } },
      {
        event: 'value_transfer_event',
        seq: 2,
        data: {
          tick_id: 5,
          transfer_id: 'xfer_1',
          trigger_id: 'trig_1',
          pipeline_profile_id: 'card_profile',
          product_id: 'p_card',
          source_container_ref: 'customer_funds',
          source_container_path: PATH_CARD_A,
          source_product_id: 'p_card',
          source_agent_id: 'v_issuer',
          destination_container_ref: 'scheme_vault',
          destination_container_path: PATH_SCHEME,
          destination_product_id: 'p_scheme',
          destination_agent_id: 'v_scheme',
          amount: money('500.00'),
          status: 'executed',
          reason_code: null,
          pop_id: 'pop_a',
        },
      },
      { event: 'fee_accrual_event', seq: 3, data: { tick_id: 5, fee_id: 'fee_x' } },
      { event: 'settlement_resolution_event', seq: 4, data: { tick_id: 5, invoice_id: 'inv_1', final_status: 'paid' } },
      { event: 'command_ack', seq: 5, data: { command_id: 'c1', accepted: true, target_tick: 6 } },
    )
    const rows = within(list).getAllByRole('option')
    expect(rows).toHaveLength(1)
    expect(rows[0]).toHaveTextContent(`xfer T5 prof=card_profile id=xfer_1 trig=trig_1 ${PATH_CARD_A} -> ${PATH_SCHEME} amt=500.00 USD status=executed`)

    await userEvent.click(rows[0])
    // A party or product id of the pane is a link (handoff 94), so a field
    // line is read from the text of the pane, not from one text node.
    await waitFor(() => expect(detail.textContent).toContain('source_agent_id: v_issuer'))
    expect(detail).toHaveTextContent('value_transfer_event')
    for (const line of [
      'source_agent_id: v_issuer',
      'source_product_id: p_card',
      `source_container_path: ${PATH_CARD_A}`,
      'destination_agent_id: v_scheme',
      'destination_product_id: p_scheme',
      `destination_container_path: ${PATH_SCHEME}`,
      'amount: {"amount": "500.00", "currency": "USD"}',
      'pop_id: pop_a',
      'reason_code: null',
      'transfer_id: xfer_1',
    ]) {
      expect(detail).toHaveTextContent(line)
    }
    expect(session.getState().ui.selected.accounts).not.toBeNull()
    session.stop()
  })

  it('fetches older transfers with Older and drops them with Live', async () => {
    const server = createServer({
      snapshot: makeSnapshot({ containers: containers(), last_event_seq: 3 }),
      records: [
        rec(1, 1, 'value_transfer_event', { transfer_id: 'xfer_old', status: 'executed' }),
        rec(2, 1, 'posting_entry_event', { posting_id: 'post_old' }),
        rec(3, 4, 'value_transfer_event', { transfer_id: 'xfer_new', status: 'executed' }),
      ],
    })
    const { session } = await connect(server)
    render(
      <SessionContext.Provider value={session}>
        <Accounts />
      </SessionContext.Provider>,
    )
    await userEvent.click(screen.getByRole('tab', { name: 'Movements' }))
    const list = await screen.findByRole('listbox', { name: 'Accounts movements' })
    expect(within(list).getAllByRole('option')).toHaveLength(1)
    expect(screen.getByTestId('window-note-accounts')).toHaveTextContent('Accounts holds the last 3 ticks, at most 2000 lines')

    const older = screen.getByRole('button', { name: 'Older' })
    expect(older).toBeEnabled()
    await userEvent.click(older)
    await act(async () => {
      await settle()
    })
    const calls = server.callsTo('GET', '/history/events')
    const call = calls[calls.length - 1]
    expect(call.query.getAll('event')).toEqual(['value_transfer_event'])
    expect(call.query.get('from_tick')).toBe('1')
    expect(call.query.get('to_tick')).toBe('3')
    // The fetched block is placed above the window.
    const lines = within(list).getAllByRole('option')
    expect(lines).toHaveLength(2)
    expect(lines[0]).toHaveTextContent('id=xfer_old')
    expect(lines[1]).toHaveTextContent('id=xfer_new')
    // Nothing older is retained: Older is disabled and says why.
    expect(screen.getByRole('button', { name: 'Older' })).toBeDisabled()
    expect(screen.getByTestId('older-note-accounts')).toHaveTextContent('the server retains nothing before tick 1')

    await userEvent.click(screen.getByRole('button', { name: 'Live' }))
    await act(async () => {
      await settle()
    })
    const live = within(list).getAllByRole('option')
    expect(live).toHaveLength(1)
    expect(live[0]).toHaveTextContent('id=xfer_new')
    session.stop()
  })

  it('states the empty cases', async () => {
    const { session, es } = await mount(makeSnapshot({ containers: [] }))
    expect(screen.getByText('(no containers yet)')).toBeInTheDocument()
    // Products still come from the snapshot's vendors.
    expect(optionValues(productSelect())).toEqual(['All', 'p_card', 'p_scheme'])

    const onlyCard = containers().filter((row) => row.product_id === 'p_card')
    await emit(es, { event: 'state_snapshot', seq: 1, data: makeSnapshot({ containers: onlyCard }) })
    await choose(productSelect(), 'p_scheme', session)
    expect(screen.getByText('(no containers for p_scheme)')).toBeInTheDocument()
    expect(screen.queryAllByTestId('container-row')).toHaveLength(0)

    // A snapshot without the field at all is the same as no containers.
    const bare = makeSnapshot()
    delete bare.containers
    await emit(es, { event: 'state_snapshot', seq: 2, data: bare })
    expect(screen.getByText('(no containers yet)')).toBeInTheDocument()
    session.stop()
  })

  it('moves a selector to its default when its value leaves the snapshot', async () => {
    const { session, es } = await mount()
    await choose(productSelect(), 'p_card', session)
    await choose(popSelect()!, 'pop_b', session)
    expect(paths()).toEqual([PATH_CARD_OWN, PATH_CARD_B])

    // pop_b no longer has a row on the product: the Pop selector moves to
    // the first Pop that has one.
    const withoutPopB = containers().filter((row) => row.pop_id !== 'pop_b')
    await emit(es, { event: 'state_snapshot', seq: 1, data: makeSnapshot({ containers: withoutPopB }) })
    expect(optionValues(popSelect()!)).toEqual(['All Pops', 'pop_a'])
    expect(popSelect()!.value).toBe('pop_a')
    expect(paths()).toEqual([PATH_CARD_OWN, PATH_CARD_A])

    // The product leaves the snapshot: the product selector moves to the
    // first id in sort order.
    const withoutCard = containers().filter((row) => row.product_id !== 'p_card')
    const vendors = makeSnapshot().vendors ?? {}
    await emit(es, {
      event: 'state_snapshot',
      seq: 2,
      data: makeSnapshot({ containers: withoutCard, vendors: { v_scheme: vendors.v_scheme } }),
    })
    expect(optionValues(productSelect())).toEqual(['All', 'MAL_X', 'p_bank', 'p_bare', 'p_scheme', 'pop_a'])
    expect(productSelect().value).toBe('MAL_X')
    expect(groupIds()).toEqual(['MAL_X'])
    session.stop()
  })

  it('returns to Balances with default scope after a world reset', async () => {
    const { session, es } = await mount()
    await choose(productSelect(), 'p_card', session)
    await choose(popSelect()!, 'pop_b', session)
    await userEvent.click(screen.getByRole('tab', { name: 'Movements' }))
    await screen.findByRole('listbox', { name: 'Accounts movements' })

    const fresh = makeSnapshot({ world_generation: 1, tick_id: 0, containers: containers() })
    await emit(es, { event: 'world_restarted', seq: 1, data: { world_generation: 1, tick_id: 0, snapshot: fresh } })
    expect(screen.getByRole('tab', { name: 'Balances' })).toHaveAttribute('aria-selected', 'true')
    expect(session.getState().ui.scope).toEqual({})
    expect(productSelect().value).toBe('MAL_X')
    expect(popSelect()).toBeNull()
    session.stop()
  })

  it('renders amounts at the amount_scale_dp of the snapshot and counts as integers', async () => {
    const rows = containers()
    rows[0] = { ...rows[0], movement_count: 1234, scheduled_count: 2 }
    const config = { ...makeSnapshot().config, amount_scale_dp: 3 }
    const { session } = await mount(makeSnapshot({ containers: rows, config }))
    await choose(productSelect(), 'p_card', session)
    const row = rowOf(PATH_CARD_A)
    expect(within(row).getByTestId('current-balance')).toHaveTextContent('9,000.000 USD')
    expect(within(row).getByTestId('movement-net')).toHaveTextContent('8,800.000 USD · n=1,234')
    expect(within(row).getByTestId('opening-balance')).toHaveTextContent('500.000 USD')
    expect(within(row).getByTestId('scheduled')).toHaveTextContent('12.500 USD · n=2')
    session.stop()
  })

  it('takes every selector option from the snapshot of whatever world is running', async () => {
    const world = makeSnapshot({
      vendors: { z_vendor: { vendor_id: 'z_vendor', products: { z_product: { product_id: 'z_product' }, z_idle: { product_id: 'z_idle' } } } },
      pops: { z_pop: { pop_id: 'z_pop' } },
      mal: { mal_id: 'z_market' },
      containers: [
        { product_id: 'z_product', container_ref: 'r1', pop_id: 'z_pop', path: '[A][z_pop]', currency: 'USD', current_balance: 1 },
        { product_id: 'z_market', container_ref: 'r2', pop_id: null, path: '[S]', currency: 'USD', current_balance: 2 },
      ],
    })
    const { session } = await mount(world)
    // A vendor product with no container yet is still an option; nothing of
    // the other fixture world is.
    expect(optionValues(productSelect())).toEqual(['All', 'z_idle', 'z_market', 'z_product'])
    expect(productSelect().value).toBe('z_idle')
    expect(screen.getByText('(no containers for z_idle)')).toBeInTheDocument()
    await choose(productSelect(), 'z_product', session)
    expect(optionValues(popSelect()!)).toEqual(['All Pops', 'z_pop'])
    expect(paths()).toEqual(['[A][z_pop]'])
    session.stop()
  })

  it('drops movement lines that leave the tick window and clears a dropped selection', async () => {
    // The fixture depth is 3 ticks: a commit of tick 8 drops lines of ticks <= 5.
    const { session, es } = await mount()
    await userEvent.click(screen.getByRole('tab', { name: 'Movements' }))
    const list = await screen.findByRole('listbox', { name: 'Accounts movements' })
    await emit(
      es,
      { event: 'value_transfer_event', seq: 1, data: { tick_id: 5, transfer_id: 'xfer_t5', status: 'executed' } },
      { event: 'value_transfer_event', seq: 2, data: { tick_id: 7, transfer_id: 'xfer_t7', status: 'executed' } },
    )
    const rows = within(list).getAllByRole('option')
    expect(rows).toHaveLength(2)
    await userEvent.click(rows[0])
    const detail = screen.getByRole('region', { name: 'Accounts detail' })
    await within(detail).findByText(/transfer_id: xfer_t5/)

    await emit(es, { event: 'tick_committed', seq: 3, data: { tick_id: 8 } })
    const kept = within(list).getAllByRole('option')
    expect(kept).toHaveLength(1)
    expect(kept[0]).toHaveTextContent('id=xfer_t7')
    // The selected line left the list: the pane returns to no selection.
    expect(session.getState().ui.selected.accounts).toBeNull()
    expect(detail).toHaveTextContent(NO_ROW_SELECTED)
    expect(detail).not.toHaveTextContent('xfer_t5')
    session.stop()
  })

  it('holds at most the line cap in Movements and disables Older with the reason', async () => {
    const { session, es } = await mount()
    // Written while Balances is shown, so the list is rendered once.
    await act(async () => {
      for (let seq = 1; seq <= LINE_CAP + 1; seq++) {
        es.emit({ event: 'value_transfer_event', seq, data: { tick_id: 5, transfer_id: `xfer_${seq}`, status: 'executed' } })
      }
      await settle()
    })
    await userEvent.click(screen.getByRole('tab', { name: 'Movements' }))
    const list = await screen.findByRole('listbox', { name: 'Accounts movements' })
    const lines = within(list).getAllByRole('option')
    expect(lines).toHaveLength(LINE_CAP)
    // The oldest line went first.
    expect(lines[0]).toHaveTextContent('id=xfer_2 ')
    expect(lines[LINE_CAP - 1]).toHaveTextContent(`id=xfer_${LINE_CAP + 1} `)
    expect(screen.getByRole('button', { name: 'Older' })).toBeDisabled()
    expect(screen.getByTestId('older-note-accounts')).toHaveTextContent(`line cap ${LINE_CAP} reached`)
    session.stop()
  })
})

// ---------------------------------------------------------------- handoff 94

const PATH_RAIL = '[Vault][p_rail]'
const PATH_BANK_CASH = '[Cash][p_bank]'

const transfer = (seq: number, data: Envelope['data']): Envelope => ({ event: 'value_transfer_event', seq, data })

/**
 * Transfers among four products over three ticks. Every field a filter names
 * is carried by one line only on the source side and by another only on the
 * destination side: a Pop named by `pop_id` and by `source_holder_id`, an
 * instrument named by `destination_holder_id`, two claims, a backing-cash
 * movement with one end, a failed transfer with a reason, and one transfer
 * with no `tick_id`.
 */
function transferFixture(): Envelope[] {
  return [
    transfer(1, {
      tick_id: 5,
      transfer_id: 'xfer_1',
      pipeline_profile_id: 'card_profile',
      trigger_id: 'trig_one',
      product_id: 'p_card',
      source_product_id: 'p_card',
      source_agent_id: 'v_issuer',
      source_container_ref: 'customer_funds',
      source_container_path: PATH_CARD_A,
      destination_product_id: 'p_scheme',
      destination_agent_id: 'v_scheme',
      destination_container_ref: 'scheme_vault',
      destination_container_path: PATH_SCHEME,
      pop_id: 'pop_a',
      amount: money('500.00'),
      status: 'executed',
      reason_code: null,
    }),
    transfer(2, {
      tick_id: 6,
      transfer_id: 'xfer_2',
      pipeline_profile_id: 'rail_profile',
      trigger_id: 'trig_two',
      product_id: 'p_rail',
      source_product_id: 'p_bank',
      source_agent_id: 'v_bank',
      source_container_ref: 'deposits',
      source_container_path: PATH_BANK_POP,
      source_holder_id: 'pop_a',
      source_claim_ref: 'pop_a_deposit',
      destination_product_id: 'p_rail',
      destination_agent_id: 'v_rail',
      destination_container_ref: 'rail_vault',
      destination_container_path: PATH_RAIL,
      amount: money('200.00'),
      status: 'executed',
    }),
    // The cash behind the claim of xfer_2: only the side whose cash moved.
    transfer(3, {
      tick_id: 6,
      transfer_id: 'cash_leg_9',
      backing_of_transfer_id: 'xfer_2',
      pipeline_profile_id: 'rail_profile',
      trigger_id: 'trig_two',
      product_id: 'p_rail',
      source_product_id: 'p_bank',
      source_agent_id: 'v_bank',
      source_container_ref: 'bank_cash',
      source_container_path: PATH_BANK_CASH,
      destination_product_id: null,
      destination_agent_id: null,
      destination_container_ref: null,
      destination_container_path: null,
      amount: money('200.00'),
      status: 'executed',
    }),
    transfer(4, {
      tick_id: 7,
      transfer_id: 'xfer_4',
      pipeline_profile_id: 'card_profile',
      trigger_id: 'trig_four',
      product_id: 'p_card',
      source_product_id: 'p_rail',
      source_agent_id: 'v_rail',
      source_container_ref: 'rail_vault',
      source_container_path: PATH_RAIL,
      destination_product_id: 'p_bank',
      destination_agent_id: 'v_bank',
      destination_container_ref: 'deposits',
      destination_container_path: PATH_BANK_ISSUER,
      destination_holder_id: 'p_card',
      destination_claim_ref: 'settlement_claim',
      pop_id: 'pop_b',
      amount: money('900.00'),
      status: 'failed',
      reason_code: 'insufficient_funds',
    }),
    // No `tick_id`: hidden by a tick bound.
    transfer(5, {
      transfer_id: 'xfer_5',
      pipeline_profile_id: 'scheme_profile',
      trigger_id: 'trig_five',
      product_id: 'p_scheme',
      source_product_id: 'p_scheme',
      source_agent_id: 'v_scheme',
      source_container_ref: 'scheme_vault',
      source_container_path: PATH_SCHEME,
      destination_product_id: 'p_card',
      destination_agent_id: 'v_issuer',
      destination_container_ref: 'own_funds',
      destination_container_path: PATH_CARD_OWN,
      amount: money('5.00'),
      status: 'scheduled',
    }),
  ]
}

const ALL_TRANSFERS = ['xfer_1', 'xfer_2', 'cash_leg_9', 'xfer_4', 'xfer_5']

const movementList = () => screen.getByRole('listbox', { name: 'Accounts movements' })
const movementLines = () =>
  within(movementList())
    .queryAllByRole('option')
    .map((el) => el.textContent ?? '')
/** The transfer id of every line shown, in list order. */
const shownIds = () => movementLines().map((line) => /\bid=(\S+)/.exec(line)?.[1] ?? line)
const filter = (name: string) => screen.getByRole<HTMLSelectElement>('combobox', { name })
const optionsOf = (name: string) => [...filter(name).options].map((o) => o.textContent)
const tickFrom = () => screen.getByRole<HTMLInputElement>('spinbutton', { name: 'Tick from' })
const tickTo = () => screen.getByRole<HTMLInputElement>('spinbutton', { name: 'Tick to' })
const textBox = () => screen.getByRole<HTMLInputElement>('searchbox', { name: 'Text' })
const clearButton = () => screen.getByRole('button', { name: 'Clear filters' })
const detailPane = () => screen.getByRole('region', { name: 'Accounts detail' })
const balancesRegion = () => screen.getByRole('region', { name: 'Container balances' })
const FILTER_NAMES = ['Product', 'Container', 'Counterparty', 'Holder', 'Claim', 'Status']
const filterValues = () => FILTER_NAMES.map((name) => filter(name).value)
const ALL = SCOPE_ALL
const EVERY_FILTER_ALL = FILTER_NAMES.map(() => ALL)

type User = ReturnType<typeof userEvent.setup>

/** Replace the text box content. Pasted, so brackets are literal text. */
async function search(user: User, value: string): Promise<void> {
  await user.clear(textBox())
  if (value === '') return
  await user.click(textBox())
  await user.paste(value)
}

async function setTick(user: User, input: HTMLInputElement, value: string): Promise<void> {
  await user.clear(input)
  if (value !== '') await user.type(input, value)
}

/** Accounts on Movements, holding the fixture transfers. */
async function mountMovements(snapshot?: Snapshot) {
  const ctx = await mount(snapshot)
  const user = userEvent.setup()
  await user.click(screen.getByRole('tab', { name: 'Movements' }))
  await emit(ctx.es, ...transferFixture())
  expect(shownIds()).toEqual(ALL_TRANSFERS)
  return { ...ctx, user }
}

describe('Accounts / Movements filters (handoff 94 criterion 2)', () => {
  beforeEach(() => MockEventSource.reset())

  it('shows the filters in the order the spec gives, all at All, with Clear filters disabled', async () => {
    const { session } = await mountMovements()
    const bar = screen.getByRole('group', { name: 'Accounts filters' })
    expect(within(bar).getAllByRole('combobox').map((el) => el.getAttribute('aria-label'))).toEqual(FILTER_NAMES)
    expect(filterValues()).toEqual(EVERY_FILTER_ALL)
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(clearButton()).toBeDisabled()
    expect(screen.queryByTestId('filter-note-accounts')).not.toBeInTheDocument()
    expect(bar.compareDocumentPosition(movementList()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    session.stop()
  })

  it('filters by product: product_id, source_product_id or destination_product_id', async () => {
    const { session, user } = await mountMovements()
    // The products of the snapshot, and those only a held transfer names.
    expect(optionsOf('Product')).toEqual(['All', 'p_bank', 'p_card', 'p_rail', 'p_scheme'])
    // xfer_4 by product_id alone, xfer_5 by its destination alone.
    await user.selectOptions(filter('Product'), 'p_card')
    expect(shownIds()).toEqual(['xfer_1', 'xfer_4', 'xfer_5'])
    expect(session.getState().ui.scope[filterKey('accounts', 'product')]).toBe('p_card')
    // xfer_1 by its destination alone.
    await user.selectOptions(filter('Product'), 'p_scheme')
    expect(shownIds()).toEqual(['xfer_1', 'xfer_5'])
    // xfer_2 and the cash leg by their source alone, xfer_4 by its destination.
    await user.selectOptions(filter('Product'), 'p_bank')
    expect(shownIds()).toEqual(['xfer_2', 'cash_leg_9', 'xfer_4'])
    // xfer_4 by its source alone.
    await user.selectOptions(filter('Product'), 'p_rail')
    expect(shownIds()).toEqual(['xfer_2', 'cash_leg_9', 'xfer_4'])
    await user.selectOptions(filter('Product'), ALL)
    expect(shownIds()).toEqual(ALL_TRANSFERS)
    session.stop()
  })

  it('filters by container on either end', async () => {
    const { session, user } = await mountMovements()
    expect(optionsOf('Container')).toEqual(['All', 'bank_cash', 'customer_funds', 'deposits', 'own_funds', 'rail_vault', 'scheme_vault'])
    const cases: [string, string[]][] = [
      ['customer_funds', ['xfer_1']],
      ['scheme_vault', ['xfer_1', 'xfer_5']],
      ['deposits', ['xfer_2', 'xfer_4']],
      ['bank_cash', ['cash_leg_9']],
      ['rail_vault', ['xfer_2', 'xfer_4']],
      ['own_funds', ['xfer_5']],
    ]
    for (const [value, expected] of cases) {
      await user.selectOptions(filter('Container'), value)
      expect(shownIds(), `container ${value}`).toEqual(expected)
    }
    session.stop()
  })

  it('filters by counterparty: source_agent_id or destination_agent_id', async () => {
    const { session, user } = await mountMovements()
    expect(optionsOf('Counterparty')).toEqual(['All', 'v_bank', 'v_issuer', 'v_rail', 'v_scheme'])
    await user.selectOptions(filter('Counterparty'), 'v_issuer')
    expect(shownIds()).toEqual(['xfer_1', 'xfer_5'])
    await user.selectOptions(filter('Counterparty'), 'v_bank')
    expect(shownIds()).toEqual(['xfer_2', 'cash_leg_9', 'xfer_4'])
    await user.selectOptions(filter('Counterparty'), 'v_rail')
    expect(shownIds()).toEqual(['xfer_2', 'xfer_4'])
    await user.selectOptions(filter('Counterparty'), 'v_scheme')
    expect(shownIds()).toEqual(['xfer_1', 'xfer_5'])
    session.stop()
  })

  it('filters by holder: pop_id, source_holder_id or destination_holder_id', async () => {
    const { session, user } = await mountMovements()
    // A Pop and an instrument that holds a claim are both holders.
    expect(optionsOf('Holder')).toEqual(['All', 'p_card', 'pop_a', 'pop_b'])
    // pop_id of one transfer, source_holder_id of another.
    await user.selectOptions(filter('Holder'), 'pop_a')
    expect(shownIds()).toEqual(['xfer_1', 'xfer_2'])
    await user.selectOptions(filter('Holder'), 'p_card')
    expect(shownIds()).toEqual(['xfer_4'])
    await user.selectOptions(filter('Holder'), 'pop_b')
    expect(shownIds()).toEqual(['xfer_4'])
    // The transfers that name no holder are under none of them.
    session.stop()
  })

  it('filters by claim on either end', async () => {
    const { session, user } = await mountMovements()
    expect(optionsOf('Claim')).toEqual(['All', 'pop_a_deposit', 'settlement_claim'])
    await user.selectOptions(filter('Claim'), 'pop_a_deposit')
    expect(shownIds()).toEqual(['xfer_2'])
    await user.selectOptions(filter('Claim'), 'settlement_claim')
    expect(shownIds()).toEqual(['xfer_4'])
    session.stop()
  })

  it('filters by status', async () => {
    const { session, user } = await mountMovements()
    expect(optionsOf('Status')).toEqual(['All', 'executed', 'failed', 'scheduled'])
    await user.selectOptions(filter('Status'), 'executed')
    expect(shownIds()).toEqual(['xfer_1', 'xfer_2', 'cash_leg_9'])
    await user.selectOptions(filter('Status'), 'failed')
    expect(shownIds()).toEqual(['xfer_4'])
    await user.selectOptions(filter('Status'), 'scheduled')
    expect(shownIds()).toEqual(['xfer_5'])
    session.stop()
  })

  it('filters by an inclusive tick range, and hides a transfer with no tick_id when a bound is set', async () => {
    const { session, user } = await mountMovements()
    await setTick(user, tickFrom(), '6')
    expect(shownIds()).toEqual(['xfer_2', 'cash_leg_9', 'xfer_4'])
    await setTick(user, tickTo(), '6')
    expect(shownIds()).toEqual(['xfer_2', 'cash_leg_9'])
    await setTick(user, tickFrom(), '')
    expect(shownIds()).toEqual(['xfer_1', 'xfer_2', 'cash_leg_9'])
    await setTick(user, tickTo(), '5')
    expect(shownIds()).toEqual(['xfer_1'])
    await setTick(user, tickTo(), '4')
    expect(shownIds()).toEqual([])
    expect(within(movementList()).getByText('(no held line matches the filters)')).toBeInTheDocument()
    await setTick(user, tickTo(), '')
    expect(shownIds()).toEqual(ALL_TRANSFERS)
    session.stop()
  })

  it('matches text against the visible line and each named payload id, whatever the case', async () => {
    const { session, user } = await mountMovements()
    const cases: [string, string[]][] = [
      // transfer id; the cash leg matches through backing_of_transfer_id,
      // which its line does not show
      ['XFER_4', ['xfer_4']],
      ['xfer_2', ['xfer_2', 'cash_leg_9']],
      ['Cash_Leg', ['cash_leg_9']],
      // container refs: not part of the visible line
      ['customer_funds', ['xfer_1']],
      ['BANK_CASH', ['cash_leg_9']],
      ['own_funds', ['xfer_5']],
      // container paths, brackets literal
      ['[deposits][P_BANK]', ['xfer_2', 'xfer_4']],
      [PATH_BANK_ISSUER, ['xfer_4']],
      ['[own-funds]', ['xfer_5']],
      // claim refs: not part of the visible line
      ['pop_a_deposit', ['xfer_2']],
      ['Settlement_Claim', ['xfer_4']],
      // reason code
      ['INSUFFICIENT', ['xfer_4']],
      // the visible line itself
      ['prof=rail_profile', ['xfer_2', 'cash_leg_9']],
      ['xfer t7', ['xfer_4']],
      ['status=SCHEDULED', ['xfer_5']],
      ['no such text', []],
    ]
    for (const [value, expected] of cases) {
      await search(user, value)
      expect(textBox().value).toBe(value)
      expect(shownIds(), `text "${value}"`).toEqual(expected)
    }
    await search(user, '')
    expect(shownIds()).toEqual(ALL_TRANSFERS)
    // The fixture keeps the searched refs out of the lines' own text, and the
    // cash leg does not show the transfer it backs.
    expect(movementLines().join('\n')).not.toMatch(/customer_funds|bank_cash|own_funds|pop_a_deposit|settlement_claim/)
    expect(movementLines()[2]).not.toContain('xfer_2')
    session.stop()
  })

  it('combines filters with AND', async () => {
    const { session, user } = await mountMovements()
    await user.selectOptions(filter('Product'), 'p_bank')
    await user.selectOptions(filter('Status'), 'executed')
    expect(shownIds()).toEqual(['xfer_2', 'cash_leg_9'])
    await user.selectOptions(filter('Holder'), 'pop_a')
    expect(shownIds()).toEqual(['xfer_2'])
    await search(user, 'cash_leg')
    expect(shownIds()).toEqual([])

    await user.click(clearButton())
    await user.selectOptions(filter('Container'), 'deposits')
    await user.selectOptions(filter('Claim'), 'settlement_claim')
    expect(shownIds()).toEqual(['xfer_4'])
    await user.selectOptions(filter('Counterparty'), 'v_issuer')
    expect(shownIds()).toEqual([])
    await user.selectOptions(filter('Counterparty'), 'v_rail')
    await setTick(user, tickFrom(), '7')
    expect(shownIds()).toEqual(['xfer_4'])
    await setTick(user, tickFrom(), '8')
    expect(shownIds()).toEqual([])
    session.stop()
  })

  it('Clear filters restores the full held list and empties the text box and the tick bounds', async () => {
    const { session, user } = await mountMovements()
    expect(clearButton()).toBeDisabled()
    await user.selectOptions(filter('Product'), 'p_bank')
    expect(clearButton()).toBeEnabled()
    await user.selectOptions(filter('Container'), 'deposits')
    await user.selectOptions(filter('Counterparty'), 'v_bank')
    await user.selectOptions(filter('Holder'), 'pop_a')
    await user.selectOptions(filter('Claim'), 'pop_a_deposit')
    await user.selectOptions(filter('Status'), 'executed')
    await setTick(user, tickFrom(), '6')
    await setTick(user, tickTo(), '6')
    await search(user, 'xfer_2')
    expect(shownIds()).toEqual(['xfer_2'])
    expect(screen.getByTestId('filter-note-accounts')).toHaveTextContent('Filters show 1 of 5 held lines')

    await user.click(clearButton())
    expect(shownIds()).toEqual(ALL_TRANSFERS)
    expect(filterValues()).toEqual(EVERY_FILTER_ALL)
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(clearButton()).toBeDisabled()
    expect(screen.queryByTestId('filter-note-accounts')).not.toBeInTheDocument()
    expect(Object.entries(session.getState().ui.scope).filter(([key, value]) => key.startsWith('f:') && value !== undefined)).toEqual([])
    session.stop()
  })

  it('keeps the Balances scope and the Books filters apart from its own', async () => {
    const { session, user } = await mountMovements()
    await act(async () => {
      session.setFilter('books', 'product', 'p_scheme')
      await settle(1)
    })
    await user.selectOptions(filter('Product'), 'p_bank')
    await user.click(clearButton())
    // Clear filters is for this view only.
    expect(session.getState().ui.scope[filterKey('books', 'product')]).toBe('p_scheme')
    expect(session.getState().ui.scope.accountsProduct).toBeUndefined()
    session.stop()
  })
})

describe('Accounts: a filter only hides (handoff 94 criterion 7)', () => {
  beforeEach(() => MockEventSource.reset())

  it('leaves the Balances figures, the held lines and the server alone', async () => {
    const { server, session, es } = await mount()
    const user = userEvent.setup()
    await choose(productSelect(), 'p_card', session)
    await choose(popSelect()!, 'All Pops', session)
    const figures = () =>
      screen.getAllByTestId('container-row').map((row) => [
        row.querySelector('[data-field="path"]')?.textContent,
        within(row).queryByTestId('current-balance')?.textContent,
        within(row).queryByTestId('movement-net')?.textContent,
      ])
    const before = figures()
    expect(before).toEqual([
      [PATH_CARD_OWN, '15,100.25 USD', '100.25 USD · n=4'],
      [PATH_CARD_A, '9,000.00 USD', '8,800.00 USD · n=12'],
      [PATH_CARD_B, '321.50 USD', '300.00 USD · n=3'],
    ])
    const snapshot = session.getState().snapshot

    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await emit(es, ...transferFixture())
    const held = session.getState().logs.accounts
    const requests = server.calls.length

    await user.selectOptions(filter('Product'), 'p_card')
    await user.selectOptions(filter('Container'), 'customer_funds')
    await user.selectOptions(filter('Counterparty'), 'v_issuer')
    await user.selectOptions(filter('Holder'), 'pop_a')
    await user.selectOptions(filter('Status'), 'executed')
    await setTick(user, tickFrom(), '5')
    await setTick(user, tickTo(), '5')
    await search(user, 'xfer_1')
    await settle()
    expect(shownIds()).toEqual(['xfer_1'])
    expect(screen.getByTestId('filter-note-accounts')).toHaveTextContent('Filters show 1 of 5 held lines. Totals are not affected.')

    expect(session.getState().logs.accounts).toHaveLength(5)
    expect(session.getState().logs.accounts).toEqual(held)
    expect(session.getState().snapshot).toBe(snapshot)
    expect(server.calls.length).toBe(requests)

    // Balances shows the snapshot's figures with the filters still set, and
    // its own scope was not moved by them.
    await user.click(screen.getByRole('tab', { name: 'Balances' }))
    expect(figures()).toEqual(before)
    expect(productSelect().value).toBe('p_card')
    expect(popSelect()!.value).toBe(SCOPE_ALL)
    expect(session.getState().ui.scope[filterKey('accounts', 'holder')]).toBe('pop_a')
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('builds the options from the held lines and the snapshot, not from a list of its own', async () => {
    const { session, es } = await mount()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    // Nothing held: the products of the snapshot's vendors are options; a
    // container, a party, a holder, a claim or a status is one only once a
    // held transfer names it, although containers[] names many.
    expect(optionsOf('Product')).toEqual(['All', 'p_card', 'p_scheme'])
    for (const name of ['Container', 'Counterparty', 'Holder', 'Claim', 'Status']) {
      expect(optionsOf(name), name).toEqual(['All'])
    }

    await emit(
      es,
      transfer(1, {
        tick_id: 5,
        transfer_id: 'xfer_n',
        product_id: 'p_new',
        destination_container_ref: 'ref_new',
        destination_agent_id: 'v_new',
        destination_holder_id: 'holder_new',
        destination_claim_ref: 'claim_new',
        status: 'executed',
      }),
    )
    expect(optionsOf('Product')).toEqual(['All', 'p_card', 'p_new', 'p_scheme'])
    expect(optionsOf('Container')).toEqual(['All', 'ref_new'])
    expect(optionsOf('Counterparty')).toEqual(['All', 'v_new'])
    expect(optionsOf('Holder')).toEqual(['All', 'holder_new'])
    expect(optionsOf('Claim')).toEqual(['All', 'claim_new'])
    expect(optionsOf('Status')).toEqual(['All', 'executed'])

    // When the line leaves the window its values leave the options.
    await emit(es, { event: 'tick_committed', seq: 2, data: { tick_id: 8 } })
    expect(session.getState().logs.accounts).toHaveLength(0)
    expect(optionsOf('Product')).toEqual(['All', 'p_card', 'p_scheme'])
    expect(optionsOf('Container')).toEqual(['All'])
    session.stop()
  })

  it('offers no option for a null or absent end of a one-sided transfer', async () => {
    const { session, es } = await mount()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await emit(es, transferFixture()[2])
    expect(optionsOf('Product')).toEqual(['All', 'p_bank', 'p_card', 'p_rail', 'p_scheme'])
    expect(optionsOf('Container')).toEqual(['All', 'bank_cash'])
    expect(optionsOf('Counterparty')).toEqual(['All', 'v_bank'])
    expect(optionsOf('Holder')).toEqual(['All'])
    session.stop()
  })

  it('shows no selection while a filter hides the selected line, and selects it again when cleared', async () => {
    const { session, user } = await mountMovements()
    const optionOf = (id: string) => within(movementList()).getByText(new RegExp(`id=${id} `))
    await user.click(optionOf('xfer_2'))
    const selectedId = session.getState().ui.selected.accounts
    expect(selectedId).not.toBeNull()
    expect(optionOf('xfer_2')).toHaveAttribute('aria-selected', 'true')
    expect(detailPane().textContent).toContain('transfer_id: xfer_2')

    await user.selectOptions(filter('Status'), 'failed')
    expect(shownIds()).toEqual(['xfer_4'])
    expect(within(movementList()).queryAllByRole('option', { selected: true })).toEqual([])
    expect(movementList()).not.toHaveAttribute('aria-activedescendant')
    expect(detailPane()).toHaveTextContent(NO_ROW_SELECTED)
    expect(detailPane().textContent).not.toContain('xfer_2')
    expect(session.getState().ui.selected.accounts).toBe(selectedId)

    // A filter that still shows the line keeps it selected.
    await user.selectOptions(filter('Status'), 'executed')
    expect(optionOf('xfer_2')).toHaveAttribute('aria-selected', 'true')
    expect(detailPane().textContent).toContain('transfer_id: xfer_2')

    await search(user, 'xfer_5')
    expect(detailPane()).toHaveTextContent(NO_ROW_SELECTED)
    await user.click(clearButton())
    expect(optionOf('xfer_2')).toHaveAttribute('aria-selected', 'true')
    expect(detailPane().textContent).toContain('transfer_id: xfer_2')
    expect(session.getState().ui.selected.accounts).toBe(selectedId)
    session.stop()
  })

  it('Older fetches value_transfer_event whatever the filters, and the fetched block is filtered too', async () => {
    const server = createServer({
      snapshot: makeSnapshot({ containers: containers(), last_event_seq: 5 }),
      records: [
        rec(1, 1, 'value_transfer_event', { transfer_id: 'old_card', product_id: 'p_card', source_container_ref: 'customer_funds', status: 'executed' }),
        rec(2, 1, 'value_transfer_event', { transfer_id: 'old_scheme', product_id: 'p_scheme', source_container_ref: 'scheme_vault', status: 'failed' }),
        rec(3, 2, 'posting_entry_event', { posting_id: 'old_post', product_id: 'p_card' }),
        rec(4, 2, 'value_transfer_event', { transfer_id: 'old_card_2', product_id: 'p_card', destination_container_ref: 'own_funds', status: 'executed' }),
        rec(5, 4, 'value_transfer_event', { transfer_id: 'win_card', product_id: 'p_card', source_container_ref: 'customer_funds', status: 'executed' }),
      ],
    })
    const { session } = await connect(server)
    render(
      <SessionContext.Provider value={session}>
        <Accounts />
      </SessionContext.Provider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(shownIds()).toEqual(['win_card'])
    await user.selectOptions(filter('Product'), 'p_card')
    await user.selectOptions(filter('Container'), 'customer_funds')
    expect(optionsOf('Container')).toEqual(['All', 'customer_funds'])

    const before = server.callsTo('GET', '/history/events').length
    await user.click(screen.getByRole('button', { name: 'Older' }))
    await waitFor(() => expect(session.getState().logs.accounts).toHaveLength(4))
    const calls = server.callsTo('GET', '/history/events').slice(before)
    expect(calls).toHaveLength(1)
    expect(calls[0].query.getAll('event')).toEqual(['value_transfer_event'])
    expect(calls[0].query.get('from_tick')).toBe('1')
    expect(calls[0].query.get('to_tick')).toBe('3')
    expect(calls[0].query.has('product_id')).toBe(false)

    expect(shownIds()).toEqual(['old_card', 'win_card'])
    expect(screen.getByTestId('filter-note-accounts')).toHaveTextContent('Filters show 2 of 4 held lines')
    expect(optionsOf('Container')).toEqual(['All', 'customer_funds', 'own_funds', 'scheme_vault'])
    await user.click(clearButton())
    expect(shownIds()).toEqual(['old_card', 'old_scheme', 'old_card_2', 'win_card'])

    await user.selectOptions(filter('Status'), 'failed')
    expect(shownIds()).toEqual(['old_scheme'])
    await user.click(screen.getByRole('button', { name: 'Live' }))
    expect(shownIds()).toEqual([])
    expect(filter('Status').value).toBe('failed')
    session.stop()
  })
})

// ---- In-app links (handoff 94 criterion 9; spec 60 §In-app links, Accounts)

/** The whole page, on Accounts / Balances, holding the fixture transfers. */
async function mountApp(snapshot: Snapshot = makeSnapshot({ containers: containers() })) {
  const server = createServer({ snapshot })
  const { session, es } = await connect(server)
  render(<App session={session} />)
  const user = userEvent.setup()
  await emit(es, ...transferFixture())
  await user.click(screen.getByRole('tab', { name: /Accounts$/ }))
  return { server, session, es, user }
}

const headingLink = (productId: string) => within(balancesRegion()).getByRole('heading', { name: productId }).querySelector('button')!
const rowLink = (path: string) => within(rowOf(path)).getByRole('button')
/** The link of the row of `path` whose claim tag is `claim`. */
function claimLink(path: string, claim: string): HTMLElement {
  const row = screen
    .getAllByTestId('container-row')
    .find(
      (el) =>
        el.querySelector('[data-field="path"]')?.textContent === path &&
        el.querySelector('[data-field="claim_ref"]')?.textContent === `claim=${claim}`,
    )
  if (!row) throw new Error(`no container row for ${path} / ${claim}`)
  return within(row).getByRole('button')
}
const onMovements = () => {
  expect(screen.getByRole('tab', { name: /Accounts$/ })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('tab', { name: 'Movements' })).toHaveAttribute('aria-selected', 'true')
}
const backToBalances = (user: User) => user.click(screen.getByRole('tab', { name: 'Balances' }))

describe('Accounts / Balances links to Movements (handoff 94 criterion 9)', () => {
  beforeEach(() => MockEventSource.reset())

  it('makes each product heading and each container row one button that keeps the row as its text', async () => {
    const { session } = await mountApp()
    await choose(productSelect(), 'All', session)
    expect(screen.getAllByRole('heading', { level: 3 }).map((h) => within(h).getByRole('button').textContent)).toEqual(ALL_IDS)
    for (const row of screen.getAllByTestId('container-row')) {
      const buttons = within(row).getAllByRole('button')
      // The whole row is the link: one button, and no control inside it.
      expect(buttons).toHaveLength(1)
      expect(buttons[0].tagName).toBe('BUTTON')
      expect(buttons[0]).toHaveAttribute('type', 'button')
      expect(buttons[0].querySelector('[data-field="container_ref"]')).not.toBeNull()
      expect(buttons[0].querySelector('button, a, select, input, [tabindex]')).toBeNull()
      // A button holds phrasing content only.
      expect(buttons[0].querySelector('div, dl, dt, dd, p, ul, li')).toBeNull()
    }
    // The link text is the row: path, tags and figures.
    expect(rowLink(PATH_CARD_A)).toHaveAccessibleName(
      `${PATH_CARD_A} ref=customer_funds pop=pop_a agent=v_issuer Current balance 9,000.00 USD ` +
        'Movement net (diagnostic total) 8,800.00 USD · n=12 Opening balance 500.00 USD Scheduled 12.50 USD · n=2',
    )
    session.stop()
  })

  it('a product heading opens Movements with product set and every other filter All', async () => {
    const { server, session, user } = await mountApp()
    await choose(productSelect(), 'p_card', session)
    const requests = server.calls.length
    await user.click(headingLink('p_card'))
    onMovements()
    expect(filterValues()).toEqual(['p_card', ALL, ALL, ALL, ALL, ALL])
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(shownIds()).toEqual(['xfer_1', 'xfer_4', 'xfer_5'])
    expect(movementList()).toHaveFocus()
    // The holder Balances was scoped to is not part of a heading link.
    expect(session.getState().ui.scope[filterKey('accounts', 'holder')]).toBeUndefined()
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('a heading of a built-in Pop or MAL container filters by that product_id', async () => {
    const { session, user } = await mountApp()
    // The default scope is the first id in sort order: the MAL container.
    expect(productSelect().value).toBe('MAL_X')
    await user.click(headingLink('MAL_X'))
    onMovements()
    // No held transfer names it and it is no vendor product: the control
    // still states the filter, and the list is empty.
    expect(filter('Product').value).toBe('MAL_X')
    expect(optionsOf('Product')).toContain('MAL_X')
    expect(shownIds()).toEqual([])
    expect(within(movementList()).getByText('(no held line matches the filters)')).toBeInTheDocument()
    expect(movementList()).toHaveFocus()

    await backToBalances(user)
    await choose(productSelect(), 'pop_a', session)
    await user.click(headingLink('pop_a'))
    expect(filterValues()).toEqual(['pop_a', ALL, ALL, ALL, ALL, ALL])
    session.stop()
  })

  it('a row that carries pop_id sets product, container and holder; claim stays All', async () => {
    const { session, user } = await mountApp()
    await choose(productSelect(), 'p_card', session)
    await choose(popSelect()!, 'pop_b', session)
    await choose(popSelect()!, 'All Pops', session)
    await user.click(rowLink(PATH_CARD_A))
    onMovements()
    expect(filterValues()).toEqual(['p_card', 'customer_funds', ALL, 'pop_a', ALL, ALL])
    expect(session.getState().ui.scope[filterKey('accounts', 'claim')]).toBeUndefined()
    expect(shownIds()).toEqual(['xfer_1'])
    expect(movementList()).toHaveFocus()

    // The row's own Pop, not the one Balances is scoped to.
    await backToBalances(user)
    await choose(popSelect()!, 'pop_a', session)
    await choose(popSelect()!, 'All Pops', session)
    await user.click(rowLink(PATH_CARD_B))
    expect(filterValues()).toEqual(['p_card', 'customer_funds', ALL, 'pop_b', ALL, ALL])
    expect(shownIds()).toEqual([])
    session.stop()
  })

  it('a claim row sets holder and claim: a Pop claim and an issuer claim', async () => {
    const { session, user } = await mountApp()
    await choose(productSelect(), 'p_bank', session)
    // A Pop claim carries the Pop in pop_id and holder_id.
    await user.click(rowLink(PATH_BANK_POP))
    onMovements()
    expect(filterValues()).toEqual(['p_bank', 'deposits', ALL, 'pop_a', 'pop_a_deposit', ALL])
    expect(shownIds()).toEqual(['xfer_2'])
    expect(movementList()).toHaveFocus()

    // An issuer claim names the instrument in holder_id and no Pop. Balances
    // is scoped to pop_a here; the row's own holder wins.
    await backToBalances(user)
    expect(popSelect()!.value).toBe('pop_a')
    await user.click(rowLink(PATH_BANK_ISSUER))
    expect(filterValues()).toEqual(['p_bank', 'deposits', ALL, 'p_card', 'settlement_claim', ALL])
    expect(shownIds()).toEqual(['xfer_4'])
    expect(movementList()).toHaveFocus()
    session.stop()
  })

  it('a row that names a Pop through holder_id alone sets that holder, and two claims of one holder differ by claim', async () => {
    const { session, user } = await mountApp(claimWorld())
    await choose(productSelect(), 'p_bank', session)
    await choose(popSelect()!, 'All Pops', session)
    await user.click(rowLink(BANK_POP_B_HOLDER))
    expect(filterValues()).toEqual(['p_bank', 'deposit_container', ALL, 'pop_b', 'savings', ALL])

    await backToBalances(user)
    await user.click(claimLink(BANK_ISSUER, 'fees'))
    expect(filterValues()).toEqual(['p_bank', 'deposit_container', ALL, 'p_card', 'fees', ALL])
    await backToBalances(user)
    await user.click(claimLink(BANK_ISSUER, 'settlement'))
    expect(filterValues()).toEqual(['p_bank', 'deposit_container', ALL, 'p_card', 'settlement', ALL])
    session.stop()
  })

  it('a row that names no holder takes the Pop that Balances is scoped to, and none under All Pops', async () => {
    const { session, user } = await mountApp()
    await choose(productSelect(), 'p_card', session)
    // The Pop selector is on its default: one Pop, although nothing is stored.
    expect(popSelect()!.value).toBe('pop_a')
    expect(session.getState().ui.scope.accountsPop).toBeUndefined()
    await user.click(rowLink(PATH_CARD_OWN))
    onMovements()
    expect(filterValues()).toEqual(['p_card', 'own_funds', ALL, 'pop_a', ALL, ALL])
    // The one transfer of that container names no holder: hidden, as the
    // filter rule states for a row that carries none of the fields.
    expect(shownIds()).toEqual([])
    expect(movementList()).toHaveFocus()

    await backToBalances(user)
    await choose(popSelect()!, 'pop_b', session)
    await user.click(rowLink(PATH_CARD_OWN))
    expect(filterValues()).toEqual(['p_card', 'own_funds', ALL, 'pop_b', ALL, ALL])

    // All Pops: no holder is set, and the holder the link before set is reset.
    await backToBalances(user)
    await choose(popSelect()!, 'All Pops', session)
    await user.click(rowLink(PATH_CARD_OWN))
    expect(filterValues()).toEqual(['p_card', 'own_funds', ALL, ALL, ALL, ALL])
    expect(session.getState().ui.scope[filterKey('accounts', 'holder')]).toBeUndefined()
    expect(shownIds()).toEqual(['xfer_5'])
    session.stop()
  })

  it('sets no holder for a row of a product with no Pop scope, or under the All product scope', async () => {
    const { session, user } = await mountApp()
    await choose(productSelect(), 'p_card', session)
    await choose(popSelect()!, 'pop_b', session)
    // A product whose rows name no Pop has no Pop selector: the Pop chosen on
    // another product does not leak into its links.
    await choose(productSelect(), 'p_scheme', session)
    expect(popSelect()).toBeNull()
    await user.click(rowLink(PATH_SCHEME))
    expect(filterValues()).toEqual(['p_scheme', 'scheme_vault', ALL, ALL, ALL, ALL])
    expect(shownIds()).toEqual(['xfer_1', 'xfer_5'])

    await backToBalances(user)
    await choose(productSelect(), 'All', session)
    await user.click(rowLink(PATH_CARD_OWN))
    expect(filterValues()).toEqual(['p_card', 'own_funds', ALL, ALL, ALL, ALL])
    session.stop()
  })

  it('resets every filter that was set before', async () => {
    const { session, user } = await mountApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await user.selectOptions(filter('Product'), 'p_rail')
    await user.selectOptions(filter('Counterparty'), 'v_bank')
    await user.selectOptions(filter('Holder'), 'pop_a')
    await user.selectOptions(filter('Claim'), 'pop_a_deposit')
    await user.selectOptions(filter('Status'), 'executed')
    await setTick(user, tickFrom(), '6')
    await setTick(user, tickTo(), '6')
    await search(user, 'xfer_2')
    expect(shownIds()).toEqual(['xfer_2'])

    await backToBalances(user)
    await choose(productSelect(), 'p_scheme', session)
    await user.click(rowLink(PATH_SCHEME))
    // Holder and claim, which this row does not set, are back at All too.
    expect(filterValues()).toEqual(['p_scheme', 'scheme_vault', ALL, ALL, ALL, ALL])
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(shownIds()).toEqual(['xfer_1', 'xfer_5'])

    await backToBalances(user)
    await user.click(headingLink('p_scheme'))
    expect(filterValues()).toEqual(['p_scheme', ALL, ALL, ALL, ALL, ALL])
    session.stop()
  })

  it('leaves a row that names neither product nor container as plain text', async () => {
    const snapshot = makeSnapshot({
      containers: [
        { path: '[Nothing]', currency: 'USD', current_balance: 1 },
        { container_ref: 'lonely_ref', path: '[NoProduct]', currency: 'USD', current_balance: 2 },
        { product_id: 'p_card', path: '[NoRef]', currency: 'USD', current_balance: 3 },
      ],
    })
    const { session, user } = await mountApp(snapshot)
    await choose(productSelect(), 'All', session)
    const headings = screen.getAllByRole('heading', { level: 3 })
    expect(headings.map((h) => h.textContent)).toEqual(['(no product_id)', 'p_card'])
    expect(within(headings[0]).queryByRole('button')).toBeNull()
    expect(within(rowOf('[Nothing]')).queryByRole('button')).toBeNull()
    expect(within(rowOf('[Nothing]')).getByTestId('current-balance')).toHaveTextContent('1.00 USD')

    await user.click(rowLink('[NoRef]'))
    expect(filterValues()).toEqual(['p_card', ALL, ALL, ALL, ALL, ALL])
    await backToBalances(user)
    await user.click(rowLink('[NoProduct]'))
    expect(filterValues()).toEqual([ALL, 'lonely_ref', ALL, ALL, ALL, ALL])
    session.stop()
  })

  it('works by keyboard: Tab reaches the heading and the row, Enter opens the movements', async () => {
    const { session, user } = await mountApp()
    await choose(productSelect(), 'p_card', session)
    balancesRegion().focus()
    await user.tab()
    expect(headingLink('p_card')).toHaveFocus()
    await user.tab()
    expect(rowLink(PATH_CARD_OWN)).toHaveFocus()
    await user.tab()
    expect(rowLink(PATH_CARD_A)).toHaveFocus()
    await user.keyboard('{Enter}')
    onMovements()
    expect(filterValues()).toEqual(['p_card', 'customer_funds', ALL, 'pop_a', ALL, ALL])
    expect(movementList()).toHaveFocus()
    await user.keyboard('{ArrowDown}')
    expect(detailPane().textContent).toContain('transfer_id: xfer_1')

    await backToBalances(user)
    balancesRegion().focus()
    await user.tab()
    await user.keyboard('{Enter}')
    expect(filterValues()).toEqual(['p_card', ALL, ALL, ALL, ALL, ALL])
    expect(movementList()).toHaveFocus()
    session.stop()
  })

  it('keeps a focused row link under the operator when a new container sorts above it', async () => {
    const { session, es } = await mount()
    const user = userEvent.setup()
    await choose(productSelect(), 'p_card', session)
    await choose(popSelect()!, 'All Pops', session)
    const link = rowLink(PATH_CARD_B)
    link.focus()
    const early = '[Container][p_card][Customer][pop_0]'
    await emit(es, {
      event: 'state_snapshot',
      seq: 1,
      data: makeSnapshot({
        tick_id: 6,
        containers: [
          ...containers(),
          // Sorts before the focused row of the same product.
          { product_id: 'p_card', container_ref: 'customer_funds', pop_id: 'pop_0', path: early, currency: 'USD', current_balance: 1 },
        ],
      }),
    })
    expect(paths()).toEqual([PATH_CARD_OWN, early, PATH_CARD_A, PATH_CARD_B])
    // The same button, still focused: Enter opens the row the operator was on.
    expect(rowLink(PATH_CARD_B)).toBe(link)
    expect(link).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(session.getState().ui.scope[filterKey('accounts', 'holder')]).toBe('pop_b')
    session.stop()
  })

  it('does not take focus when Movements is opened by its sub-tab, and keeps the links while no stream is live', async () => {
    const { session, user } = await mountApp()
    await choose(productSelect(), 'p_scheme', session)
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(movementList()).not.toHaveFocus()
    await backToBalances(user)

    await user.click(screen.getByRole('button', { name: 'Exit' }))
    expect(session.getState().conn).toBe('exited')
    expect(rowLink(PATH_SCHEME)).toBeEnabled()
    await user.click(rowLink(PATH_SCHEME))
    onMovements()
    expect(shownIds()).toEqual(['xfer_1', 'xfer_5'])
    expect(screen.getByRole('button', { name: 'Older' })).toBeDisabled()
    await user.selectOptions(filter('Container'), ALL)
    expect(shownIds()).toEqual(['xfer_1', 'xfer_5'])
    session.stop()
  })

  it('moves focus to the containers when a link lands on Balances', async () => {
    const { session, user } = await mountApp()
    await choose(productSelect(), 'p_card', session)
    await choose(popSelect()!, 'pop_b', session)
    await user.click(screen.getByRole('tab', { name: /World$/ }))
    await act(async () => {
      session.openAccountsBalances('p_scheme')
      await settle(1)
    })
    expect(screen.getByRole('tab', { name: 'Balances' })).toHaveAttribute('aria-selected', 'true')
    expect(productSelect().value).toBe('p_scheme')
    expect(paths()).toEqual([PATH_SCHEME])
    expect(balancesRegion()).toHaveFocus()

    // The request is spent: showing Balances again does not take focus.
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await backToBalances(user)
    expect(balancesRegion()).not.toHaveFocus()
    session.stop()
  })
})

// ---- Detail-pane links on Movements (handoff 94 criterion 10; spec 60
// §In-app links, Detail panes)

describe('Accounts / Movements detail-pane links (handoff 94 criterion 10)', () => {
  beforeEach(() => MockEventSource.reset())

  const lineOf = (id: string) => {
    const line = within(movementList())
      .getAllByRole('option')
      .find((el) => el.textContent?.includes(`id=${id} `))
    if (!line) throw new Error(`no movement line for ${id}`)
    return line
  }
  const paneLinks = () =>
    within(detailPane())
      .queryAllByRole('button')
      .map((el) => `${el.getAttribute('data-link-kind')}:${el.textContent}`)

  it('links the owner, product and holder ids of the selected transfer, and no other field', async () => {
    const { session, user } = await mountApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(paneLinks()).toEqual([])

    // Both owners, the three product fields and the Pop. Container refs,
    // paths, the trigger and the status are plain text; a null is no link.
    await user.click(lineOf('xfer_1'))
    expect(paneLinks()).toEqual([
      'party:v_scheme',
      'product:p_scheme',
      'party:pop_a',
      'product:p_card',
      'party:v_issuer',
      'product:p_card',
    ])
    expect(detailPane().textContent).toContain('\n  source_agent_id: v_issuer\n')
    expect(detailPane().textContent).toContain('\n  source_container_ref: customer_funds\n')
    expect(detailPane().textContent).toContain('\n  reason_code: null\n')

    // A holder id may be a Pop or an instrument: it is a link either way.
    await user.click(lineOf('xfer_4'))
    expect(paneLinks()).toContain('any:p_card')
    // The one-sided cash leg: its null destination is no link.
    await user.click(lineOf('cash_leg_9'))
    expect(paneLinks()).toEqual(['product:p_rail', 'party:v_bank', 'product:p_bank'])
    session.stop()
  })

  it('a link opens the party or product on World; an id the snapshot lacks stays on Movements and says so', async () => {
    const { session, user } = await mountApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await user.click(lineOf('xfer_2'))

    // No vendor of the snapshot has this id: the operator stays.
    await user.click(within(detailPane()).getByRole('button', { name: 'v_bank' }))
    onMovements()
    expect(screen.getByTestId('link-notice')).toHaveTextContent('v_bank is not in the snapshot')
    expect(detailPane().textContent).toContain('transfer_id: xfer_2')

    // A holder that is a Pop opens World / Pops with that Pop.
    await user.click(within(detailPane()).getByRole('button', { name: 'pop_a' }))
    expect(session.getState().ui.section).toBe('world')
    expect(session.getState().ui.subtab.world).toBe('pops')
    expect(session.getState().ui.scope.worldPop).toBe('pop_a')
    expect(screen.queryByTestId('link-notice')).not.toBeInTheDocument()

    // A holder that is an instrument opens Agents with that product, by keyboard.
    await user.click(screen.getByRole('tab', { name: /Accounts$/ }))
    await user.click(lineOf('xfer_4'))
    // The transfer names that id twice: as its product and as the holder.
    const holder = within(detailPane())
      .getAllByRole('button', { name: 'p_card' })
      .find((el) => el.getAttribute('data-link-kind') === 'any')!
    holder.focus()
    await user.keyboard('{Enter}')
    expect(session.getState().ui.section).toBe('world')
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope.worldAgent).toBe('v_issuer')
    expect(session.getState().ui.scope.worldProduct).toBe('p_card')
    session.stop()
  })
})
