// Accounts section (handoff 93 criterion 10; spec 60 View D, §Scope selectors,
// §Books and Accounts) and its handoff 94 additions: the Movements filters
// (criteria 2 and 7; spec 60 §Web client filters and World layout) and the
// links from Balances to Movements (criterion 9; spec 60 §In-app links,
// Accounts), and the handoff 96 additions: the kind of each Balances row in
// words and its links (criteria 5, 6, 8; spec 60 §Container kinds), and the
// handoff 103 addition: `Open in Flows` on every Balances row and beside the
// ids of the Movements detail pane (criterion 8; spec 60 §Open in Flows). The
// ids below are fixture data of an invented world; the default world is the
// one captured from the engine (src/test/default-world.json).

import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { filterKey, filterKeys } from '../filters'
import { NO_ROW_SELECTED } from '../format'
import { SCOPE_ALL } from '../scope'
import { SessionContext } from '../session/context'
import { LINE_CAP } from '../session/session'
import type { Session } from '../session/session'
import { rowKey } from '../containers'
import { defaultWorld } from '../test/defaultWorld'
import { MockEventSource, connect, createServer, makeSnapshot, rec, settle } from '../test/harness'
import type { ContainerRow, Envelope, FlowNodeRef, Snapshot } from '../types'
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
/** The Movements button of a row. Since handoff 96 the row also holds the
 *  links of its kind line, which are its siblings. */
function movementsButton(row: HTMLElement): HTMLButtonElement {
  const buttons = within(row).getAllByTitle('Open the movements of this container')
  expect(buttons).toHaveLength(1)
  return buttons[0] as HTMLButtonElement
}
const rowLink = (path: string) => movementsButton(rowOf(path))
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
  return movementsButton(row)
}
const onMovements = () => {
  expect(screen.getByRole('tab', { name: /Accounts$/ })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('tab', { name: 'Movements' })).toHaveAttribute('aria-selected', 'true')
}
const backToBalances = (user: User) => user.click(screen.getByRole('tab', { name: 'Balances' }))

describe('Accounts / Balances links to Movements (handoff 94 criterion 9)', () => {
  beforeEach(() => MockEventSource.reset())

  it('makes each product heading one button and gives each container row one Movements button that keeps the row as its text', async () => {
    const { session } = await mountApp()
    await choose(productSelect(), 'All', session)
    expect(screen.getAllByRole('heading', { level: 3 }).map((h) => within(h).getByRole('button').textContent)).toEqual(ALL_IDS)
    for (const row of screen.getAllByTestId('container-row')) {
      // One Movements button per row, and no control inside it. The kind line
      // of handoff 96 is its sibling: its links are not inside the button.
      const link = movementsButton(row)
      expect(link.tagName).toBe('BUTTON')
      expect(link).toHaveAttribute('type', 'button')
      expect(link.parentElement).toBe(row)
      expect(link.querySelector('[data-field="container_ref"]')).not.toBeNull()
      expect(link.querySelector('button, a, select, input, [tabindex]')).toBeNull()
      // A button holds phrasing content only.
      expect(link.querySelector('div, dl, dt, dd, p, ul, li')).toBeNull()
      const kind = within(row).getByTestId('container-kind')
      expect(kind.parentElement).toBe(row)
      expect(link.contains(kind)).toBe(false)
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
    // Each row: the links of its kind line, then its Movements button.
    const tabThrough = async (row: HTMLElement) => {
      for (const link of within(within(row).getByTestId('container-kind')).queryAllByRole('button')) {
        await user.tab()
        expect(link).toHaveFocus()
      }
      await user.tab()
      expect(movementsButton(row)).toHaveFocus()
    }
    await tabThrough(rowOf(PATH_CARD_OWN))
    await tabThrough(rowOf(PATH_CARD_A))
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
  /** The id links of the pane. `Open in Flows`, the second action beside a
   *  party, product or holder id (handoff 103), is listed by `paneFlows`. */
  const paneLinks = () =>
    within(detailPane())
      .queryAllByRole('button')
      .filter((el) => !el.hasAttribute('data-flow-link'))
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
    // A linked party or product id is followed by `Open in Flows` (handoff 103).
    expect(detailPane().textContent).toContain('\n  source_agent_id: v_issuer · Open in Flows\n')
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

// ---- Container kinds (handoff 96 criteria 5, 6, 8; spec 60 §Gate actions and
// container kinds, Container kinds). An invented world shaped like the default
// one after handoff 92: a Pop with cash in hand and a claim at a custodian, an
// issuer whose instrument keeps the Pop's balance and its customer-funds cash,
// a custodian with its cash and the claims of the Pop and of the instrument, a
// sink product, the MAL sink, and a product that is none of those.

const K_POP_CASH = '[Kind][pop_a][Cash]'
const K_CARD_CASH = '[Kind][p_card][CustomerFundsCash]'
const K_CARD_BALANCE = '[Kind][p_card][CustomerFunds][pop_a]'
const K_BANK_CASH = '[Kind][p_bank][Cash]'
const K_BANK_POP = '[Kind][p_bank][Deposit][pop_a][pop_a_deposit]'
const K_BANK_SETTLEMENT = '[Kind][p_bank][Deposit][p_card][settlement]'
const K_BANK_FEES = '[Kind][p_bank][Deposit][p_card][fees]'
const K_SINK = '[Kind][p_sink][Sink]'
const K_MAL = '[Kind][MAL_X][Sink]'
const K_RAIL = '[Kind][p_rail][Vault]'

function kindRow(product: string, ref: string, path: string, extra: Partial<ContainerRow> = {}): ContainerRow {
  return {
    agent_id: null,
    product_id: product,
    container_ref: ref,
    pop_id: null,
    holder_id: null,
    claim_ref: null,
    path,
    currency: 'USD',
    is_sink: false,
    current_balance: 100,
    movement_net: money('100.00'),
    movement_count: 1,
    ...extra,
  }
}

/** One row of each kind, and two issuer claims that differ in `claim_ref`.
 *  The order is not the display order. */
function kindContainers(): ContainerRow[] {
  return [
    kindRow('p_rail', 'rail_vault', K_RAIL, { agent_id: 'v_rail' }),
    kindRow('MAL_X', 'mal_sink_container', K_MAL, { agent_id: 'MAL_X', is_sink: true }),
    kindRow('p_sink', 'sink_vault', K_SINK, { agent_id: 'v_sink', is_sink: true }),
    kindRow('p_bank', 'deposit_container', K_BANK_FEES, { agent_id: 'v_bank', holder_id: 'p_card', claim_ref: 'fees' }),
    kindRow('p_bank', 'deposit_container', K_BANK_SETTLEMENT, {
      agent_id: 'v_bank',
      holder_id: 'p_card',
      claim_ref: 'settlement',
    }),
    kindRow('p_bank', 'deposit_container', K_BANK_POP, {
      agent_id: 'v_bank',
      pop_id: 'pop_a',
      holder_id: 'pop_a',
      claim_ref: 'pop_a_deposit',
    }),
    kindRow('p_bank', 'custodian_cash_container', K_BANK_CASH, { agent_id: 'v_bank', current_balance: 5000 }),
    // The Pop's balance on the instrument: a holder and no claim.
    kindRow('p_card', 'customer_funds_container', K_CARD_BALANCE, { agent_id: 'v_issuer', pop_id: 'pop_a', holder_id: 'pop_a' }),
    kindRow('p_card', 'customer_funds_cash_container', K_CARD_CASH, { agent_id: 'v_issuer' }),
    kindRow('pop_a', 'pop_cash', K_POP_CASH, { agent_id: 'pop_a' }),
  ]
}

const kindProduct = (id: string, productClass: string) => ({ product_id: id, product_label: id, product_class: productClass })
const kindVendor = (id: string, product: string, productClass: string) => ({
  vendor_id: id,
  vendor_label: id,
  operational: true,
  products: { [product]: kindProduct(product, productClass) },
})

function kindVendors(): NonNullable<Snapshot['vendors']> {
  return {
    v_issuer: kindVendor('v_issuer', 'p_card', 'RetailPayment-Card-Prepaid'),
    v_bank: kindVendor('v_bank', 'p_bank', 'CustodianProduct'),
    v_sink: kindVendor('v_sink', 'p_sink', 'SinkProduct'),
    v_rail: kindVendor('v_rail', 'p_rail', 'GenericProduct'),
  }
}

function kindWorld(rows: ContainerRow[] = kindContainers(), over: Partial<Snapshot> = {}): Snapshot {
  const base = makeSnapshot()
  return makeSnapshot({
    containers: rows,
    vendors: kindVendors(),
    pops: {
      pop_a: { ...base.pops!.pop_a, custodian_vendor_id: 'v_bank', custodian_product_id: 'p_bank' },
      pop_b: { pop_id: 'pop_b', pop_label: 'Pop B', pop_count: 10 },
    },
    ...over,
  })
}

const kindLine = (path: string) => within(rowOf(path)).getByTestId('container-kind')
const statementOf = (path: string) => within(rowOf(path)).getByTestId('container-statement').textContent
/** `kind id | statement` of every shown row, in display order. */
const shownKinds = () =>
  screen.getAllByTestId('container-row').map((row) => {
    const lines = within(row).getAllByTestId('container-kind')
    // Exactly one kind per row.
    expect(lines).toHaveLength(1)
    return `${lines[0].getAttribute('data-kind')} | ${within(lines[0]).getByTestId('container-statement').textContent}`
  })
/** `link kind:text` of every link on the kind line of a row, in order: the
 *  id links and `Backing cash`. The `Open in Flows` actions that close the
 *  line (handoff 103) are listed by `flowActions`. */
const kindLinks = (path: string) =>
  within(kindLine(path))
    .queryAllByRole('button')
    .filter((el) => !el.hasAttribute('data-flow-link'))
    .map((el) => `${el.getAttribute('data-link-kind') ?? 'action'}:${el.textContent}`)
/** The `Open in Flows` actions of a row, in order: `visible text | accessible name`. */
const flowActions = (path: string) =>
  [...rowOf(path).querySelectorAll<HTMLElement>('button[data-flow-link]')].map(
    (el) => `${el.textContent} | ${el.getAttribute('aria-label')}`,
  )
/** One `Open in Flows` action of a row, by what it opens: a product id, `<Pop id> (Pop)` or `<MAL id> (MAL)`. */
const flowAction = (path: string, what: string) => within(kindLine(path)).getByRole('button', { name: `Open in Flows: ${what}` })
const kindLink = (path: string, name: string) => within(kindLine(path)).getByRole('button', { name })
const backingCash = (path: string) => within(kindLine(path)).getByRole('button', { name: 'Backing cash' })
const markedPaths = () =>
  screen
    .getAllByTestId('container-row')
    .filter((row) => row.getAttribute('aria-current') === 'true')
    .map((row) => row.querySelector('[data-field="path"]')?.textContent ?? '')
/** The Accounts / Movements filters that are set, whatever their value. */
const accountsFilterKeys = (session: Session) => {
  const keys = new Set(filterKeys('accounts'))
  return Object.keys(session.getState().ui.scope).filter((key) => keys.has(key))
}
const onBalances = (session: Session) => {
  expect(session.getState().ui.section).toBe('accounts')
  expect(session.getState().ui.subtab.accounts).toBe('balances')
  expect(screen.getByRole('tab', { name: /Accounts$/ })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('tab', { name: 'Balances' })).toHaveAttribute('aria-selected', 'true')
}
/** The operator is on World, and no link opened Movements on the way. */
const onWorld = (session: Session, subtab: 'agents' | 'pops') => {
  const ui = session.getState().ui
  expect(ui.section).toBe('world')
  expect(ui.subtab.world).toBe(subtab)
  expect(ui.subtab.accounts).toBe('balances')
  expect(accountsFilterKeys(session)).toEqual([])
  expect(screen.getByRole('tab', { name: /World$/ })).toHaveAttribute('aria-selected', 'true')
  expect(screen.queryByRole('listbox', { name: 'Accounts movements' })).toBeNull()
  expect(screen.queryByTestId('link-notice')).not.toBeInTheDocument()
}
const backToAccounts = (user: User) => user.click(screen.getByRole('tab', { name: /Accounts$/ }))

describe('Accounts / Balances container kinds (handoff 96 criterion 5)', () => {
  beforeEach(() => MockEventSource.reset())

  it('states exactly one kind on every row, each of the eight kinds with its statement', async () => {
    const { session } = await mount(kindWorld())
    await choose(productSelect(), 'All', session)
    expect(shownKinds()).toEqual([
      'mal_sink | MAL sink',
      'custodian_cash | Custodian cash of p_bank',
      'claim | Claim of p_card · fees, held at p_bank',
      'claim | Claim of p_card · settlement, held at p_bank',
      'claim | Claim of pop_a · pop_a_deposit, held at p_bank',
      'customer_funds_cash | Customer-funds cash of p_card',
      'instrument_balance | Instrument balance of pop_a, held at p_card',
      'cash | Cash of p_rail',
      'sink | Sink of p_sink',
      'cash_in_hand | Cash in hand of pop_a',
    ])
    expect(new Set(shownKinds().map((line) => line.split(' | ')[0])).size).toBe(8)
    session.stop()
  })

  // Criterion 11: each container kind on the default world. The rows below
  // are the `containers[]` identity fields the server emits for its default
  // config (read from `SimulationEngine.build_snapshot()` after three ticks),
  // with the vendors' product classes, the Pop and the `MAL` id of that
  // snapshot. They are fixture data: the client names none of these ids.
  it('states the kind of every container row of the default world', async () => {
    type Wire = [agent: string, product: string, ref: string, holder: string | null, claim: string | null, pop: string | null, sink: boolean, path: string]
    const wire: Wire[] = [
      ['MAL', 'MAL', 'mal_sink_container', null, null, null, true, '[Sink][MAL]'],
      ['pop_main', 'pop_main', 'pop_cash', null, null, null, false, '[Cash][pop_main]'],
      ['vendor_funding_row', 'prod_bank_transfer', 'rail_settlement_container', null, null, null, true, '[Container][prod_bank_transfer][Settlement]'],
      ['vendor_alpha', 'prod_prepaid_alpha', 'customer_funds_cash_container', null, null, null, false, '[Container][prod_prepaid_alpha][Customer-Cash]'],
      ['vendor_alpha', 'prod_prepaid_alpha', 'customer_funds_container', 'pop_main', null, 'pop_main', false, '[Container][prod_prepaid_alpha][Customer][pop_main]'],
      ['vendor_beta', 'prod_prepaid_beta', 'customer_funds_cash_container', null, null, null, false, '[Container][prod_prepaid_beta][Customer-Cash]'],
      ['vendor_beta', 'prod_prepaid_beta', 'customer_funds_container', 'pop_main', null, 'pop_main', false, '[Container][prod_prepaid_beta][Customer][pop_main]'],
      ['vendor_processor', 'prod_processor_services', 'processor_settlement_container', null, null, null, true, '[Container][prod_processor_services][Settlement]'],
      ['vendor_proto_bank', 'prod_proto_bank_deposits', 'custodian_cash_container', null, null, null, false, '[Container][prod_proto_bank_deposits][Cash]'],
      ['vendor_proto_bank', 'prod_proto_bank_deposits', 'deposit_container', 'pop_main', 'own_funds', 'pop_main', false, '[Container][prod_proto_bank_deposits][Deposit][pop_main][own_funds]'],
      ['vendor_proto_bank', 'prod_proto_bank_deposits', 'deposit_container', 'prod_prepaid_alpha', 'fees', null, false, '[Container][prod_proto_bank_deposits][Deposit][prod_prepaid_alpha][fees]'],
      ['vendor_proto_bank', 'prod_proto_bank_deposits', 'deposit_container', 'prod_prepaid_alpha', 'settlement', null, false, '[Container][prod_proto_bank_deposits][Deposit][prod_prepaid_alpha][settlement]'],
      ['vendor_proto_bank', 'prod_proto_bank_deposits', 'deposit_container', 'prod_prepaid_beta', 'fees', null, false, '[Container][prod_proto_bank_deposits][Deposit][prod_prepaid_beta][fees]'],
      ['vendor_proto_bank', 'prod_proto_bank_deposits', 'deposit_container', 'prod_prepaid_beta', 'settlement', null, false, '[Container][prod_proto_bank_deposits][Deposit][prod_prepaid_beta][settlement]'],
      ['vendor_scheme', 'prod_scheme_access', 'scheme_settlement_container', null, null, null, true, '[Container][prod_scheme_access][Settlement]'],
    ]
    const rows: ContainerRow[] = wire.map(([agent, product, ref, holder, claim, pop, sink, path]) => ({
      agent_id: agent,
      product_id: product,
      container_ref: ref,
      pop_id: pop,
      holder_id: holder,
      claim_ref: claim,
      path,
      currency: 'USD',
      is_sink: sink,
      current_balance: 100,
      opening_balance: 0,
      scheduled_total: 0,
      scheduled_count: 0,
      movement_net: money('100.00'),
      movement_count: 1,
    }))
    const classes: [vendor: string, product: string, productClass: string][] = [
      ['vendor_acquirer_row', 'prod_acquiring', 'SinkProduct'],
      ['vendor_alpha', 'prod_prepaid_alpha', 'RetailPayment-Card-Prepaid'],
      ['vendor_beta', 'prod_prepaid_beta', 'RetailPayment-Card-Prepaid'],
      ['vendor_funding_row', 'prod_bank_transfer', 'SinkProduct'],
      ['vendor_merchants_row', 'prod_card_acceptance', 'SinkChannelProduct'],
      ['vendor_processor', 'prod_processor_services', 'SinkProduct'],
      ['vendor_proto_bank', 'prod_proto_bank_deposits', 'CustodianProduct'],
      ['vendor_scheme', 'prod_scheme_access', 'SinkProduct'],
    ]
    const base = makeSnapshot()
    const world = makeSnapshot({
      containers: rows,
      vendors: Object.fromEntries(classes.map(([vendor, product, productClass]) => [vendor, kindVendor(vendor, product, productClass)])),
      pops: {
        pop_main: {
          pop_id: 'pop_main',
          pop_label: 'Main',
          pop_count: 10,
          custodian_vendor_id: 'vendor_proto_bank',
          custodian_product_id: 'prod_proto_bank_deposits',
        },
      },
      mal: { ...base.mal, mal_id: 'MAL' },
    })
    const { session } = await mount(world)
    await choose(productSelect(), 'All', session)
    expect(shownKinds()).toEqual([
      'mal_sink | MAL sink',
      'cash_in_hand | Cash in hand of pop_main',
      'sink | Sink of prod_bank_transfer',
      'customer_funds_cash | Customer-funds cash of prod_prepaid_alpha',
      'instrument_balance | Instrument balance of pop_main, held at prod_prepaid_alpha',
      'customer_funds_cash | Customer-funds cash of prod_prepaid_beta',
      'instrument_balance | Instrument balance of pop_main, held at prod_prepaid_beta',
      'sink | Sink of prod_processor_services',
      'custodian_cash | Custodian cash of prod_proto_bank_deposits',
      'claim | Claim of pop_main · own_funds, held at prod_proto_bank_deposits',
      'claim | Claim of prod_prepaid_alpha · fees, held at prod_proto_bank_deposits',
      'claim | Claim of prod_prepaid_alpha · settlement, held at prod_proto_bank_deposits',
      'claim | Claim of prod_prepaid_beta · fees, held at prod_proto_bank_deposits',
      'claim | Claim of prod_prepaid_beta · settlement, held at prod_proto_bank_deposits',
      'sink | Sink of prod_scheme_access',
    ])
    // The Pop's claim: holder, custodian product, custodian vendor, backing cash.
    const claim = '[Container][prod_proto_bank_deposits][Deposit][pop_main][own_funds]'
    expect(kindLine(claim)).toHaveTextContent(
      /^Claim of pop_main · own_funds, held at prod_proto_bank_deposits \(vendor vendor_proto_bank\) · Backing cash · Open in Flows: prod_proto_bank_deposits · Open in Flows: pop_main$/,
    )
    expect(kindLinks(claim)).toEqual(['holder:pop_main', 'product:prod_proto_bank_deposits', 'party:vendor_proto_bank', 'action:Backing cash'])
    // An issuer's claim is held by the instrument, a product: a holder link too.
    expect(kindLinks('[Container][prod_proto_bank_deposits][Deposit][prod_prepaid_beta][fees]')).toEqual([
      'holder:prod_prepaid_beta',
      'product:prod_proto_bank_deposits',
      'party:vendor_proto_bank',
      'action:Backing cash',
    ])
    // Cash in hand names the Pop as its holder; an instrument balance too.
    expect(kindLinks('[Cash][pop_main]')).toEqual(['holder:pop_main'])
    expect(kindLinks('[Container][prod_prepaid_alpha][Customer][pop_main]')).toEqual([
      'holder:pop_main',
      'product:prod_prepaid_alpha',
      'party:vendor_alpha',
      'action:Backing cash',
    ])
    session.stop()
  })

  it('sets the kind word apart and keeps the row figures under it', async () => {
    const { session } = await mount(kindWorld())
    await choose(productSelect(), 'All', session)
    const words = (path: string) => within(kindLine(path)).getByTestId('container-kind-word')
    expect(words(K_POP_CASH)).toHaveTextContent(/^Cash in hand$/)
    expect(words(K_BANK_POP)).toHaveTextContent(/^Claim$/)
    expect(words(K_CARD_BALANCE)).toHaveTextContent(/^Instrument balance$/)
    expect(words(K_CARD_CASH)).toHaveTextContent(/^Customer-funds cash$/)
    expect(words(K_BANK_CASH)).toHaveTextContent(/^Custodian cash$/)
    expect(words(K_MAL)).toHaveTextContent(/^MAL sink$/)
    expect(words(K_SINK)).toHaveTextContent(/^Sink$/)
    expect(words(K_RAIL)).toHaveTextContent(/^Cash$/)
    expect(words(K_BANK_POP)).toHaveClass('font-bold')
    // The statement is the kind line's own text; the row keeps its path, tags
    // and figures in the Movements button.
    expect(rowLink(K_BANK_CASH)).toHaveAccessibleName(
      `${K_BANK_CASH} ref=custodian_cash_container agent=v_bank Current balance 5,000.00 USD ` +
        'Movement net (diagnostic total) 100.00 USD · n=1',
    )
    expect(rowLink(K_BANK_CASH)).not.toHaveTextContent('Custodian cash')
    session.stop()
  })

  it('names the holder, the claim ref and the custodian product of a claim, and its vendor when the snapshot names one', async () => {
    const { session } = await mount(kindWorld())
    await choose(productSelect(), 'p_bank', session)
    await choose(popSelect()!, 'All Pops', session)
    expect(statementOf(K_BANK_POP)).toBe('Claim of pop_a · pop_a_deposit, held at p_bank')
    expect(kindLine(K_BANK_POP)).toHaveTextContent(
      /^Claim of pop_a · pop_a_deposit, held at p_bank \(vendor v_bank\) · Backing cash · Open in Flows: p_bank · Open in Flows: pop_a$/,
    )
    expect(kindLinks(K_BANK_POP)).toEqual(['holder:pop_a', 'product:p_bank', 'party:v_bank', 'action:Backing cash'])
    // Two claims of one holder differ in the claim ref they name.
    expect(statementOf(K_BANK_SETTLEMENT)).toBe('Claim of p_card · settlement, held at p_bank')
    expect(statementOf(K_BANK_FEES)).toBe('Claim of p_card · fees, held at p_bank')
    // The holder is a holder link, a Pop or a product: the session resolves
    // it, a Pop first (`openHolder`). The custodian stays a product link.
    expect(kindLinks(K_BANK_FEES)).toEqual(['holder:p_card', 'product:p_bank', 'party:v_bank', 'action:Backing cash'])
    // The claim ref is text, not a link.
    expect(within(kindLine(K_BANK_FEES)).queryByRole('button', { name: 'fees' })).toBeNull()
    session.stop()
  })

  it('links the ids of every other kind, and offers Backing cash only where a holder is named', async () => {
    const { session } = await mount(kindWorld())
    await choose(productSelect(), 'All', session)
    // Cash in hand: the Pop, its holder. There is no custodian and no vendor.
    expect(kindLinks(K_POP_CASH)).toEqual(['holder:pop_a'])
    expect(kindLine(K_POP_CASH)).toHaveTextContent(/^Cash in hand of pop_a · Open in Flows$/)
    // The cash kinds and the sink: the product, and the vendor that owns it.
    expect(kindLinks(K_CARD_CASH)).toEqual(['product:p_card', 'party:v_issuer'])
    expect(kindLine(K_CARD_CASH)).toHaveTextContent(/^Customer-funds cash of p_card \(vendor v_issuer\) · Open in Flows$/)
    expect(kindLinks(K_BANK_CASH)).toEqual(['product:p_bank', 'party:v_bank'])
    expect(kindLinks(K_SINK)).toEqual(['product:p_sink', 'party:v_sink'])
    expect(kindLinks(K_RAIL)).toEqual(['product:p_rail', 'party:v_rail'])
    // The MAL sink names MAL as a party.
    expect(kindLinks(K_MAL)).toEqual(['party:MAL_X'])
    expect(kindLine(K_MAL)).toHaveTextContent(/^MAL sink \(party MAL_X\) · Open in Flows$/)
    // An instrument balance: holder, instrument, vendor, backing cash.
    expect(kindLinks(K_CARD_BALANCE)).toEqual(['holder:pop_a', 'product:p_card', 'party:v_issuer', 'action:Backing cash'])
    expect(kindLine(K_CARD_BALANCE)).toHaveTextContent(
      /^Instrument balance of pop_a, held at p_card \(vendor v_issuer\) · Backing cash · Open in Flows: p_card · Open in Flows: pop_a$/,
    )
    const offered = screen
      .getAllByTestId('container-row')
      .filter((row) => within(row).queryByRole('button', { name: 'Backing cash' }) !== null)
      .map((row) => row.querySelector('[data-field="path"]')?.textContent)
    expect(offered).toEqual([K_BANK_FEES, K_BANK_SETTLEMENT, K_BANK_POP, K_CARD_BALANCE])
    session.stop()
  })

  it('reads the table top to bottom', async () => {
    const rows = [
      // A Pop's own product is cash in hand, sink flag or not, holder or not.
      kindRow('pop_a', 'pop_cash', '[P][pop sink]', { is_sink: true }),
      kindRow('pop_a', 'pop_other', '[P][pop holder]', { holder_id: 'p_card', claim_ref: 'odd' }),
      // A holder and a claim ref make a claim, on a sink product too, on the
      // MAL product too, and whatever the container ref says.
      kindRow('p_sink', 'sink_vault', '[P][sink claim]', { is_sink: true, holder_id: 'pop_a', claim_ref: 'c1' }),
      kindRow('MAL_X', 'mal_sink_container', '[P][mal claim]', { is_sink: true, holder_id: 'pop_a', claim_ref: 'c2' }),
      kindRow('p_card', 'customer_funds_cash_container', '[P][cfc claim]', { holder_id: 'pop_a', claim_ref: 'c3' }),
      // `customer_funds_cash_container` with a holder is not customer-funds cash.
      kindRow('p_card', 'customer_funds_cash_container', '[P][cfc holder]', { holder_id: 'pop_a' }),
      // A row that names its holder in `pop_id` alone has a holder.
      kindRow('p_card', 'customer_funds_cash_container', '[P][cfc pop]', { pop_id: 'pop_b' }),
      // Customer-funds cash goes before custodian cash and before the sinks.
      kindRow('p_bank', 'customer_funds_cash_container', '[P][bank cfc]'),
      kindRow('p_sink', 'customer_funds_cash_container', '[P][sink cfc]', { is_sink: true }),
      // A custodian's row that is a sink is a sink, not custodian cash.
      kindRow('p_bank', 'drain', '[P][bank sink]', { is_sink: true }),
      kindRow('p_bank', 'other_cash', '[P][bank other]'),
      // The MAL product is the MAL sink whether or not the row says sink.
      kindRow('MAL_X', 'mal_other', '[P][mal plain]'),
      // A holder that is an empty string or null is no holder.
      kindRow('p_rail', 'rail_vault', '[P][rail empty holder]', { holder_id: '', claim_ref: 'c4' }),
    ]
    const { session } = await mount(kindWorld(rows))
    await choose(productSelect(), 'All', session)
    const byPath = Object.fromEntries(
      screen
        .getAllByTestId('container-row')
        .map((row) => [
          row.querySelector('[data-field="path"]')?.textContent ?? '',
          within(row).getByTestId('container-statement').textContent,
        ]),
    )
    expect(byPath).toEqual({
      '[P][pop sink]': 'Cash in hand of pop_a',
      '[P][pop holder]': 'Cash in hand of pop_a',
      '[P][sink claim]': 'Claim of pop_a · c1, held at p_sink',
      '[P][mal claim]': 'Claim of pop_a · c2, held at MAL_X',
      '[P][cfc claim]': 'Claim of pop_a · c3, held at p_card',
      '[P][cfc holder]': 'Instrument balance of pop_a, held at p_card',
      '[P][cfc pop]': 'Instrument balance of pop_b, held at p_card',
      '[P][bank cfc]': 'Customer-funds cash of p_bank',
      '[P][sink cfc]': 'Customer-funds cash of p_sink',
      '[P][bank sink]': 'Sink of p_bank',
      '[P][bank other]': 'Custodian cash of p_bank',
      '[P][mal plain]': 'MAL sink',
      '[P][rail empty holder]': 'Cash of p_rail',
    })
    session.stop()
  })

  it('follows the snapshot: the kind changes when the snapshot does', async () => {
    const { session, es } = await mount(kindWorld())
    await choose(productSelect(), 'All', session)
    expect(statementOf(K_BANK_CASH)).toBe('Custodian cash of p_bank')
    expect(statementOf(K_POP_CASH)).toBe('Cash in hand of pop_a')
    expect(statementOf(K_MAL)).toBe('MAL sink')
    expect(kindLinks(K_BANK_CASH)).toEqual(['product:p_bank', 'party:v_bank'])

    // The same rows in another world: the bank is no custodian and belongs to
    // another vendor, the first Pop is gone, MAL has another id.
    const vendors = kindVendors()
    delete vendors.v_bank
    vendors.v_other = kindVendor('v_other', 'p_bank', 'GenericProduct')
    const base = makeSnapshot()
    await emit(es, {
      event: 'state_snapshot',
      seq: 1,
      data: kindWorld(kindContainers(), {
        vendors,
        pops: { pop_b: { pop_id: 'pop_b', pop_label: 'Pop B', pop_count: 10 } },
        mal: { ...base.mal, mal_id: 'MAL_Y' },
      }),
    })
    expect(statementOf(K_BANK_CASH)).toBe('Cash of p_bank')
    expect(kindLinks(K_BANK_CASH)).toEqual(['product:p_bank', 'party:v_other'])
    expect(statementOf(K_POP_CASH)).toBe('Cash of pop_a')
    expect(kindLinks(K_POP_CASH)).toEqual(['product:pop_a'])
    // The row still says sink, so it is a sink; it is no longer MAL's.
    expect(statementOf(K_MAL)).toBe('Sink of MAL_X')
    // A claim is a claim whatever the product: its vendor follows the snapshot.
    // The first Pop left the snapshot: its id is a holder still, and no Pop
    // to open in Flows, so the row offers the product alone.
    expect(kindLine(K_BANK_POP)).toHaveTextContent(
      /^Claim of pop_a · pop_a_deposit, held at p_bank \(vendor v_other\) · Backing cash · Open in Flows$/,
    )
    expect(flowActions(K_BANK_POP)).toEqual(['Open in Flows | Open in Flows: p_bank'])

    // No vendor carries the product: the vendor is left out, not invented.
    await emit(es, { event: 'state_snapshot', seq: 2, data: kindWorld(kindContainers(), { vendors: {} }) })
    expect(kindLine(K_BANK_CASH)).toHaveTextContent(/^Cash of p_bank · Open in Flows$/)
    expect(kindLinks(K_BANK_POP)).toEqual(['holder:pop_a', 'product:p_bank', 'action:Backing cash'])
    // The instrument left the snapshot with its vendor: its id is no longer a
    // product the client knows. It is still the holder the row names, so the
    // link stays a holder link and the session resolves it, or says so.
    expect(kindLinks(K_BANK_FEES)).toEqual(['holder:p_card', 'product:p_bank', 'action:Backing cash'])
    expect(within(rowOf(K_BANK_POP)).queryByTestId('container-vendor')).toBeNull()
    session.stop()
  })

  it('omits what a row does not carry and shows ids as literal text', async () => {
    const odd = '<b>p_odd</b>'
    const rows = [
      // No product at all: nothing to link, nothing to back.
      { path: '[O][nothing]', currency: 'USD', current_balance: 1 },
      { path: '[O][holder only]', holder_id: 'pop_a', claim_ref: 'c', currency: 'USD' },
      kindRow(odd, 'vault', '[O][markup]', { holder_id: '<i>h</i>', claim_ref: '<u>c</u>' }),
    ]
    const { session, view } = await mount(kindWorld(rows))
    await choose(productSelect(), 'All', session)
    expect(statementOf('[O][nothing]')).toBe('Cash of (no product)')
    expect(kindLinks('[O][nothing]')).toEqual([])
    expect(within(rowOf('[O][nothing]')).queryByRole('button')).toBeNull()
    expect(statementOf('[O][holder only]')).toBe('Claim of pop_a · c, held at (no product)')
    // The holder is known; there is no product to open or to back.
    expect(kindLinks('[O][holder only]')).toEqual(['holder:pop_a'])
    expect(statementOf('[O][markup]')).toBe(`Claim of <i>h</i> · <u>c</u>, held at ${odd}`)
    expect(kindLinks('[O][markup]')).toEqual(['holder:<i>h</i>', `product:${odd}`, 'action:Backing cash'])
    expect(view.container.querySelector('b, i, u')).toBeNull()
    session.stop()
  })

  it('nests no interactive element in another', async () => {
    const { session, view } = await mount(kindWorld())
    await choose(productSelect(), 'All', session)
    const region = balancesRegion()
    expect(region.querySelectorAll('button').length).toBeGreaterThan(20)
    for (const button of region.querySelectorAll('button')) {
      expect(button.querySelector('button, a, select, input, [tabindex]')).toBeNull()
      expect(button.parentElement?.closest('button, a')).toBeNull()
      expect(button).toHaveAttribute('type', 'button')
    }
    expect(view.container.querySelector('button button, a button, button a')).toBeNull()
    for (const row of screen.getAllByTestId('container-row')) {
      // The row is a list item, not a control of its own.
      expect(row.tagName).toBe('LI')
      expect(row).not.toHaveAttribute('role')
      expect(row).not.toHaveAttribute('tabindex')
      expect(within(row).getByTestId('container-kind').nextElementSibling).toBe(movementsButton(row))
    }
    session.stop()
  })
})

describe('Accounts / Balances kind-line links (handoff 96 criteria 6 and 8)', () => {
  beforeEach(() => MockEventSource.reset())

  /** Activate a link of the kind line by click or by keyboard. */
  const activate = async (user: User, link: HTMLElement, how: 'click' | 'keyboard') => {
    if (how === 'click') {
      await user.click(link)
      return
    }
    link.focus()
    expect(link).toHaveFocus()
    await user.keyboard('{Enter}')
  }

  async function onBank() {
    const ctx = await mountApp(kindWorld())
    await choose(productSelect(), 'p_bank', ctx.session)
    await choose(popSelect()!, 'All Pops', ctx.session)
    return ctx
  }

  it.each(['click', 'keyboard'] as const)('the holder of a Pop-held claim opens World / Pops with that Pop (%s)', async (how) => {
    const { session, user } = await onBank()
    const opened = vi.spyOn(session, 'openAccountsMovements')
    await activate(user, kindLink(K_BANK_POP, 'pop_a'), how)
    onWorld(session, 'pops')
    expect(session.getState().ui.scope.worldPop).toBe('pop_a')
    expect(screen.getByRole('tabpanel', { name: 'World Pops' })).toBeInTheDocument()
    expect(opened).not.toHaveBeenCalled()
    session.stop()
  })

  it.each(['click', 'keyboard'] as const)(
    'the holder of an issuer-held claim opens World / Agents with that product selected (%s)',
    async (how) => {
      const { session, user } = await onBank()
      const opened = vi.spyOn(session, 'openAccountsMovements')
      await activate(user, kindLink(K_BANK_SETTLEMENT, 'p_card'), how)
      onWorld(session, 'agents')
      expect(session.getState().ui.scope.worldAgent).toBe('v_issuer')
      expect(session.getState().ui.scope.worldProduct).toBe('p_card')
      expect(opened).not.toHaveBeenCalled()
      session.stop()
    },
  )

  it.each(['click', 'keyboard'] as const)('the custodian product opens World / Agents with that product selected (%s)', async (how) => {
    const { session, user } = await onBank()
    const opened = vi.spyOn(session, 'openAccountsMovements')
    await activate(user, kindLink(K_BANK_FEES, 'p_bank'), how)
    onWorld(session, 'agents')
    expect(session.getState().ui.scope.worldAgent).toBe('v_bank')
    expect(session.getState().ui.scope.worldProduct).toBe('p_bank')
    expect(opened).not.toHaveBeenCalled()
    session.stop()
  })

  it.each(['click', 'keyboard'] as const)('the vendor that owns the custodian opens World / Agents with that vendor selected (%s)', async (how) => {
    const { session, user } = await onBank()
    const opened = vi.spyOn(session, 'openAccountsMovements')
    await activate(user, kindLink(K_BANK_POP, 'v_bank'), how)
    onWorld(session, 'agents')
    expect(session.getState().ui.scope.worldAgent).toBe('v_bank')
    // The vendor, not one of its products.
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()
    expect(opened).not.toHaveBeenCalled()
    session.stop()
  })

  it.each(['click', 'keyboard'] as const)(
    'a holder that is a product opens that product also when a vendor carries the same id (%s)',
    async (how) => {
      // Spec 60: a vendor and a product may carry the same id. The holder of
      // an issuer claim is the instrument, so the link selects the product.
      const vendors = kindVendors()
      vendors.p_card = kindVendor('p_card', 'p_other', 'GenericProduct')
      const { session, user } = await mountApp(kindWorld(kindContainers(), { vendors }))
      await choose(productSelect(), 'p_bank', session)
      await choose(popSelect()!, 'All Pops', session)
      expect(kindLinks(K_BANK_SETTLEMENT)).toEqual(['holder:p_card', 'product:p_bank', 'party:v_bank', 'action:Backing cash'])
      const opened = vi.spyOn(session, 'openAccountsMovements')
      await activate(user, kindLink(K_BANK_SETTLEMENT, 'p_card'), how)
      onWorld(session, 'agents')
      expect(session.getState().ui.scope.worldAgent).toBe('v_issuer')
      expect(session.getState().ui.scope.worldProduct).toBe('p_card')
      // The gate panel of that product is the one on the page.
      expect(screen.getByRole('tabpanel', { name: 'World Agents' })).toBeInTheDocument()
      expect(screen.getByRole('region', { name: 'Gate panel p_card' })).toBeInTheDocument()
      expect(opened).not.toHaveBeenCalled()
      session.stop()
    },
  )

  // Spec 60 §Container kinds, Links: the holder id opens that Pop's World
  // view. A vendor may carry the id of a Pop; a party link of that id opens
  // the vendor, and the holder of a Balances row is the Pop all the same.
  describe('a Pop that shares its id with a vendor', () => {
    /** `pop_a` is the Pop of the claim, of the instrument balance and of the
     *  cash in hand, and also the id of a vendor with a product of its own. */
    async function onTwin() {
      const vendors = kindVendors()
      vendors.pop_a = { ...kindVendor('pop_a', 'p_twin', 'GenericProduct'), vendor_label: 'Twin Vendor' }
      const ctx = await mountApp(kindWorld(kindContainers(), { vendors }))
      await choose(productSelect(), 'All', ctx.session)
      return ctx
    }

    /** World / Pops shows that Pop; nothing of Agents was selected or shown. */
    const onThatPop = (session: Session) => {
      onWorld(session, 'pops')
      const scope = session.getState().ui.scope
      expect(scope.worldPop).toBe('pop_a')
      expect(scope.worldAgent).toBeUndefined()
      expect(scope.worldProduct).toBeUndefined()
      expect(screen.getByRole('tab', { name: 'Pops' })).toHaveAttribute('aria-selected', 'true')
      const panel = screen.getByRole('tabpanel', { name: 'World Pops' })
      expect(within(panel).getByRole('region', { name: 'Pop pop_a' })).toBeInTheDocument()
      expect(screen.queryByRole('tabpanel', { name: 'World Agents' })).toBeNull()
      expect(screen.queryByRole('region', { name: 'Vendor pop_a' })).toBeNull()
      expect(panel).toHaveFocus()
    }

    const HOLDER_ROWS: [what: string, path: string][] = [
      ['the holder of the claim', K_BANK_POP],
      ['the Pop of the cash in hand', K_POP_CASH],
      ['the holder of the instrument balance', K_CARD_BALANCE],
    ]
    const cases = HOLDER_ROWS.flatMap(([what, path]) => (['click', 'keyboard'] as const).map((how) => [what, how, path] as const))

    it.each(cases)('%s opens World / Pops with that Pop, not the vendor (%s)', async (_what, how, path) => {
      const { session, user } = await onTwin()
      const opened = vi.spyOn(session, 'openAccountsMovements')
      // The row is still what it was: the vendor of that id changes no kind.
      expect(kindLinks(path)[0]).toBe('holder:pop_a')
      await activate(user, kindLink(path, 'pop_a'), how)
      onThatPop(session)
      expect(opened).not.toHaveBeenCalled()
      session.stop()
    })

    it('the statements and the other links of those rows are as in a world with no such vendor', async () => {
      const { session, user } = await onTwin()
      expect(statementOf(K_BANK_POP)).toBe('Claim of pop_a · pop_a_deposit, held at p_bank')
      expect(statementOf(K_POP_CASH)).toBe('Cash in hand of pop_a')
      expect(kindLine(K_POP_CASH)).toHaveTextContent(/^Cash in hand of pop_a · Open in Flows$/)
      expect(kindLinks(K_BANK_POP)).toEqual(['holder:pop_a', 'product:p_bank', 'party:v_bank', 'action:Backing cash'])
      expect(kindLinks(K_POP_CASH)).toEqual(['holder:pop_a'])
      expect(kindLinks(K_CARD_BALANCE)).toEqual(['holder:pop_a', 'product:p_card', 'party:v_issuer', 'action:Backing cash'])
      // The vendor that owns the custodian still opens Agents on that vendor.
      await user.click(kindLink(K_BANK_POP, 'v_bank'))
      onWorld(session, 'agents')
      expect(session.getState().ui.scope.worldAgent).toBe('v_bank')
      expect(session.getState().ui.scope.worldProduct).toBeUndefined()
      session.stop()
    })

    it('a party link of that id still opens the vendor: only the holder of a Balances row reads the Pop first', async () => {
      const { session, user } = await onTwin()
      await user.click(kindLink(K_BANK_POP, 'pop_a'))
      onThatPop(session)
      // On World / Pops the Pop id in the title is a party link (spec 60
      // §In-app links, World): it resolves a vendor before a Pop, as before.
      const title = within(screen.getByRole('region', { name: 'Pop pop_a' })).getByRole('button', { name: 'pop_a' })
      expect(title).toHaveAttribute('data-link-kind', 'party')
      await user.click(title)
      onWorld(session, 'agents')
      expect(session.getState().ui.scope.worldAgent).toBe('pop_a')
      expect(screen.getByRole('region', { name: 'Vendor pop_a' })).toBeInTheDocument()
      session.stop()
    })
  })

  it('the links of the other kinds open the Pop, the product, the vendor and MAL', async () => {
    const { session, user } = await mountApp(kindWorld())
    await choose(productSelect(), 'All', session)
    await user.click(kindLink(K_POP_CASH, 'pop_a'))
    onWorld(session, 'pops')
    expect(session.getState().ui.scope.worldPop).toBe('pop_a')

    await backToAccounts(user)
    await user.click(kindLink(K_CARD_CASH, 'p_card'))
    onWorld(session, 'agents')
    expect(session.getState().ui.scope.worldProduct).toBe('p_card')

    await backToAccounts(user)
    await user.click(kindLink(K_CARD_BALANCE, 'pop_a'))
    onWorld(session, 'pops')

    await backToAccounts(user)
    await user.click(kindLink(K_SINK, 'v_sink'))
    onWorld(session, 'agents')
    expect(session.getState().ui.scope.worldAgent).toBe('v_sink')
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()

    await backToAccounts(user)
    await user.click(kindLink(K_MAL, 'MAL_X'))
    onWorld(session, 'agents')
    expect(session.getState().ui.scope.worldAgent).toBe('MAL_X')
    session.stop()
  })

  it('a holder the snapshot does not carry leaves the operator on Balances and says so', async () => {
    const rows = [...kindContainers(), kindRow('p_bank', 'deposit_container', '[Kind][stranger]', { holder_id: 'gone', claim_ref: 'x' })]
    const { session, user } = await mountApp(kindWorld(rows))
    await choose(productSelect(), 'p_bank', session)
    await user.click(kindLink('[Kind][stranger]', 'gone'))
    onBalances(session)
    expect(screen.getByTestId('link-notice')).toHaveTextContent('gone is not in the snapshot')
    expect(accountsFilterKeys(session)).toEqual([])
    session.stop()
  })

  it('the Movements button, and a click on the row outside any link, open Movements with the filters of the row', async () => {
    const { session, user } = await onBank()
    const opened = vi.spyOn(session, 'openAccountsMovements')
    const expected = { product: 'p_bank', container: 'deposit_container', holder: 'pop_a', claim: 'pop_a_deposit' }

    await user.click(rowLink(K_BANK_POP))
    onMovements()
    expect(filterValues()).toEqual(['p_bank', 'deposit_container', ALL, 'pop_a', 'pop_a_deposit', ALL])
    expect(movementList()).toHaveFocus()
    // Once: the button does not also fire the row.
    expect(opened.mock.calls).toEqual([[expected]])

    // The kind word, the plain words of the statement, the claim ref, the
    // vendor's bracket and the row itself are not links: each opens Movements.
    const spots: ((row: HTMLElement) => HTMLElement)[] = [
      (row) => within(row).getByTestId('container-kind-word'),
      (row) => within(row).getByText(/pop_a_deposit, held at/),
      (row) => within(row).getByTestId('container-vendor'),
      (row) => within(row).getByTestId('container-kind'),
      (row) => row,
      (row) => row.querySelector<HTMLElement>('[data-field="path"]')!,
    ]
    for (const spot of spots) {
      opened.mockClear()
      await backToBalances(user)
      await user.click(spot(rowOf(K_BANK_POP)))
      onMovements()
      expect(opened.mock.calls).toEqual([[expected]])
      expect(filterValues()).toEqual(['p_bank', 'deposit_container', ALL, 'pop_a', 'pop_a_deposit', ALL])
    }

    // By keyboard: Enter on the Movements button, once.
    opened.mockClear()
    await backToBalances(user)
    rowLink(K_BANK_SETTLEMENT).focus()
    await user.keyboard('{Enter}')
    onMovements()
    expect(opened.mock.calls).toEqual([[{ product: 'p_bank', container: 'deposit_container', holder: 'p_card', claim: 'settlement' }]])
    session.stop()
  })

  it('a row with no holder still takes the Pop that Balances is scoped to', async () => {
    const { session, user } = await mountApp(kindWorld())
    await choose(productSelect(), 'p_bank', session)
    expect(popSelect()!.value).toBe('pop_a')
    await user.click(within(rowOf(K_BANK_CASH)).getByTestId('container-kind-word'))
    onMovements()
    expect(filterValues()).toEqual(['p_bank', 'custodian_cash_container', ALL, 'pop_a', ALL, ALL])
    session.stop()
  })

  it('no link of the kind line opens Movements, and the Movements button fires no link', async () => {
    const { session, user } = await onBank()
    const movements = vi.spyOn(session, 'openAccountsMovements')
    const holder = vi.spyOn(session, 'openHolder')
    const party = vi.spyOn(session, 'openParty')
    const product = vi.spyOn(session, 'openProduct')
    const any = vi.spyOn(session, 'openId')
    const row = vi.spyOn(session, 'openBalancesRow')
    const names = ['pop_a', 'p_bank', 'v_bank', 'Backing cash']
    for (const name of names) {
      await user.click(kindLink(K_BANK_POP, name))
      expect(movements).not.toHaveBeenCalled()
      expect(accountsFilterKeys(session)).toEqual([])
      expect(session.getState().ui.subtab.accounts).toBe('balances')
      await backToAccounts(user)
    }
    // The holder goes to `openHolder`, which opens a Pop itself; the custodian
    // is a product link and its vendor a party link.
    expect(holder.mock.calls).toEqual([['pop_a']])
    expect(party.mock.calls).toEqual([['v_bank']])
    expect(product.mock.calls).toEqual([['p_bank']])
    expect(any).not.toHaveBeenCalled()
    expect(row).toHaveBeenCalledTimes(1)

    // The holder links of the other kinds go the same way: the product holder
    // of an issuer claim, the Pop of an instrument balance, the Pop of cash in hand.
    await choose(productSelect(), 'All', session)
    const others: [path: string, name: string][] = [
      [K_BANK_SETTLEMENT, 'p_card'],
      [K_CARD_BALANCE, 'pop_a'],
      [K_POP_CASH, 'pop_a'],
    ]
    for (const [path, name] of others) {
      for (const spy of [holder, party, any, row]) spy.mockClear()
      await user.click(kindLink(path, name))
      expect(holder.mock.calls).toEqual([[name]])
      // No party link and no detail-pane link fired, and Movements stayed shut.
      for (const spy of [movements, party, any, row]) expect(spy).not.toHaveBeenCalled()
      expect(accountsFilterKeys(session)).toEqual([])
      expect(session.getState().ui.subtab.accounts).toBe('balances')
      await backToAccounts(user)
    }

    for (const spy of [holder, party, product, any, row]) spy.mockClear()
    await user.click(rowLink(K_BANK_POP))
    onMovements()
    expect(movements).toHaveBeenCalledTimes(1)
    for (const spy of [holder, party, product, any, row]) expect(spy).not.toHaveBeenCalled()
    session.stop()
  })
})

describe('Accounts / Balances: Backing cash and the row a link asks for (handoff 96 criterion 6)', () => {
  beforeEach(() => MockEventSource.reset())

  it.each(['click', 'keyboard'] as const)('Backing cash of a claim shows the cash row of the same product (%s)', async (how) => {
    const { server, session, user } = await mountApp(kindWorld())
    await choose(productSelect(), 'p_bank', session)
    await choose(popSelect()!, 'All Pops', session)
    expect(markedPaths()).toEqual([])
    const requests = server.calls.length
    const link = backingCash(K_BANK_SETTLEMENT)
    if (how === 'click') await user.click(link)
    else {
      link.focus()
      await user.keyboard('{Enter}')
    }
    onBalances(session)
    expect(productSelect().value).toBe('p_bank')
    // The Pop selector stays where the operator put it.
    expect(popSelect()!.value).toBe(SCOPE_ALL)
    expect(markedPaths()).toEqual([K_BANK_CASH])
    expect(rowLink(K_BANK_CASH)).toHaveFocus()
    expect(accountsFilterKeys(session)).toEqual([])
    // Navigation inside the page: nothing is asked of the server.
    expect(server.calls.length).toBe(requests)

    // The mark is visible, and only on that row.
    const cash = rowOf(K_BANK_CASH)
    expect(cash).toHaveClass('border-l-[var(--color-accent)]')
    expect(within(cash).getByTestId('container-row-mark')).toHaveClass('tone-accent')
    expect(within(cash).getByTestId('container-row-mark')).toHaveAttribute('aria-hidden', 'true')
    // The mark is not part of the statement.
    expect(statementOf(K_BANK_CASH)).toBe('Custodian cash of p_bank')
    for (const row of screen.getAllByTestId('container-row')) {
      if (row === cash) continue
      expect(row).not.toHaveAttribute('aria-current')
      expect(row).toHaveClass('border-l-transparent')
      expect(within(row).queryByTestId('container-row-mark')).toBeNull()
    }
    session.stop()
  })

  it('Backing cash works from the All scope, from a Pop claim and from an instrument balance', async () => {
    const { session, user } = await mountApp(kindWorld())
    await choose(productSelect(), 'All', session)
    await user.click(backingCash(K_BANK_POP))
    onBalances(session)
    // Balances moves to the product of the claim.
    expect(productSelect().value).toBe('p_bank')
    expect(groupIds()).toEqual(['p_bank'])
    expect(markedPaths()).toEqual([K_BANK_CASH])
    expect(rowLink(K_BANK_CASH)).toHaveFocus()

    // An instrument balance is backed by the instrument's cash row.
    await choose(productSelect(), 'p_card', session)
    expect(markedPaths()).toEqual([])
    await user.click(backingCash(K_CARD_BALANCE))
    expect(productSelect().value).toBe('p_card')
    expect(markedPaths()).toEqual([K_CARD_CASH])
    expect(rowLink(K_CARD_CASH)).toHaveFocus()
    session.stop()
  })

  it('keeps the Pop the operator scoped Balances to', async () => {
    const rows = [
      ...kindContainers(),
      kindRow('p_bank', 'deposit_container', '[Kind][p_bank][Deposit][pop_b]', { pop_id: 'pop_b', holder_id: 'pop_b', claim_ref: 'pop_b_deposit' }),
    ]
    const { session, user } = await mountApp(kindWorld(rows))
    await choose(productSelect(), 'p_bank', session)
    await choose(popSelect()!, 'pop_b', session)
    await user.click(backingCash('[Kind][p_bank][Deposit][pop_b]'))
    expect(popSelect()!.value).toBe('pop_b')
    expect(markedPaths()).toEqual([K_BANK_CASH])
    // The claim the operator came from is still shown.
    expect(screen.getByText('[Kind][p_bank][Deposit][pop_b]')).toBeInTheDocument()
    expect(screen.queryByText(K_BANK_POP)).toBeNull()
    session.stop()
  })

  it('marks no row when two rows of the product have no holder and are not sinks', async () => {
    const rows = [...kindContainers(), kindRow('p_bank', 'reserve', '[Kind][p_bank][Reserve]', { agent_id: 'v_bank' })]
    const { session, user } = await mountApp(kindWorld(rows))
    await choose(productSelect(), 'p_bank', session)
    await user.click(backingCash(K_BANK_FEES))
    onBalances(session)
    expect(productSelect().value).toBe('p_bank')
    expect(markedPaths()).toEqual([])
    expect(session.getState().ui.scope.accountsRow).toBeUndefined()
    // Focus goes to the containers, as for any link that lands on Balances.
    expect(balancesRegion()).toHaveFocus()
    // The cash rows are the ones with no holder: both are shown.
    expect(statementOf(K_BANK_CASH)).toBe('Custodian cash of p_bank')
    expect(statementOf('[Kind][p_bank][Reserve]')).toBe('Custodian cash of p_bank')
    session.stop()
  })

  it('does not count a sink row as backing cash', async () => {
    const rows = [...kindContainers(), kindRow('p_bank', 'drain', '[Kind][p_bank][Drain]', { agent_id: 'v_bank', is_sink: true })]
    const { session, user } = await mountApp(kindWorld(rows))
    await choose(productSelect(), 'p_bank', session)
    await user.click(backingCash(K_BANK_FEES))
    expect(markedPaths()).toEqual([K_BANK_CASH])
    session.stop()
  })

  it('brings the row into view where the browser can, and takes the focus request once', async () => {
    const scrolled: Element[] = []
    const proto = Element.prototype as { scrollIntoView?: (arg?: unknown) => void }
    const before = proto.scrollIntoView
    proto.scrollIntoView = function (this: Element) {
      scrolled.push(this)
    }
    try {
      const { session, user } = await mountApp(kindWorld())
      await choose(productSelect(), 'p_bank', session)
      await user.click(backingCash(K_BANK_FEES))
      expect(scrolled).toEqual([rowOf(K_BANK_CASH)])
      expect(rowLink(K_BANK_CASH)).toHaveFocus()

      // Leaving and returning keeps the mark and does not take focus again.
      await user.click(screen.getByRole('tab', { name: 'Movements' }))
      await backToBalances(user)
      expect(markedPaths()).toEqual([K_BANK_CASH])
      expect(rowLink(K_BANK_CASH)).not.toHaveFocus()
      expect(scrolled).toHaveLength(1)
      session.stop()
    } finally {
      if (before) proto.scrollIntoView = before
      else delete proto.scrollIntoView
    }
  })

  it('still puts focus on the row where the browser has no scrollIntoView', async () => {
    const proto = Element.prototype as { scrollIntoView?: (arg?: unknown) => void }
    const before = proto.scrollIntoView
    delete proto.scrollIntoView
    try {
      const { session, user } = await mountApp(kindWorld())
      await choose(productSelect(), 'p_bank', session)
      await user.click(backingCash(K_BANK_FEES))
      expect(markedPaths()).toEqual([K_BANK_CASH])
      expect(rowLink(K_BANK_CASH)).toHaveFocus()
      session.stop()
    } finally {
      if (before) proto.scrollIntoView = before
    }
  })

  it('marks the row a link names with a Pop, and nothing when the scope hides it or the snapshot lost it', async () => {
    const { session, es, user } = await mountApp(kindWorld())
    const claim = kindContainers().find((row) => row.path === K_BANK_POP)!
    await user.click(screen.getByRole('tab', { name: /World$/ }))
    await act(async () => {
      session.openBalancesRow({ productId: 'p_bank', popId: 'pop_a', row: rowKey(claim) })
      await settle(1)
    })
    onBalances(session)
    expect(popSelect()!.value).toBe('pop_a')
    expect(markedPaths()).toEqual([K_BANK_POP])
    expect(rowLink(K_BANK_POP)).toHaveFocus()

    // The row leaves the snapshot: nothing is marked.
    const without = kindContainers().filter((row) => row.path !== K_BANK_POP)
    await emit(es, { event: 'state_snapshot', seq: 20, data: kindWorld(without) })
    expect(markedPaths()).toEqual([])
    expect(screen.queryByTestId('container-row-mark')).toBeNull()

    // A link whose row the Pop scope hides: the row is not shown, nothing is
    // marked, and focus goes to the containers.
    const both = [
      ...kindContainers(),
      kindRow('p_bank', 'deposit_container', '[Kind][p_bank][Deposit][pop_b]', { pop_id: 'pop_b', holder_id: 'pop_b', claim_ref: 'pop_b_deposit' }),
    ]
    await emit(es, { event: 'state_snapshot', seq: 21, data: kindWorld(both) })
    await user.click(screen.getByRole('tab', { name: /World$/ }))
    await act(async () => {
      session.openBalancesRow({ productId: 'p_bank', popId: 'pop_b', row: rowKey(claim) })
      await settle(1)
    })
    expect(popSelect()!.value).toBe('pop_b')
    expect(screen.queryByText(K_BANK_POP)).toBeNull()
    expect(markedPaths()).toEqual([])
    expect(balancesRegion()).toHaveFocus()

    // A link with no row: Balances on the product, nothing marked.
    await act(async () => {
      session.openBalancesRow({ productId: 'p_card' })
      await settle(1)
    })
    expect(productSelect().value).toBe('p_card')
    expect(markedPaths()).toEqual([])
    expect(balancesRegion()).toHaveFocus()
    session.stop()
  })

  it('clears the mark when the operator changes the Product or the Pop selector', async () => {
    const rows = [
      ...kindContainers(),
      kindRow('p_bank', 'deposit_container', '[Kind][p_bank][Deposit][pop_b]', { pop_id: 'pop_b', holder_id: 'pop_b', claim_ref: 'pop_b_deposit' }),
    ]
    const { session, user } = await mountApp(kindWorld(rows))
    await choose(productSelect(), 'p_bank', session)
    await user.click(backingCash(K_BANK_FEES))
    expect(markedPaths()).toEqual([K_BANK_CASH])
    expect(session.getState().ui.scope.accountsRow).toBeDefined()

    // The Pop selector: the cash row is still shown, and no longer marked.
    await choose(popSelect()!, 'pop_b', session)
    expect(screen.getByText(K_BANK_CASH)).toBeInTheDocument()
    expect(markedPaths()).toEqual([])
    expect(session.getState().ui.scope.accountsRow).toBeUndefined()

    await user.click(backingCash(K_BANK_FEES))
    expect(markedPaths()).toEqual([K_BANK_CASH])
    // The Product selector, away and back: the mark does not return.
    await choose(productSelect(), 'p_card', session)
    expect(session.getState().ui.scope.accountsRow).toBeUndefined()
    await choose(productSelect(), 'p_bank', session)
    expect(markedPaths()).toEqual([])

    // A link that names no row clears it too.
    await user.click(backingCash(K_BANK_FEES))
    expect(markedPaths()).toEqual([K_BANK_CASH])
    await act(async () => {
      session.openAccountsBalances('p_bank')
      await settle(1)
    })
    expect(markedPaths()).toEqual([])
    session.stop()
  })

  it('clears the mark on a world reset', async () => {
    const { session, es, user } = await mountApp(kindWorld())
    await choose(productSelect(), 'p_bank', session)
    await user.click(backingCash(K_BANK_FEES))
    expect(markedPaths()).toEqual([K_BANK_CASH])

    const fresh = kindWorld(kindContainers(), { world_generation: 1, tick_id: 0 })
    await emit(es, { event: 'world_restarted', seq: 30, data: { world_generation: 1, tick_id: 0, snapshot: fresh } })
    expect(session.getState().ui.scope).toEqual({})
    await user.click(screen.getByRole('tab', { name: /Accounts$/ }))
    await choose(productSelect(), 'p_bank', session)
    expect(screen.getByText(K_BANK_CASH)).toBeInTheDocument()
    expect(markedPaths()).toEqual([])
    session.stop()
  })

  it('keeps Backing cash and the kind links available while no stream is live', async () => {
    const { session, user } = await mountApp(kindWorld())
    await choose(productSelect(), 'p_bank', session)
    await user.click(screen.getByRole('button', { name: 'Exit' }))
    expect(session.getState().conn).toBe('exited')
    expect(backingCash(K_BANK_FEES)).toBeEnabled()
    await user.click(backingCash(K_BANK_FEES))
    expect(markedPaths()).toEqual([K_BANK_CASH])
    await user.click(kindLink(K_BANK_CASH, 'p_bank'))
    onWorld(session, 'agents')
    session.stop()
  })
})

// ---- Open in Flows (handoff 103 criterion 8; spec 60 §Open in Flows):
// Accounts / Balances offers the action for the product of a row and for the
// holder when that holder is a Pop; the Movements detail pane offers it
// beside each party, product and holder id.

describe('Accounts: Open in Flows (handoff 103 criterion 8)', () => {
  beforeEach(() => MockEventSource.reset())

  /**
   * What the session held each time it arrived on Flows. The canvas answers
   * a pending fit once it has measured itself, so `fitPending` is read when
   * the session announces the move, before the section renders.
   */
  function watchFlows(session: Session) {
    const arrivals: { focus: FlowNodeRef | null; fitPending: boolean }[] = []
    let was = session.getState().ui.section
    session.subscribe(() => {
      const state = session.getState()
      if (state.ui.section === 'flows' && was !== 'flows') arrivals.push({ focus: state.flows.focus, fitPending: state.flows.fitPending })
      was = state.ui.section
    })
    return arrivals
  }

  function expectOnFlows(session: Session, arrivals: ReturnType<typeof watchFlows>, node: FlowNodeRef) {
    expect(arrivals).toEqual([{ focus: node, fitPending: true }])
    expect(session.getState().ui.section).toBe('flows')
    expect(session.getState().flows.focus).toEqual(node)
    expect(screen.getByRole('tab', { name: /Flows$/ })).toHaveAttribute('aria-selected', 'true')
    expect(session.getState().linkNotice).toBeNull()
    expect(screen.queryByTestId('link-notice')).not.toBeInTheDocument()
  }

  const activate = async (user: User, action: HTMLElement, how: 'click' | 'keyboard') => {
    if (how === 'click') {
      await user.click(action)
      return
    }
    // Tab reaches the action from the control before it; Enter activates it.
    const stops = [...balancesRegion().querySelectorAll<HTMLElement>('button')]
    const at = stops.indexOf(action)
    expect(at).toBeGreaterThan(0)
    stops[at - 1].focus()
    await user.tab()
    expect(action).toHaveFocus()
    await user.keyboard('{Enter}')
  }

  async function onKinds(over: Partial<Snapshot> = {}) {
    const ctx = await mountApp(kindWorld(kindContainers(), over))
    await choose(productSelect(), 'All', ctx.session)
    return ctx
  }

  it('offers the product of every row, the Pop that holds it too, and one node for cash in hand and the MAL sink', async () => {
    const { session } = await onKinds()
    // Two actions on a row show the id each opens; one shows the label alone.
    expect(flowActions(K_BANK_POP)).toEqual(['Open in Flows: p_bank | Open in Flows: p_bank', 'Open in Flows: pop_a | Open in Flows: pop_a (Pop)'])
    expect(flowActions(K_CARD_BALANCE)).toEqual([
      'Open in Flows: p_card | Open in Flows: p_card',
      'Open in Flows: pop_a | Open in Flows: pop_a (Pop)',
    ])
    // A holder that is a product, an issuer's claim at its custodian, has no
    // holder action: the row offers its product alone.
    expect(flowActions(K_BANK_FEES)).toEqual(['Open in Flows | Open in Flows: p_bank'])
    expect(flowActions(K_BANK_SETTLEMENT)).toEqual(['Open in Flows | Open in Flows: p_bank'])
    // A row with no holder: the product.
    expect(flowActions(K_BANK_CASH)).toEqual(['Open in Flows | Open in Flows: p_bank'])
    expect(flowActions(K_CARD_CASH)).toEqual(['Open in Flows | Open in Flows: p_card'])
    expect(flowActions(K_SINK)).toEqual(['Open in Flows | Open in Flows: p_sink'])
    expect(flowActions(K_RAIL)).toEqual(['Open in Flows | Open in Flows: p_rail'])
    // The product of a cash-in-hand row is the Pop itself; the MAL sink is MAL.
    expect(flowActions(K_POP_CASH)).toEqual(['Open in Flows | Open in Flows: pop_a (Pop)'])
    expect(flowActions(K_MAL)).toEqual(['Open in Flows | Open in Flows: MAL_X (MAL)'])
    // Every row offers at least one, on its kind line, after the other links.
    for (const row of screen.getAllByTestId('container-row')) {
      const line = within(row).getByTestId('container-kind')
      const buttons = [...line.querySelectorAll('button')]
      const flows = buttons.filter((b) => b.hasAttribute('data-flow-link'))
      expect(flows.length).toBeGreaterThan(0)
      expect(buttons.slice(-flows.length)).toEqual(flows)
      expect(row.querySelectorAll('button[data-flow-link]')).toHaveLength(flows.length)
      for (const b of flows) {
        expect(b).toHaveAttribute('type', 'button')
        expect(b).toHaveClass('link')
        expect(b.closest('button:not([data-flow-link])')).toBeNull()
      }
    }
    session.stop()
  })

  const opens: [what: string, path: string, name: string, node: FlowNodeRef][] = [
    ['the product of a row with no holder', K_CARD_CASH, 'p_card', { kind: 'product', id: 'p_card' }],
    ['the product of a Pop-held claim', K_BANK_POP, 'p_bank', { kind: 'product', id: 'p_bank' }],
    ['the Pop that holds a claim', K_BANK_POP, 'pop_a (Pop)', { kind: 'pop', id: 'pop_a' }],
    ['the product of an instrument balance', K_CARD_BALANCE, 'p_card', { kind: 'product', id: 'p_card' }],
    ['the Pop that holds an instrument balance', K_CARD_BALANCE, 'pop_a (Pop)', { kind: 'pop', id: 'pop_a' }],
    ['the custodian of an issuer claim', K_BANK_FEES, 'p_bank', { kind: 'product', id: 'p_bank' }],
    ['the Pop of a cash-in-hand row', K_POP_CASH, 'pop_a (Pop)', { kind: 'pop', id: 'pop_a' }],
    ['MAL from the MAL sink', K_MAL, 'MAL_X (MAL)', { kind: 'mal', id: 'MAL_X' }],
  ]
  const cases = opens.flatMap((open) => (['click', 'keyboard'] as const).map((how) => [...open, how] as const))

  it.each(cases)('opens Flows on %s (%s %s, %s)', async (_what, path, name, node, how) => {
    const { server, session, user } = await onKinds()
    const opened = vi.spyOn(session, 'openAccountsMovements')
    const scope = session.getState().ui.scope
    const arrivals = watchFlows(session)
    await activate(user, flowAction(path, name), how)
    expectOnFlows(session, arrivals, node)
    // The row did not also fire: Movements was not opened and no filter moved.
    expect(opened).not.toHaveBeenCalled()
    expect(session.getState().ui.subtab.accounts).toBe('balances')
    expect(session.getState().ui.scope).toEqual(scope)
    expect(accountsFilterKeys(session)).toEqual([])
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    session.stop()
  })

  it('leaves the rest of the row as it was: the Movements button, a click on the row, and the links beside the action', async () => {
    const { session, user } = await onKinds()
    const arrivals = watchFlows(session)

    // The Movements button of the row.
    await user.click(rowLink(K_BANK_POP))
    onMovements()
    expect(filterValues()).toEqual(['p_bank', 'deposit_container', ALL, 'pop_a', 'pop_a_deposit', ALL])
    await backToBalances(user)

    // A click on the row outside any control.
    await user.click(within(rowOf(K_BANK_POP)).getByTestId('container-kind-word'))
    onMovements()
    await backToBalances(user)

    // The holder link beside the action opens the Pop's World view.
    await user.click(kindLink(K_BANK_POP, 'pop_a'))
    expect(session.getState().ui).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })
    await backToAccounts(user)

    // Backing cash stays on Balances and marks the cash row.
    await user.click(backingCash(K_BANK_POP))
    onBalances(session)
    expect(markedPaths()).toEqual([K_BANK_CASH])

    expect(arrivals).toEqual([])
    expect(session.getState().flows.focus).toBeNull()
    session.stop()
  })

  it('stops at the action: a click on it does not reach the row', async () => {
    const { session, user } = await onKinds()
    const opened = vi.spyOn(session, 'openAccountsMovements')
    // A product the snapshot does not carry, so the operator stays on the
    // row and anything the row did would show.
    await act(async () => {
      MockEventSource.last.emit({
        event: 'state_snapshot',
        seq: 50,
        data: kindWorld([...kindContainers(), kindRow('p_gone', 'vault', '[Kind][p_gone][Vault]')]),
      })
      await settle()
    })
    const before = session.getState().ui
    await user.click(flowAction('[Kind][p_gone][Vault]', 'p_gone'))
    expect(opened).not.toHaveBeenCalled()
    expect(session.getState().ui).toEqual(before)
    onBalances(session)
    session.stop()
  })

  it('an id the snapshot does not carry leaves the operator on Balances and says so', async () => {
    // The invented world keeps containers of products no vendor lists.
    const { session, user } = await mountApp()
    await choose(productSelect(), 'All', session)
    const before = session.getState().ui
    const arrivals = watchFlows(session)
    const action = within(rowOf(PATH_BANK_ISSUER)).getByRole('button', { name: 'Open in Flows: p_bank' })

    await user.click(action)
    expect(arrivals).toEqual([])
    expect(session.getState().ui).toEqual(before)
    expect(session.getState().flows.focus).toBeNull()
    onBalances(session)
    // The notice is the session's own text, between the section tabs and the section.
    const notice = screen.getByRole('status', { name: 'Link notice' })
    expect(within(notice).getByTestId('link-notice')).toHaveTextContent(/^p_bank is not in the snapshot: no product has that id\.$/)
    expect(session.getState().linkNotice).toBe('p_bank is not in the snapshot: no product has that id.')
    // The row is still there, with its action, and the action keeps focus.
    expect(action).toBeInTheDocument()
    expect(action).toHaveFocus()

    // By keyboard the same, and a later action that resolves clears the notice.
    await user.keyboard('{Enter}')
    expect(session.getState().ui).toEqual(before)
    expect(screen.getByTestId('link-notice')).toHaveTextContent('p_bank is not in the snapshot')
    await user.click(within(rowOf(PATH_CARD_OWN)).getByRole('button', { name: 'Open in Flows: p_card' }))
    expectOnFlows(session, arrivals, { kind: 'product', id: 'p_card' })
    session.stop()
  })

  it('a holder named only by pop_id, or by a holder_id that is a Pop, is offered; one that is no Pop of the snapshot is not', async () => {
    const { session } = await mountApp()
    await choose(productSelect(), 'All', session)
    // `pop_id` names the holder of an instrument balance row.
    expect(flowActions(PATH_CARD_A)).toEqual(['Open in Flows: p_card | Open in Flows: p_card', 'Open in Flows: pop_a | Open in Flows: pop_a (Pop)'])
    // `pop_b` is no Pop of this snapshot: the row offers its product alone.
    expect(flowActions(PATH_CARD_B)).toEqual(['Open in Flows | Open in Flows: p_card'])
    // A custodian claim held by an instrument: the custodian alone.
    expect(flowActions(PATH_BANK_ISSUER)).toEqual(['Open in Flows | Open in Flows: p_bank'])
    // A row with almost no fields still names its product.
    expect(flowActions(PATH_BARE)).toEqual(['Open in Flows | Open in Flows: p_bare'])
    session.stop()
  })

  it('a row that names no product offers its Pop holder alone, and a row that names neither offers nothing', async () => {
    const rows = [
      { path: '[O][nothing]', currency: 'USD', current_balance: 1 },
      { path: '[O][holder only]', holder_id: 'pop_a', claim_ref: 'c', currency: 'USD' },
      { path: '[O][product holder only]', holder_id: 'p_card', claim_ref: 'c', currency: 'USD' },
    ]
    const { session, user } = await mountApp(kindWorld(rows))
    await choose(productSelect(), 'All', session)
    expect(flowActions('[O][nothing]')).toEqual([])
    expect(flowActions('[O][product holder only]')).toEqual([])
    expect(flowActions('[O][holder only]')).toEqual(['Open in Flows | Open in Flows: pop_a (Pop)'])
    const arrivals = watchFlows(session)
    await user.click(flowAction('[O][holder only]', 'pop_a (Pop)'))
    expectOnFlows(session, arrivals, { kind: 'pop', id: 'pop_a' })
    session.stop()
  })

  it('opens the Pop, not the vendor, when a vendor carries the id of the Pop', async () => {
    const vendors = kindVendors()
    vendors.pop_a = { ...kindVendor('pop_a', 'p_twin', 'GenericProduct'), vendor_label: 'Twin Vendor' }
    for (const path of [K_POP_CASH, K_BANK_POP, K_CARD_BALANCE]) {
      const { session, user } = await onKinds({ vendors })
      const arrivals = watchFlows(session)
      await user.click(flowAction(path, 'pop_a (Pop)'))
      expectOnFlows(session, arrivals, { kind: 'pop', id: 'pop_a' })
      session.stop()
      cleanup()
      MockEventSource.reset()
    }
  })

  it('a product id that is the MAL id opens MAL, and one that is a Pop id opens the Pop', async () => {
    // A claim row kept on the MAL id: not the MAL sink kind, and still MAL.
    const rows = [
      kindRow('MAL_X', 'deposit_container', '[P][mal claim]', { holder_id: 'pop_b', claim_ref: 'c2' }),
      kindRow('pop_b', 'pop_cash', '[P][pop_b cash]'),
    ]
    const { session, user } = await mountApp(kindWorld(rows))
    await choose(productSelect(), 'All', session)
    expect(flowActions('[P][mal claim]')).toEqual(['Open in Flows: MAL_X | Open in Flows: MAL_X', 'Open in Flows: pop_b | Open in Flows: pop_b (Pop)'])
    const arrivals = watchFlows(session)
    await user.click(flowAction('[P][mal claim]', 'MAL_X'))
    expectOnFlows(session, arrivals, { kind: 'mal', id: 'MAL_X' })
    await backToAccounts(user)
    arrivals.length = 0
    await user.click(flowAction('[P][pop_b cash]', 'pop_b (Pop)'))
    expectOnFlows(session, arrivals, { kind: 'pop', id: 'pop_b' })
    session.stop()
  })

  it('on the default world every Balances row opens a node of the snapshot', async () => {
    const world = defaultWorld()
    const { session, user } = await mountApp(world.snapshot)
    await choose(productSelect(), 'All', session)
    const rows = world.snapshot.containers ?? []
    expect(rows.length).toBeGreaterThan(10)
    const pops = Object.keys(world.snapshot.pops ?? {})
    const mal = world.snapshot.mal?.mal_id
    const products = Object.values(world.snapshot.vendors ?? {}).flatMap((vendor) => Object.keys(vendor.products ?? {}))
    let twoActionRows = 0
    for (const row of rows) {
      const path = String(row.path)
      const product = String(row.product_id)
      const holder = typeof row.holder_id === 'string' ? row.holder_id : null
      // What the row is expected to offer, from the snapshot alone.
      const expected: FlowNodeRef[] = []
      if (pops.includes(product)) expected.push({ kind: 'pop', id: product })
      else {
        expected.push(product === mal ? { kind: 'mal', id: product } : { kind: 'product', id: product })
        if (holder !== null && pops.includes(holder)) expected.push({ kind: 'pop', id: holder })
      }
      if (expected.length === 2) twoActionRows += 1
      if (expected[0].kind === 'product') expect(products).toContain(product)

      const actions = () => [...rowOf(path).querySelectorAll<HTMLElement>('button[data-flow-link]')]
      expect(actions(), path).toHaveLength(expected.length)
      for (let i = 0; i < expected.length; i++) {
        const arrivals = watchFlows(session)
        await user.click(actions()[i])
        expectOnFlows(session, arrivals, expected[i])
        await backToAccounts(user)
        onBalances(session)
      }
    }
    // The world has rows a Pop holds at an instrument and at its custodian.
    expect(twoActionRows).toBeGreaterThanOrEqual(3)
    session.stop()
  })

  // ---- the Movements detail pane

  const lineOf = (id: string) => {
    const line = within(movementList())
      .getAllByRole('option')
      .find((el) => el.textContent?.includes(`id=${id} `))
    if (!line) throw new Error(`no movement line for ${id}`)
    return line
  }
  /** `field | id link | accessible name of the action` of every pane line that carries the action. */
  const paneFlows = () =>
    [...detailPane().querySelectorAll<HTMLElement>('button[data-flow-link]')].map((el) => {
      const line = el.closest('[data-flow-action]')!.parentElement!
      const field = /^\n {2}([a-z_]+): /.exec(line.textContent ?? '')?.[1]
      return `${field} | ${line.querySelector('button[data-link-kind]')?.textContent} | ${el.getAttribute('aria-label')}`
    })
  const paneAction = (field: string) => {
    const action = [...detailPane().querySelectorAll<HTMLElement>('button[data-flow-link]')].find((el) =>
      (el.closest('[data-flow-action]')!.parentElement!.textContent ?? '').startsWith(`\n  ${field}: `),
    )
    if (!action) throw new Error(`no Open in Flows beside ${field}`)
    return action
  }

  it('offers the action beside each party, product and holder id of the selected transfer, after the World link', async () => {
    const { session, user } = await mountApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(paneFlows()).toEqual([])
    await user.click(lineOf('xfer_1'))
    expect(paneFlows()).toEqual([
      'destination_agent_id | v_scheme | Open in Flows: v_scheme',
      'destination_product_id | p_scheme | Open in Flows: p_scheme',
      'pop_id | pop_a | Open in Flows: pop_a',
      'product_id | p_card | Open in Flows: p_card',
      'source_agent_id | v_issuer | Open in Flows: v_issuer',
      'source_product_id | p_card | Open in Flows: p_card',
    ])
    // One line per field still: the id, then the action.
    const lines = (detailPane().textContent ?? '').split('\n')
    expect(lines).toContain('  source_agent_id: v_issuer · Open in Flows')
    expect(lines).toContain('  source_container_ref: customer_funds')
    expect(lines).toContain('  reason_code: null')
    // A holder id and a null: the holder has the action, the null has none.
    await user.click(lineOf('xfer_4'))
    expect(paneFlows()).toContain('destination_holder_id | p_card | Open in Flows: p_card')
    await user.click(lineOf('cash_leg_9'))
    expect(paneFlows().map((line) => line.split(' | ')[0])).toEqual(['product_id', 'source_agent_id', 'source_product_id'])
    session.stop()
  })

  const paneOpens: [field: string, line: string, node: FlowNodeRef][] = [
    ['source_agent_id', 'xfer_1', { kind: 'vendor', id: 'v_issuer' }],
    ['destination_product_id', 'xfer_1', { kind: 'product', id: 'p_scheme' }],
    ['pop_id', 'xfer_1', { kind: 'pop', id: 'pop_a' }],
    // A holder id resolves either way: a Pop, or an instrument.
    ['source_holder_id', 'xfer_2', { kind: 'pop', id: 'pop_a' }],
    ['destination_holder_id', 'xfer_4', { kind: 'product', id: 'p_card' }],
  ]
  const paneCases = paneOpens.flatMap((open) => (['click', 'keyboard'] as const).map((how) => [...open, how] as const))

  it.each(paneCases)('the action beside %s of %s opens Flows on that node (%s)', async (field, line, node, how) => {
    const { session, user } = await mountApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await user.click(lineOf(line))
    const scope = session.getState().ui.scope
    const arrivals = watchFlows(session)
    const action = paneAction(field)
    if (how === 'click') await user.click(action)
    else {
      // The action is the tab stop after its id link.
      const idLink = action.closest('[data-flow-action]')!.parentElement!.querySelector<HTMLElement>('button[data-link-kind]')!
      idLink.focus()
      await user.tab()
      expect(action).toHaveFocus()
      await user.keyboard('{Enter}')
    }
    expectOnFlows(session, arrivals, node)
    // The Movements filters and the selected line stay for the way back.
    expect(session.getState().ui.scope).toEqual(scope)
    expect(session.getState().ui.subtab.accounts).toBe('movements')
    await backToAccounts(user)
    onMovements()
    expect(detailPane().textContent).toContain(`transfer_id: ${line}`)
    session.stop()
  })

  it('an id of the pane the snapshot does not carry stays on Movements and says so; the World link beside it is as before', async () => {
    const { session, user } = await mountApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await user.click(lineOf('xfer_2'))
    const before = session.getState().ui
    const arrivals = watchFlows(session)

    // No vendor of the snapshot has this id, and no product this one.
    await user.click(paneAction('source_agent_id'))
    expect(screen.getByTestId('link-notice')).toHaveTextContent(/^v_bank is not in the snapshot: no party has that id\.$/)
    await user.click(paneAction('source_product_id'))
    expect(screen.getByTestId('link-notice')).toHaveTextContent(/^p_bank is not in the snapshot: no product has that id\.$/)
    expect(arrivals).toEqual([])
    expect(session.getState().ui).toEqual(before)
    onMovements()
    expect(detailPane().textContent).toContain('transfer_id: xfer_2')

    // The World link beside the action still opens the Pop's World view.
    await user.click(within(detailPane()).getByRole('button', { name: 'pop_a' }))
    expect(session.getState().ui).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })
    expect(arrivals).toEqual([])
    session.stop()
  })
})
