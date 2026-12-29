// Accounts section (handoff 93 criterion 10; spec 60 View D, §Scope selectors,
// §Books and Accounts). The ids below are fixture data of an invented world.

import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { NO_ROW_SELECTED } from '../format'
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
    await screen.findByText(/source_agent_id: v_issuer/)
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
