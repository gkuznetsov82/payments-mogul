// Books section (handoff 93 criterion 9; spec 60 View C, §Section layout).
// Ids below are fixture data of the harness world.

import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it } from 'vitest'
import { SCOPE_ALL } from '../scope'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, rec, settle } from '../test/harness'
import type { Envelope, Snapshot } from '../types'
import { Books } from './Books'

const CARD_PATH = '[Payables][p_card][To-p_scheme]'
const SCHEME_PATH = '[Receivables][p_scheme][From-p_card]'

function renderBooks(session: Session) {
  return render(
    <SessionContext.Provider value={session}>
      <Books />
    </SessionContext.Provider>,
  )
}

async function emit(es: MockEventSource, ...envelopes: Envelope[]): Promise<void> {
  await act(async () => {
    for (const envelope of envelopes) es.emit(envelope)
    await settle()
  })
}

async function start(snapshot: Snapshot = makeSnapshot(), records = [] as ReturnType<typeof rec>[]) {
  const server = createServer({ snapshot, records })
  const { session, es } = await connect(server)
  const view = renderBooks(session)
  return { server, session, es, view, user: userEvent.setup() }
}

const ledgerRegion = () => screen.getByRole('region', { name: 'Ledger totals' })
const productSelect = () => screen.getByRole<HTMLSelectElement>('combobox', { name: 'Product' })
const groupHeadings = () => within(ledgerRegion()).queryAllByTestId('ledger-group-heading').map((el) => el.textContent)
const rowCells = () =>
  within(ledgerRegion())
    .queryAllByTestId('ledger-row')
    .map((row) => within(row).getAllByRole('cell').map((cell) => cell.textContent))
const movementLines = () =>
  within(screen.getByRole('listbox', { name: 'Books movements' }))
    .queryAllByRole('option')
    .map((el) => el.textContent ?? '')

describe('Books', () => {
  beforeEach(() => MockEventSource.reset())

  it('opens on Ledgers, scoped to the first product id, with the path shown literally', async () => {
    const { session } = await start()

    const tabs = within(screen.getByRole('tablist', { name: 'Books sub-tabs' })).getAllByRole('tab')
    expect(tabs.map((tab) => tab.textContent)).toEqual(['Ledgers', 'Movements'])
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true')
    expect(tabs[1]).toHaveAttribute('aria-selected', 'false')

    // Options come from the snapshot: All, then the product ids in sort order.
    expect([...productSelect().options].map((o) => o.textContent)).toEqual(['All', 'p_card', 'p_scheme'])
    expect(productSelect().value).toBe('p_card')
    // The default is derived, not stored: nothing was chosen yet.
    expect(session.getState().ui.scope.booksProduct).toBeUndefined()

    expect(groupHeadings()).toEqual(['p_card'])
    expect(rowCells()).toEqual([[CARD_PATH, 'fee_payable', '6', '42.10 USD']])
    expect(screen.getByText(CARD_PATH)).toBeInTheDocument()
    expect(screen.queryByText(SCHEME_PATH)).not.toBeInTheDocument()

    expect(screen.getByTestId('ledgers-note')).toHaveTextContent(/running totals since tick 0/i)
    expect(screen.getByTestId('ledgers-note')).toHaveTextContent(/not limited by the history window/i)
    // Ledgers is not a selectable list: no movement list is shown here.
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
    session.stop()
  })

  it('shows every product for All and one product for a product scope', async () => {
    const { session, user } = await start()

    await user.selectOptions(productSelect(), SCOPE_ALL)
    expect(productSelect().value).toBe(SCOPE_ALL)
    expect(session.getState().ui.scope.booksProduct).toBe(SCOPE_ALL)
    expect(groupHeadings()).toEqual(['p_card', 'p_scheme'])
    expect(rowCells()).toEqual([
      [CARD_PATH, 'fee_payable', '6', '42.10 USD'],
      [SCHEME_PATH, 'fee_receivable', '6', '42.10 USD'],
    ])

    await user.selectOptions(productSelect(), 'p_scheme')
    expect(groupHeadings()).toEqual(['p_scheme'])
    expect(rowCells()).toEqual([[SCHEME_PATH, 'fee_receivable', '6', '42.10 USD']])
    expect(screen.queryByText(CARD_PATH)).not.toBeInTheDocument()
    session.stop()
  })

  it('sorts rows by path inside a product group', async () => {
    const snapshot = makeSnapshot({
      ledgers: [
        { product_id: 'p_card', ledger_ref: 'z_ref', path: '[B][p_card]', currency: 'USD', net_amount: { amount: '2.00', currency: 'USD' }, posting_count: 2 },
        { product_id: 'p_card', ledger_ref: 'a_ref', path: '[A][p_card]', currency: 'USD', net_amount: { amount: '-1.00', currency: 'USD' }, posting_count: 1 },
      ],
    })
    const { session } = await start(snapshot)
    expect(rowCells()).toEqual([
      ['[A][p_card]', 'a_ref', '1', '-1.00 USD'],
      ['[B][p_card]', 'z_ref', '2', '2.00 USD'],
    ])
    session.stop()
  })

  it('sorts the product groups under All, whatever order ledgers[] has', async () => {
    const snapshot = makeSnapshot()
    snapshot.ledgers = (snapshot.ledgers ?? []).slice().reverse()
    const { session, user } = await start(snapshot)
    await user.selectOptions(productSelect(), SCOPE_ALL)
    expect(groupHeadings()).toEqual(['p_card', 'p_scheme'])
    expect(rowCells().map((cells) => cells[0])).toEqual([CARD_PATH, SCHEME_PATH])
    session.stop()
  })

  it('shows a row without a product id under All only, and offers no option for it', async () => {
    const snapshot = makeSnapshot()
    snapshot.ledgers = [
      ...(snapshot.ledgers ?? []),
      { ledger_ref: 'orphan_ref', path: '[Orphan]', currency: 'USD', net_amount: { amount: '5.00', currency: 'USD' }, posting_count: 2 },
    ]
    const { session, user } = await start(snapshot)
    expect([...productSelect().options].map((o) => o.value)).toEqual([SCOPE_ALL, 'p_card', 'p_scheme'])
    expect(screen.queryByText('[Orphan]')).not.toBeInTheDocument()

    await user.selectOptions(productSelect(), SCOPE_ALL)
    expect(groupHeadings()).toEqual(['(no product id)', 'p_card', 'p_scheme'])
    expect(rowCells()[0]).toEqual(['[Orphan]', 'orphan_ref', '2', '5.00 USD'])
    session.stop()
  })

  it('changes the totals only when a new snapshot arrives', async () => {
    const { session, es } = await start()
    expect(rowCells()).toEqual([[CARD_PATH, 'fee_payable', '6', '42.10 USD']])

    // A posting on the stream writes a Movements line. It does not touch Ledgers.
    await emit(es, {
      event: 'posting_entry_event',
      seq: 1,
      data: {
        tick_id: 5,
        product_id: 'p_card',
        posting_id: 'post_1',
        source_ledger_ref: 'fee_receivable',
        source_ledger_path: SCHEME_PATH,
        destination_ledger_ref: 'fee_payable',
        destination_ledger_path: CARD_PATH,
        amount: { amount: '10.00', currency: 'USD' },
      },
    })
    expect(session.getState().logs.books).toHaveLength(1)
    expect(rowCells()).toEqual([[CARD_PATH, 'fee_payable', '6', '42.10 USD']])

    await emit(es, {
      event: 'state_snapshot',
      seq: 2,
      data: makeSnapshot({
        tick_id: 6,
        last_event_seq: 1,
        ledgers: [
          { product_id: 'p_card', ledger_ref: 'fee_payable', path: CARD_PATH, currency: 'USD', net_amount: { amount: '52.10', currency: 'USD' }, posting_count: 7 },
        ],
      }),
    })
    expect(rowCells()).toEqual([[CARD_PATH, 'fee_payable', '7', '52.10 USD']])
    session.stop()
  })

  it('renders counts as integers and amounts at amount_scale_dp with currency', async () => {
    const base = makeSnapshot()
    const snapshot = makeSnapshot({
      config: { ...base.config, amount_scale_dp: 3 },
      ledgers: [
        // A money object carries its currency; a bare number takes the row's.
        { product_id: 'p_card', ledger_ref: 'r1', path: '[A]', currency: 'USD', net_amount: { amount: '1234.5', currency: 'EUR' }, posting_count: 1234 },
        { product_id: 'p_card', ledger_ref: 'r2', path: '[B]', currency: 'USD', net_amount: 7, posting_count: 3 },
      ],
    })
    const { session } = await start(snapshot)
    expect(rowCells()).toEqual([
      ['[A]', 'r1', '1,234', '1,234.500 EUR'],
      ['[B]', 'r2', '3', '7.000 USD'],
    ])
    session.stop()
  })

  it('omits a field the snapshot row does not carry', async () => {
    const snapshot = makeSnapshot({
      ledgers: [{ product_id: 'p_card', ledger_ref: 'bare_ref', path: '[Bare][p_card]' }],
    })
    const { session } = await start(snapshot)
    expect(rowCells()).toEqual([['[Bare][p_card]', 'bare_ref', '', '']])
    session.stop()
  })

  it('never treats ledger text as markup', async () => {
    const hostile = '[bold]<b data-x="1">Fees</b>[/] & <img src=x>'
    const snapshot = makeSnapshot({
      ledgers: [{ product_id: 'p_card', ledger_ref: '<i>ref</i>', path: hostile, currency: 'USD', net_amount: { amount: '1.00', currency: 'USD' }, posting_count: 1 }],
    })
    const { session } = await start(snapshot)
    expect(screen.getByText(hostile)).toBeInTheDocument()
    expect(screen.getByText('<i>ref</i>')).toBeInTheDocument()
    expect(ledgerRegion().querySelector('b, i, img')).toBeNull()
    session.stop()
  })

  it('says so when there are no postings, or none for the scope', async () => {
    const { session, es, user } = await start(makeSnapshot({ ledgers: [] }))
    expect(within(ledgerRegion()).getByText('(no postings yet)')).toBeInTheDocument()

    // Absent, not merely empty.
    const absent = makeSnapshot({ tick_id: 6 })
    delete absent.ledgers
    await emit(es, { event: 'state_snapshot', seq: 1, data: absent })
    expect(within(ledgerRegion()).getByText('(no postings yet)')).toBeInTheDocument()

    // The default world posts to both products; drop one and scope to it.
    const onlyCard = makeSnapshot({ tick_id: 7 })
    onlyCard.ledgers = (onlyCard.ledgers ?? []).filter((row) => row.product_id === 'p_card')
    await emit(es, { event: 'state_snapshot', seq: 2, data: onlyCard })
    await user.selectOptions(productSelect(), 'p_scheme')
    expect(within(ledgerRegion()).getByText('(no postings for p_scheme)')).toBeInTheDocument()
    expect(rowCells()).toEqual([])
    session.stop()
  })

  it('offers a product that only ledgers[] names, in sort order', async () => {
    const snapshot = makeSnapshot()
    snapshot.ledgers = [
      ...(snapshot.ledgers ?? []),
      { product_id: 'a_ledger_only', ledger_ref: 'r', path: '[Only]', currency: 'USD', net_amount: { amount: '3.00', currency: 'USD' }, posting_count: 1 },
    ]
    const { session } = await start(snapshot)
    expect([...productSelect().options].map((o) => o.value)).toEqual([SCOPE_ALL, 'a_ledger_only', 'p_card', 'p_scheme'])
    expect(productSelect().value).toBe('a_ledger_only')
    expect(groupHeadings()).toEqual(['a_ledger_only'])
    session.stop()
  })

  it('moves the selector to its default when the chosen product leaves the snapshot', async () => {
    const { session, es, user } = await start()
    await user.selectOptions(productSelect(), 'p_scheme')
    expect(groupHeadings()).toEqual(['p_scheme'])

    const next = makeSnapshot({ tick_id: 6 })
    delete next.vendors?.v_scheme
    next.ledgers = (next.ledgers ?? []).filter((row) => row.product_id !== 'p_scheme')
    await emit(es, { event: 'state_snapshot', seq: 1, data: next })
    expect([...productSelect().options].map((o) => o.value)).toEqual([SCOPE_ALL, 'p_card'])
    expect(productSelect().value).toBe('p_card')
    expect(groupHeadings()).toEqual(['p_card'])
    session.stop()
  })

  it('lists postings and settlements on Movements, and no other event', async () => {
    const { session, es, user } = await start()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(screen.getByRole('tab', { name: 'Movements' })).toHaveAttribute('aria-selected', 'true')
    expect(session.getState().ui.subtab.books).toBe('movements')
    // Movements has no scope selector and does not show the ledger totals.
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Ledger totals' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Older' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Live' })).toBeInTheDocument()

    const detail = () => screen.getByRole('region', { name: 'Books detail' })
    expect(detail()).toHaveTextContent('(no row selected)')

    await emit(
      es,
      {
        event: 'posting_entry_event',
        seq: 1,
        data: {
          tick_id: 5,
          product_id: 'p_card',
          posting_id: 'post_9',
          source_ledger_path: SCHEME_PATH,
          destination_ledger_path: CARD_PATH,
          amount: { amount: '10.00', currency: 'USD' },
        },
      },
      {
        event: 'settlement_resolution_event',
        seq: 2,
        data: {
          tick_id: 5,
          invoice_id: 'inv_fee_1',
          mode: 'autopay',
          settled_amount: { amount: '42.10', currency: 'USD' },
          residual_amount: { amount: '0.00', currency: 'USD' },
          final_status: 'paid',
        },
      },
      { event: 'value_transfer_event', seq: 3, data: { tick_id: 5, transfer_id: 'xfer_1', status: 'executed' } },
      { event: 'transaction_intent_event', seq: 4, data: { tick_id: 5, intent_id: 'Spend' } },
      { event: 'action_outcome', seq: 5, data: { tick_id: 5, pop_id: 'pop_a', action_type: 'Transact' } },
    )

    const lines = movementLines()
    expect(lines).toHaveLength(2)
    expect(lines[0]).toContain('post T5')
    expect(lines[0]).toContain('id=post_9')
    // The ledger path is literal text in the line as well.
    expect(lines[0]).toContain(`${SCHEME_PATH} -> ${CARD_PATH}`)
    expect(lines[1]).toContain('settle T5 inv=inv_fee_1')
    expect(lines.join('\n')).not.toContain('xfer')
    expect(lines.join('\n')).not.toContain('intent')

    // Selecting a line shows its payload as key: value text.
    const options = within(screen.getByRole('listbox', { name: 'Books movements' })).getAllByRole('option')
    await user.click(options[0])
    expect(options[0]).toHaveAttribute('aria-selected', 'true')
    expect(detail()).not.toHaveTextContent('(no row selected)')
    expect(detail()).toHaveTextContent('posting_entry_event')
    expect(detail().textContent).toContain('posting_id: post_9')
    expect(detail().textContent).toContain(`destination_ledger_path: ${CARD_PATH}`)
    expect(detail().textContent).toContain('amount: {"amount": "10.00", "currency": "USD"}')

    await user.click(options[1])
    expect(detail()).toHaveTextContent('settlement_resolution_event')
    expect(detail().textContent).toContain('final_status: paid')
    expect(detail().textContent).not.toContain('posting_id')
    session.stop()
  })

  it('fetches Older with the Books event names only, and Live drops the block', async () => {
    // Depth is 3 at tick 5: the window starts at tick 3 and tick 1 is older.
    const { server, session, user } = await start(makeSnapshot({ last_event_seq: 3 }), [
      rec(1, 1, 'posting_entry_event', { posting_id: 'old_post' }),
      rec(2, 1, 'value_transfer_event', { transfer_id: 'old_xfer', status: 'executed' }),
      rec(3, 1, 'tick_committed', {}),
    ])
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(movementLines()).toEqual([])
    // The list states its depth and cap (spec 60 §Depth).
    expect(screen.getByTestId('window-note-books')).toHaveTextContent('Books holds the last 3 ticks, at most 2000 lines')
    expect(screen.getByRole('button', { name: 'Older' })).toBeEnabled()
    expect(screen.getByTestId('older-note-books')).toHaveTextContent('Older fetches ticks 0–2')

    const before = server.callsTo('GET', '/history/events').length
    await user.click(screen.getByRole('button', { name: 'Older' }))
    await waitFor(() => expect(movementLines()).toHaveLength(1))
    const call = server.callsTo('GET', '/history/events')[before]
    expect(call.query.getAll('event')).toEqual(['posting_entry_event', 'settlement_resolution_event'])
    expect(call.query.get('from_tick')).toBe('0')
    expect(call.query.get('to_tick')).toBe('2')
    expect(movementLines()[0]).toContain('id=old_post')

    // The block reached tick 0: Older is disabled and says why.
    expect(screen.getByRole('button', { name: 'Older' })).toBeDisabled()
    expect(screen.getByTestId('older-note-books')).toHaveTextContent(/Older disabled: .*nothing older/)

    // A fetched line is selectable and shows its payload like a live line.
    const detail = () => screen.getByRole('region', { name: 'Books detail' })
    await user.click(within(screen.getByRole('listbox', { name: 'Books movements' })).getByRole('option'))
    expect(detail().textContent).toContain('posting_id: old_post')

    // Live drops the block; the selected line left, so the pane is empty again.
    await user.click(screen.getByRole('button', { name: 'Live' }))
    expect(movementLines()).toEqual([])
    expect(detail()).toHaveTextContent('(no row selected)')
    expect(session.getState().ui.selected.books).toBeNull()
    expect(screen.getByRole('button', { name: 'Older' })).toBeEnabled()
    session.stop()
  })

  it('disables Older, with the reason, when the server retains nothing older', async () => {
    // The only retained tick is inside the window, and the fill already holds it.
    const { session, user } = await start(makeSnapshot({ last_event_seq: 1 }), [
      rec(1, 4, 'posting_entry_event', { posting_id: 'in_window' }),
    ])
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(movementLines()).toHaveLength(1)
    expect(movementLines()[0]).toContain('id=in_window')
    expect(screen.getByRole('button', { name: 'Older' })).toBeDisabled()
    expect(screen.getByTestId('older-note-books')).toHaveTextContent('Older disabled: the server retains nothing before tick 4')
    session.stop()
  })

  it('drops Movements lines that leave the window, and clears a selection on them', async () => {
    const { session, es, user } = await start()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await emit(
      es,
      { event: 'posting_entry_event', seq: 1, data: { tick_id: 5, posting_id: 'post_old' } },
      { event: 'posting_entry_event', seq: 2, data: { tick_id: 8, posting_id: 'post_new' } },
    )
    const detail = () => screen.getByRole('region', { name: 'Books detail' })
    await user.click(within(screen.getByRole('listbox', { name: 'Books movements' })).getAllByRole('option')[0])
    expect(detail().textContent).toContain('posting_id: post_old')

    // Depth is 3: when tick 8 commits, lines of ticks <= 5 leave.
    await emit(es, { event: 'tick_committed', seq: 3, data: { tick_id: 8 } })
    expect(movementLines()).toHaveLength(1)
    expect(movementLines()[0]).toContain('id=post_new')
    expect(detail()).toHaveTextContent('(no row selected)')
    session.stop()
  })

  it('keeps the sub-tab, scope and selection while the section is not shown', async () => {
    const { session, es, view, user } = await start()
    await user.selectOptions(productSelect(), SCOPE_ALL)
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await emit(es, { event: 'posting_entry_event', seq: 1, data: { tick_id: 5, posting_id: 'post_keep' } })
    await user.click(within(screen.getByRole('listbox', { name: 'Books movements' })).getByRole('option'))

    // Leaving the section unmounts it; coming back mounts it again.
    view.unmount()
    renderBooks(session)
    expect(screen.getByRole('tab', { name: 'Movements' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('region', { name: 'Books detail' }).textContent).toContain('posting_id: post_keep')

    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    expect(productSelect().value).toBe(SCOPE_ALL)
    expect(groupHeadings()).toEqual(['p_card', 'p_scheme'])
    session.stop()
  })

  it('returns to Ledgers and the default scope on a world reset', async () => {
    const { session, es, user } = await start()
    await user.selectOptions(productSelect(), SCOPE_ALL)
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await emit(es, { event: 'posting_entry_event', seq: 1, data: { tick_id: 5, posting_id: 'post_gone' } })
    expect(movementLines()).toHaveLength(1)

    await emit(es, {
      event: 'world_restarted',
      seq: 1,
      data: { world_generation: 1, tick_id: 0, snapshot: makeSnapshot({ world_generation: 1, tick_id: 0, ledgers: [] }) },
    })
    expect(screen.getByRole('tab', { name: 'Ledgers' })).toHaveAttribute('aria-selected', 'true')
    expect(productSelect().value).toBe('p_card')
    expect(within(ledgerRegion()).getByText('(no postings yet)')).toBeInTheDocument()
    expect(session.getState().logs.books).toEqual([])
    session.stop()
  })

  it('reaches the sub-tabs, the selector and the lists by keyboard', async () => {
    const { session, es, user } = await start()
    const ledgersTab = screen.getByRole('tab', { name: 'Ledgers' })
    const movementsTab = screen.getByRole('tab', { name: 'Movements' })
    expect(ledgersTab.tagName).toBe('BUTTON')

    await user.tab()
    expect(ledgersTab).toHaveFocus()
    await user.tab()
    expect(movementsTab).toHaveFocus()
    await user.tab()
    expect(productSelect()).toHaveFocus()
    await user.tab()
    expect(ledgerRegion()).toHaveFocus()

    movementsTab.focus()
    await user.keyboard('{Enter}')
    expect(session.getState().ui.subtab.books).toBe('movements')
    const list = screen.getByRole('listbox', { name: 'Books movements' })
    expect(list).toHaveAttribute('tabindex', '0')

    // Older and Live are buttons in the tab order, ahead of the list.
    expect(screen.getByRole('button', { name: 'Older' }).tagName).toBe('BUTTON')
    expect(screen.getByRole('button', { name: 'Live' }).tagName).toBe('BUTTON')

    // With focus on the list, the arrow keys move the selected line.
    await emit(
      es,
      { event: 'posting_entry_event', seq: 1, data: { tick_id: 5, posting_id: 'post_k1' } },
      { event: 'posting_entry_event', seq: 2, data: { tick_id: 5, posting_id: 'post_k2' } },
    )
    list.focus()
    await user.keyboard('{ArrowDown}')
    const detail = () => screen.getByRole('region', { name: 'Books detail' })
    expect(detail().textContent).toContain('posting_id: post_k1')
    await user.keyboard('{ArrowDown}')
    expect(detail().textContent).toContain('posting_id: post_k2')
    session.stop()
  })
})
