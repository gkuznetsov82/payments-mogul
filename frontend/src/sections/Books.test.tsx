// Books section (handoff 93 criterion 9; spec 60 View C, §Section layout) and
// its handoff 94 additions: the Movements filters (criteria 1 and 7; spec 60
// §Web client filters and World layout) and the links from Ledgers to
// Movements (criterion 9; spec 60 §In-app links, Books), and the holder of a
// ledger kept per holder (spec 52 `ledgers`; spec 60 §Web client), and the
// handoff 103 addition: `Open in Flows` beside every ledger row and beside
// the ids of the Movements detail pane (criterion 8; spec 60 §Open in Flows).
// Ids below are fixture data of the harness world; the default world is the
// one captured from the engine (src/test/default-world.json).

import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { filterKey } from '../filters'
import { SCOPE_ALL } from '../scope'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { defaultWorld } from '../test/defaultWorld'
import { MockEventSource, connect, createServer, makeSnapshot, rec, settle } from '../test/harness'
import type { Envelope, FlowNodeRef, Snapshot } from '../types'
import { Books } from './Books'

const CARD_PATH = '[Payables][p_card][To-p_scheme]'
/** The title of the button that is a ledger line: it opens Movements. The
 *  line's other button is `Open in Flows`, beside it (handoff 103). */
const ROW_LINK_TITLE = 'Open the movements of this ledger'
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
/** Path, ledger ref, posting count and net of every ledger line shown. */
const rowCells = () =>
  within(ledgerRegion())
    .queryAllByTestId('ledger-row')
    .map((row) => [...row.querySelectorAll('[data-cell]')].map((cell) => cell.textContent))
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

  // Handoff 96 merge: spec 52 keys a ledger kept per holder by
  // (product_id, ledger_ref, holder_id); spec 60 §Web client, Session and
  // history: Books shows one row per ledgers[] entry, with its holder.
  it('names the holder of a ledger kept per holder, and omits it on a product-wide ledger', async () => {
    const ledger = (ref: string, path: string, extra: Record<string, unknown>) => ({
      product_id: 'p_card',
      ledger_ref: ref,
      path,
      currency: 'USD',
      net_amount: { amount: '5.00', currency: 'USD' },
      posting_count: 1,
      ...extra,
    })
    const snapshot = makeSnapshot({
      ledgers: [
        ledger('customer_funds', '[L][1]', { holder_id: 'pop_a' }),
        ledger('wide_null', '[L][2]', { holder_id: null }),
        ledger('wide_absent', '[L][3]', {}),
        ledger('wide_empty', '[L][4]', { holder_id: '' }),
        ledger('markup', '[L][5]', { holder_id: '<b>h</b>' }),
      ],
    })
    const { session } = await start(snapshot)
    expect(rowCells()).toEqual([
      ['[L][1]', 'customer_funds holder=pop_a', '1', '5.00 USD'],
      ['[L][2]', 'wide_null', '1', '5.00 USD'],
      ['[L][3]', 'wide_absent', '1', '5.00 USD'],
      ['[L][4]', 'wide_empty', '1', '5.00 USD'],
      ['[L][5]', 'markup holder=<b>h</b>', '1', '5.00 USD'],
    ])
    const tags = within(ledgerRegion())
      .getAllByTestId('ledger-row')
      .map((row) => row.querySelector('[data-field="holder_id"]')?.textContent ?? null)
    expect(tags).toEqual([' holder=pop_a', null, null, null, ' holder=<b>h</b>'])
    // The holder is payload text, never markup.
    expect(ledgerRegion().querySelector('b')).toBeNull()
    // The line still has its four cells; the holder sits in the ref cell.
    for (const row of within(ledgerRegion()).getAllByTestId('ledger-row')) {
      expect(row.querySelectorAll('[data-cell]')).toHaveLength(4)
    }
    session.stop()
  })

  it('shows two ledger rows that differ only in holder_id as two rows, each kept by its holder', async () => {
    const PATH = '[Customer][p_card][Funds]'
    const held = (holder: string, net: string, count: number) => ({
      product_id: 'p_card',
      ledger_ref: 'customer_funds',
      path: PATH,
      currency: 'USD',
      net_amount: { amount: net, currency: 'USD' },
      posting_count: count,
      holder_id: holder,
    })
    // Listed out of holder order.
    const { session, es, user } = await start(makeSnapshot({ ledgers: [held('pop_b', '20.00', 2), held('pop_a', '10.00', 1)] }))
    expect(rowCells()).toEqual([
      [PATH, 'customer_funds holder=pop_a', '1', '10.00 USD'],
      [PATH, 'customer_funds holder=pop_b', '2', '20.00 USD'],
    ])
    const buttonOf = (holder: string) => {
      const row = within(ledgerRegion())
        .getAllByTestId('ledger-row')
        .find((el) => el.querySelector('[data-field="holder_id"]')?.textContent === ` holder=${holder}`)
      if (!row) throw new Error(`no ledger row for holder ${holder}`)
      return within(row).getByTitle(ROW_LINK_TITLE)
    }
    expect(buttonOf('pop_a')).not.toBe(buttonOf('pop_b'))

    // The row is identified by its holder: a holder that sorts above it does
    // not hand its button to another row.
    const focused = buttonOf('pop_b')
    focused.focus()
    await emit(es, {
      event: 'state_snapshot',
      seq: 1,
      data: makeSnapshot({ tick_id: 6, ledgers: [held('pop_b', '21.00', 3), held('pop_a', '10.00', 1), held('pop_a2', '1.00', 1)] }),
    })
    expect(rowCells()).toEqual([
      [PATH, 'customer_funds holder=pop_a', '1', '10.00 USD'],
      [PATH, 'customer_funds holder=pop_a2', '1', '1.00 USD'],
      [PATH, 'customer_funds holder=pop_b', '3', '21.00 USD'],
    ])
    expect(buttonOf('pop_b')).toBe(focused)
    expect(focused).toHaveFocus()
    // The link of a per-holder row is the ledger link it always was.
    await user.keyboard('{Enter}')
    expect(session.getState().ui.scope[filterKey('books', 'product')]).toBe('p_card')
    expect(session.getState().ui.scope[filterKey('books', 'ledger')]).toBe('customer_funds')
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
    // Movements does not show the ledger totals. Its selectors are the
    // movement filters of handoff 94, in the order spec 60 gives; the Ledgers
    // scope selector is not among them.
    const bar = screen.getByRole('group', { name: 'Books filters' })
    expect(within(bar).getAllByRole('combobox').map((el) => el.getAttribute('aria-label'))).toEqual([
      'Product',
      'Ledger',
      'Counterparty',
      'Category',
      'Status',
    ])
    expect(screen.getAllByRole('combobox')).toHaveLength(5)
    expect(session.getState().ui.scope.booksProduct).toBeUndefined()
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

// ---------------------------------------------------------------- handoff 94

const EXPENSE_PATH = '[Expense][p_card][Fees]'
const INCOME_PATH = '[Income][p_scheme][Fees]'
const CASH_PATH = '[Cash][p_card]'

const posting = (seq: number, data: Envelope['data']): Envelope => ({ event: 'posting_entry_event', seq, data })
const settlement = (seq: number, data: Envelope['data']): Envelope => ({ event: 'settlement_resolution_event', seq, data })
const usd = (amount: string) => ({ amount, currency: 'USD' })

/**
 * Postings and settlements of two products over three ticks: five ledgers,
 * three settlement parties, both invoice categories, four statuses, and one
 * posting with no `tick_id`. Each id the text box searches appears on one line.
 */
function movementFixture(): Envelope[] {
  return [
    posting(1, {
      tick_id: 5,
      product_id: 'p_card',
      pipeline_profile_id: 'card_profile',
      posting_id: 'post_a1',
      trigger_id: 'trig_alpha',
      source_ledger_ref: 'exp_ref',
      source_ledger_path: EXPENSE_PATH,
      destination_ledger_ref: 'fee_payable',
      destination_ledger_path: CARD_PATH,
      amount: usd('10.00'),
      status: 'posted',
    }),
    settlement(2, {
      tick_id: 5,
      product_id: 'p_scheme',
      invoice_id: 'inv_one',
      invoice_category: 'fee',
      fee_id: 'fee_omega',
      creditor_agent_id: 'v_scheme',
      debtor_agent_id: 'v_issuer',
      mode: 'autopay',
      settled_amount: usd('10.00'),
      residual_amount: usd('0.00'),
      final_status: 'paid',
    }),
    posting(3, {
      tick_id: 6,
      product_id: 'p_scheme',
      pipeline_profile_id: 'scheme_profile',
      posting_id: 'post_b1',
      trigger_id: 'trig_beta',
      source_ledger_ref: 'fee_receivable',
      source_ledger_path: SCHEME_PATH,
      destination_ledger_ref: 'inc_ref',
      destination_ledger_path: INCOME_PATH,
      amount: usd('10.00'),
      status: 'posted',
    }),
    settlement(4, {
      tick_id: 6,
      product_id: 'p_scheme',
      invoice_id: 'inv_two',
      invoice_category: 'settlement_demand',
      settlement_demand_id: 'sd_sigma',
      creditor_agent_id: 'v_scheme',
      debtor_agent_id: 'v_issuer',
      mode: 'autopay',
      settled_amount: usd('0.00'),
      residual_amount: usd('500.00'),
      final_status: 'failed',
    }),
    posting(5, {
      tick_id: 7,
      product_id: 'p_card',
      pipeline_profile_id: 'card_profile',
      posting_id: 'post_a2',
      trigger_id: 'trig_gamma',
      source_ledger_ref: 'fee_payable',
      source_ledger_path: CARD_PATH,
      destination_ledger_ref: 'cash_ref',
      destination_ledger_path: CASH_PATH,
      amount: usd('10.00'),
      status: 'reversed',
    }),
    settlement(6, {
      tick_id: 7,
      product_id: 'p_card',
      invoice_id: 'inv_three',
      invoice_category: 'fee',
      fee_id: 'fee_kappa',
      creditor_agent_id: 'v_proc',
      debtor_agent_id: 'v_scheme',
      mode: 'pay_now',
      settled_amount: usd('7.00'),
      residual_amount: usd('0.00'),
      final_status: 'paid',
    }),
    // No `tick_id` and no status: hidden by a tick bound and by any status.
    posting(7, {
      product_id: 'p_scheme',
      pipeline_profile_id: 'scheme_profile',
      posting_id: 'post_nt',
      trigger_id: 'trig_delta',
      source_ledger_ref: 'fee_receivable',
      source_ledger_path: SCHEME_PATH,
      destination_ledger_ref: 'inc_ref',
      destination_ledger_path: INCOME_PATH,
      amount: usd('1.00'),
    }),
  ]
}

const ALL_LINES = ['post_a1', 'inv_one', 'post_b1', 'inv_two', 'post_a2', 'inv_three', 'post_nt']

const movementList = () => screen.getByRole('listbox', { name: 'Books movements' })
/** The posting id or the invoice id of every line shown, in list order. */
const shownIds = () => movementLines().map((line) => /\b(?:id|inv)=(\S+)/.exec(line)?.[1] ?? line)
const filter = (name: string) => screen.getByRole<HTMLSelectElement>('combobox', { name })
const optionsOf = (name: string) => [...filter(name).options].map((o) => o.textContent)
const tickFrom = () => screen.getByRole<HTMLInputElement>('spinbutton', { name: 'Tick from' })
const tickTo = () => screen.getByRole<HTMLInputElement>('spinbutton', { name: 'Tick to' })
const textBox = () => screen.getByRole<HTMLInputElement>('searchbox', { name: 'Text' })
const clearButton = () => screen.getByRole('button', { name: 'Clear filters' })
const detailPane = () => screen.getByRole('region', { name: 'Books detail' })
const FILTER_NAMES = ['Product', 'Ledger', 'Counterparty', 'Category', 'Status']
const filterValues = () => FILTER_NAMES.map((name) => filter(name).value)
const EVERY_FILTER_ALL = FILTER_NAMES.map(() => SCOPE_ALL)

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

/** Books on Movements, holding the fixture lines. */
async function startMovements(snapshot: Snapshot = makeSnapshot()) {
  const ctx = await start(snapshot)
  await ctx.user.click(screen.getByRole('tab', { name: 'Movements' }))
  await emit(ctx.es, ...movementFixture())
  expect(shownIds()).toEqual(ALL_LINES)
  return ctx
}

describe('Books / Movements filters (handoff 94 criterion 1)', () => {
  beforeEach(() => MockEventSource.reset())

  it('starts with every filter at All, nothing hidden and Clear filters disabled', async () => {
    const { session } = await startMovements()
    expect(filterValues()).toEqual(EVERY_FILTER_ALL)
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(clearButton()).toBeDisabled()
    expect(screen.queryByTestId('filter-note-books')).not.toBeInTheDocument()
    // The bar sits above the list.
    const bar = screen.getByRole('group', { name: 'Books filters' })
    expect(bar.compareDocumentPosition(movementList()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    // No filter is stored until the operator sets one.
    expect(Object.keys(session.getState().ui.scope).filter((key) => key.startsWith('f:'))).toEqual([])
    session.stop()
  })

  it('filters by product: the product_id of the line', async () => {
    const { session, user } = await startMovements()
    await user.selectOptions(filter('Product'), 'p_card')
    expect(shownIds()).toEqual(['post_a1', 'post_a2', 'inv_three'])
    expect(session.getState().ui.scope[filterKey('books', 'product')]).toBe('p_card')
    await user.selectOptions(filter('Product'), 'p_scheme')
    expect(shownIds()).toEqual(['inv_one', 'post_b1', 'inv_two', 'post_nt'])
    await user.selectOptions(filter('Product'), SCOPE_ALL)
    expect(shownIds()).toEqual(ALL_LINES)
    expect(clearButton()).toBeDisabled()
    session.stop()
  })

  it('filters by ledger on either side of a posting, and hides settlements while a ledger is chosen', async () => {
    const { session, user } = await startMovements()
    // Options: the source and destination refs of the held postings.
    expect(optionsOf('Ledger')).toEqual(['All', 'cash_ref', 'exp_ref', 'fee_payable', 'fee_receivable', 'inc_ref'])
    // Destination of one posting, source of another.
    await user.selectOptions(filter('Ledger'), 'fee_payable')
    expect(shownIds()).toEqual(['post_a1', 'post_a2'])
    await user.selectOptions(filter('Ledger'), 'fee_receivable')
    expect(shownIds()).toEqual(['post_b1', 'post_nt'])
    await user.selectOptions(filter('Ledger'), 'cash_ref')
    expect(shownIds()).toEqual(['post_a2'])
    // No settlement carries a ledger ref, so none is shown under any ledger.
    for (const ref of ['cash_ref', 'exp_ref', 'fee_payable', 'fee_receivable', 'inc_ref']) {
      await user.selectOptions(filter('Ledger'), ref)
      expect(shownIds().filter((id) => id.startsWith('inv_'))).toEqual([])
    }
    session.stop()
  })

  it('filters by counterparty on either side of a settlement, and hides postings while one is chosen', async () => {
    const { session, user } = await startMovements()
    expect(optionsOf('Counterparty')).toEqual(['All', 'v_issuer', 'v_proc', 'v_scheme'])
    await user.selectOptions(filter('Counterparty'), 'v_issuer')
    expect(shownIds()).toEqual(['inv_one', 'inv_two'])
    await user.selectOptions(filter('Counterparty'), 'v_proc')
    expect(shownIds()).toEqual(['inv_three'])
    // Creditor of two settlements, debtor of the third.
    await user.selectOptions(filter('Counterparty'), 'v_scheme')
    expect(shownIds()).toEqual(['inv_one', 'inv_two', 'inv_three'])
    session.stop()
  })

  it('filters by category: posting, fee, settlement_demand', async () => {
    const { session, user } = await startMovements()
    // Fixed contract tokens, whatever the held lines carry.
    expect(optionsOf('Category')).toEqual(['All', 'posting', 'fee', 'settlement_demand'])
    await user.selectOptions(filter('Category'), 'posting')
    expect(shownIds()).toEqual(['post_a1', 'post_b1', 'post_a2', 'post_nt'])
    await user.selectOptions(filter('Category'), 'fee')
    expect(shownIds()).toEqual(['inv_one', 'inv_three'])
    await user.selectOptions(filter('Category'), 'settlement_demand')
    expect(shownIds()).toEqual(['inv_two'])
    session.stop()
  })

  it('decides the category by the event: only a settlement is a fee or a settlement_demand', async () => {
    const { session, es, user } = await startMovements()
    // A posting is `posting` whatever else its payload carries.
    await emit(es, posting(8, { tick_id: 7, product_id: 'p_card', posting_id: 'post_cat', invoice_category: 'fee', status: 'posted' }))
    await user.selectOptions(filter('Category'), 'fee')
    expect(shownIds()).toEqual(['inv_one', 'inv_three'])
    await user.selectOptions(filter('Category'), 'settlement_demand')
    expect(shownIds()).toEqual(['inv_two'])
    await user.selectOptions(filter('Category'), 'posting')
    expect(shownIds()).toEqual(['post_a1', 'post_b1', 'post_a2', 'post_nt', 'post_cat'])
    session.stop()
  })

  it('filters by status: status of a posting, final_status of a settlement', async () => {
    const { session, user } = await startMovements()
    expect(optionsOf('Status')).toEqual(['All', 'failed', 'paid', 'posted', 'reversed'])
    await user.selectOptions(filter('Status'), 'posted')
    expect(shownIds()).toEqual(['post_a1', 'post_b1'])
    await user.selectOptions(filter('Status'), 'reversed')
    expect(shownIds()).toEqual(['post_a2'])
    await user.selectOptions(filter('Status'), 'paid')
    expect(shownIds()).toEqual(['inv_one', 'inv_three'])
    await user.selectOptions(filter('Status'), 'failed')
    expect(shownIds()).toEqual(['inv_two'])
    // The posting that carries no status is under none of them.
    session.stop()
  })

  it('filters by an inclusive tick range, and hides a line with no tick_id when a bound is set', async () => {
    const { session, user } = await startMovements()
    await setTick(user, tickFrom(), '6')
    expect(shownIds()).toEqual(['post_b1', 'inv_two', 'post_a2', 'inv_three'])
    await setTick(user, tickTo(), '6')
    expect(shownIds()).toEqual(['post_b1', 'inv_two'])
    expect(session.getState().ui.scope[filterKey('books', 'tickFrom')]).toBe('6')
    expect(session.getState().ui.scope[filterKey('books', 'tickTo')]).toBe('6')
    // An empty bound is no bound on that side.
    await setTick(user, tickFrom(), '')
    expect(shownIds()).toEqual(['post_a1', 'inv_one', 'post_b1', 'inv_two'])
    await setTick(user, tickTo(), '5')
    expect(shownIds()).toEqual(['post_a1', 'inv_one'])
    // A range that holds no tick shows the empty-list text, not a stale line.
    await setTick(user, tickTo(), '2')
    expect(shownIds()).toEqual([])
    expect(within(movementList()).getByText('(no held line matches the filters)')).toBeInTheDocument()
    // With both bounds empty the line with no tick_id is back.
    await setTick(user, tickTo(), '')
    expect(shownIds()).toEqual(ALL_LINES)
    session.stop()
  })

  it('matches text against the visible line and each named payload id, whatever the case', async () => {
    const { session, user } = await startMovements()
    const cases: [string, string[]][] = [
      // posting id and trigger id
      ['POST_B1', ['post_b1']],
      ['Trig_Gamma', ['post_a2']],
      // ledger refs: not part of the visible line
      ['exp_ref', ['post_a1']],
      ['CASH_REF', ['post_a2']],
      ['fee_payable', ['post_a1', 'post_a2']],
      // ledger paths, brackets literal
      ['[income][P_SCHEME]', ['post_b1', 'post_nt']],
      [EXPENSE_PATH, ['post_a1']],
      // invoice id
      ['INV_TWO', ['inv_two']],
      // fee id and settlement demand id: not part of the visible line
      ['fee_omega', ['inv_one']],
      ['Fee_Kappa', ['inv_three']],
      ['SD_SIGMA', ['inv_two']],
      // the visible line itself
      ['mode=PAY_NOW', ['inv_three']],
      ['settle t6', ['inv_two']],
      ['final=paid', ['inv_one', 'inv_three']],
      // nothing matches
      ['no such text', []],
    ]
    for (const [value, expected] of cases) {
      await search(user, value)
      expect(textBox().value).toBe(value)
      expect(shownIds(), `text "${value}"`).toEqual(expected)
    }
    // An empty box matches every line.
    await search(user, '')
    expect(shownIds()).toEqual(ALL_LINES)
    // The fixture keeps the searched ids out of the lines' own text.
    expect(movementLines().join('\n')).not.toMatch(/fee_omega|fee_kappa|sd_sigma|exp_ref|cash_ref/)
    session.stop()
  })

  it('combines filters with AND', async () => {
    const { session, user } = await startMovements()
    await user.selectOptions(filter('Product'), 'p_scheme')
    await user.selectOptions(filter('Category'), 'posting')
    expect(shownIds()).toEqual(['post_b1', 'post_nt'])
    await setTick(user, tickFrom(), '6')
    expect(shownIds()).toEqual(['post_b1'])
    await search(user, 'trig_delta')
    expect(shownIds()).toEqual([])
    await search(user, 'trig_beta')
    expect(shownIds()).toEqual(['post_b1'])
    // Ledger and counterparty exclude each other: postings carry no party,
    // settlements no ledger.
    await user.click(clearButton())
    await user.selectOptions(filter('Ledger'), 'fee_payable')
    await user.selectOptions(filter('Counterparty'), 'v_scheme')
    expect(shownIds()).toEqual([])
    // Status and category on settlements.
    await user.selectOptions(filter('Ledger'), SCOPE_ALL)
    await user.selectOptions(filter('Status'), 'paid')
    expect(shownIds()).toEqual(['inv_one', 'inv_three'])
    await user.selectOptions(filter('Counterparty'), 'v_issuer')
    expect(shownIds()).toEqual(['inv_one'])
    session.stop()
  })

  it('Clear filters restores the full held list and empties the text box and the tick bounds', async () => {
    const { session, user } = await startMovements()
    expect(clearButton()).toBeDisabled()
    await user.selectOptions(filter('Product'), 'p_card')
    expect(clearButton()).toBeEnabled()
    await user.selectOptions(filter('Ledger'), 'fee_payable')
    await user.selectOptions(filter('Category'), 'posting')
    await user.selectOptions(filter('Status'), 'reversed')
    await setTick(user, tickFrom(), '7')
    await setTick(user, tickTo(), '7')
    await search(user, 'post_a2')
    expect(shownIds()).toEqual(['post_a2'])
    expect(screen.getByTestId('filter-note-books')).toHaveTextContent('Filters show 1 of 7 held lines')

    await user.click(clearButton())
    expect(shownIds()).toEqual(ALL_LINES)
    expect(filterValues()).toEqual(EVERY_FILTER_ALL)
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(clearButton()).toBeDisabled()
    expect(screen.queryByTestId('filter-note-books')).not.toBeInTheDocument()
    expect(Object.entries(session.getState().ui.scope).filter(([key, value]) => key.startsWith('f:') && value !== undefined)).toEqual([])

    // Each kind of filter alone enables Clear filters, and it clears that one.
    await setTick(user, tickTo(), '5')
    expect(clearButton()).toBeEnabled()
    await user.click(clearButton())
    expect(tickTo().value).toBe('')
    await search(user, 'inv_')
    expect(clearButton()).toBeEnabled()
    await user.click(clearButton())
    expect(textBox().value).toBe('')
    await user.selectOptions(filter('Counterparty'), 'v_proc')
    expect(clearButton()).toBeEnabled()
    await user.click(clearButton())
    expect(shownIds()).toEqual(ALL_LINES)
    session.stop()
  })

  it('keeps the filters while the section is not shown, and clears them on a world reset', async () => {
    const { session, es, view, user } = await startMovements()
    await user.selectOptions(filter('Category'), 'fee')
    await search(user, 'fee_kappa')
    expect(shownIds()).toEqual(['inv_three'])

    view.unmount()
    renderBooks(session)
    expect(filter('Category').value).toBe('fee')
    expect(textBox().value).toBe('fee_kappa')
    expect(shownIds()).toEqual(['inv_three'])

    await emit(es, {
      event: 'world_restarted',
      seq: 1,
      data: { world_generation: 1, tick_id: 0, snapshot: makeSnapshot({ world_generation: 1, tick_id: 0 }) },
    })
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(filterValues()).toEqual(EVERY_FILTER_ALL)
    expect(textBox().value).toBe('')
    expect(clearButton()).toBeDisabled()
    session.stop()
  })

  it('reaches every filter control by keyboard, in the order the spec gives, ahead of the list', async () => {
    const { session, user } = await startMovements()
    screen.getByRole('button', { name: 'Live' }).focus()
    for (const name of FILTER_NAMES) {
      await user.tab()
      expect(filter(name)).toHaveFocus()
    }
    await user.tab()
    expect(tickFrom()).toHaveFocus()
    await user.tab()
    expect(tickTo()).toHaveFocus()
    await user.tab()
    expect(textBox()).toHaveFocus()
    // Typed, not pasted: the keyboard alone sets a filter.
    await user.keyboard('inv_one')
    expect(shownIds()).toEqual(['inv_one'])
    await user.tab()
    expect(clearButton()).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(shownIds()).toEqual(ALL_LINES)
    expect(textBox().value).toBe('')
    // The list is a tab stop of its own.
    expect(movementList()).toHaveAttribute('tabindex', '0')
    session.stop()
  })
})

describe('Books: a filter only hides (handoff 94 criterion 7)', () => {
  beforeEach(() => MockEventSource.reset())

  it('leaves the Ledgers totals, the held lines and the server alone', async () => {
    const { server, session, user } = await start()
    await user.selectOptions(productSelect(), SCOPE_ALL)
    const totals = rowCells()
    expect(totals).toEqual([
      [CARD_PATH, 'fee_payable', '6', '42.10 USD'],
      [SCHEME_PATH, 'fee_receivable', '6', '42.10 USD'],
    ])
    const snapshot = session.getState().snapshot

    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await act(async () => {
      for (const envelope of movementFixture()) MockEventSource.last.emit(envelope)
      await settle()
    })
    const held = session.getState().logs.books
    const requests = server.calls.length

    await user.selectOptions(filter('Product'), 'p_card')
    await user.selectOptions(filter('Ledger'), 'fee_payable')
    await user.selectOptions(filter('Category'), 'posting')
    await user.selectOptions(filter('Status'), 'posted')
    await setTick(user, tickFrom(), '5')
    await setTick(user, tickTo(), '5')
    await search(user, 'post_a1')
    await settle()
    expect(shownIds()).toEqual(['post_a1'])
    expect(screen.getByTestId('filter-note-books')).toHaveTextContent('Filters show 1 of 7 held lines. Totals are not affected.')

    // The session holds every line, the very same entries, and the snapshot
    // it had. No filter change made a request.
    expect(session.getState().logs.books).toHaveLength(7)
    expect(session.getState().logs.books).toEqual(held)
    expect(session.getState().snapshot).toBe(snapshot)
    expect(server.calls.length).toBe(requests)

    // The totals are the snapshot's, with the filters still set.
    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    expect(rowCells()).toEqual(totals)
    expect(session.getState().ui.scope[filterKey('books', 'ledger')]).toBe('fee_payable')

    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await user.click(clearButton())
    expect(server.calls.length).toBe(requests)
    expect(shownIds()).toEqual(ALL_LINES)
    session.stop()
  })

  it('builds the options from the held lines and the snapshot, not from a list of its own', async () => {
    const { session, es, user } = await start()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    // Nothing held: the products of the snapshot are options already; a
    // ledger, a party or a status is an option only once a held line names it,
    // although ledgers[] of the snapshot names two ledgers.
    expect(optionsOf('Product')).toEqual(['All', 'p_card', 'p_scheme'])
    expect(optionsOf('Ledger')).toEqual(['All'])
    expect(optionsOf('Counterparty')).toEqual(['All'])
    expect(optionsOf('Status')).toEqual(['All'])
    expect(optionsOf('Category')).toEqual(['All', 'posting', 'fee', 'settlement_demand'])

    await emit(
      es,
      posting(1, { tick_id: 5, product_id: 'p_new', posting_id: 'post_n', source_ledger_ref: 'ref_x', destination_ledger_ref: 'ref_y' }),
      settlement(2, { tick_id: 5, invoice_id: 'inv_n', creditor_agent_id: 'v_new', final_status: 'paid' }),
    )
    // A product only a held line names is an option too.
    expect(optionsOf('Product')).toEqual(['All', 'p_card', 'p_new', 'p_scheme'])
    expect(optionsOf('Ledger')).toEqual(['All', 'ref_x', 'ref_y'])
    expect(optionsOf('Counterparty')).toEqual(['All', 'v_new'])
    expect(optionsOf('Status')).toEqual(['All', 'paid'])

    // When the line leaves the window its values leave the options.
    await emit(es, { event: 'tick_committed', seq: 3, data: { tick_id: 8 } })
    expect(session.getState().logs.books).toHaveLength(0)
    expect(optionsOf('Product')).toEqual(['All', 'p_card', 'p_scheme'])
    expect(optionsOf('Ledger')).toEqual(['All'])
    session.stop()
  })

  it('takes the options from whatever world is running', async () => {
    const world = makeSnapshot({
      vendors: { z_vendor: { vendor_id: 'z_vendor', products: { z_product: { product_id: 'z_product' } } } },
      ledgers: [],
    })
    const { session, user } = await start(world)
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(optionsOf('Product')).toEqual(['All', 'z_product'])
    session.stop()
  })

  it('shows no selection while a filter hides the selected line, and selects it again when cleared', async () => {
    const { session, user } = await startMovements()
    const optionOf = (id: string) => within(movementList()).getByText(new RegExp(`id=${id} `))
    await user.click(optionOf('post_b1'))
    const selectedId = session.getState().ui.selected.books
    expect(selectedId).not.toBeNull()
    expect(optionOf('post_b1')).toHaveAttribute('aria-selected', 'true')
    expect(detailPane().textContent).toContain('posting_id: post_b1')

    // Hidden by a filter: no row is selected, the pane says so, the stored
    // selection stays.
    await user.selectOptions(filter('Product'), 'p_card')
    expect(shownIds()).toEqual(['post_a1', 'post_a2', 'inv_three'])
    expect(within(movementList()).queryAllByRole('option', { selected: true })).toEqual([])
    expect(movementList()).not.toHaveAttribute('aria-activedescendant')
    expect(detailPane()).toHaveTextContent('(no row selected)')
    expect(detailPane().textContent).not.toContain('post_b1')
    expect(session.getState().ui.selected.books).toBe(selectedId)

    // A filter that still shows the line keeps it selected.
    await user.selectOptions(filter('Product'), 'p_scheme')
    expect(optionOf('post_b1')).toHaveAttribute('aria-selected', 'true')
    expect(detailPane().textContent).toContain('posting_id: post_b1')

    await user.selectOptions(filter('Category'), 'fee')
    expect(detailPane()).toHaveTextContent('(no row selected)')
    await user.click(clearButton())
    expect(optionOf('post_b1')).toHaveAttribute('aria-selected', 'true')
    expect(detailPane().textContent).toContain('posting_id: post_b1')
    expect(session.getState().ui.selected.books).toBe(selectedId)
    session.stop()
  })

  it('moves the selection only among the lines shown when the arrow keys are used under a filter', async () => {
    const { session, user } = await startMovements()
    await user.selectOptions(filter('Category'), 'posting')
    movementList().focus()
    await user.keyboard('{ArrowDown}')
    expect(detailPane().textContent).toContain('posting_id: post_a1')
    await user.keyboard('{ArrowDown}')
    // The settlement between the two postings is hidden and is skipped.
    expect(detailPane().textContent).toContain('posting_id: post_b1')
    await user.keyboard('{End}')
    expect(detailPane().textContent).toContain('posting_id: post_nt')
    session.stop()
  })

  it('Older fetches the Books event names whatever the filters, and the fetched block is filtered too', async () => {
    // Depth 3 at tick 5: ticks 1 and 2 are older than the window.
    const records = [
      rec(1, 1, 'posting_entry_event', { posting_id: 'old_card', product_id: 'p_card', destination_ledger_ref: 'fee_payable' }),
      rec(2, 1, 'posting_entry_event', { posting_id: 'old_scheme', product_id: 'p_scheme', source_ledger_ref: 'fee_receivable' }),
      rec(3, 2, 'settlement_resolution_event', { invoice_id: 'old_inv', product_id: 'p_card', invoice_category: 'fee', final_status: 'paid' }),
      rec(4, 2, 'value_transfer_event', { transfer_id: 'old_xfer', product_id: 'p_card', status: 'executed' }),
      rec(5, 4, 'posting_entry_event', { posting_id: 'win_card', product_id: 'p_card', destination_ledger_ref: 'fee_payable' }),
    ]
    const { server, session, user } = await start(makeSnapshot({ last_event_seq: 5 }), records)
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(shownIds()).toEqual(['win_card'])
    await user.selectOptions(filter('Product'), 'p_card')
    await user.selectOptions(filter('Category'), 'posting')
    // No held line names this ledger yet: it is not an option.
    expect(optionsOf('Ledger')).toEqual(['All', 'fee_payable'])

    const before = server.callsTo('GET', '/history/events').length
    await user.click(screen.getByRole('button', { name: 'Older' }))
    await waitFor(() => expect(session.getState().logs.books).toHaveLength(4))
    // One request, with the section's event names and no filter of the view.
    const calls = server.callsTo('GET', '/history/events').slice(before)
    expect(calls).toHaveLength(1)
    expect(calls[0].query.getAll('event')).toEqual(['posting_entry_event', 'settlement_resolution_event'])
    // The three ticks before the oldest held line, which is of tick 4.
    expect(calls[0].query.get('from_tick')).toBe('1')
    expect(calls[0].query.get('to_tick')).toBe('3')
    expect(calls[0].query.has('product_id')).toBe(false)

    // The block is held whole and shown through the same filters.
    expect(shownIds()).toEqual(['old_card', 'win_card'])
    expect(screen.getByTestId('filter-note-books')).toHaveTextContent('Filters show 2 of 4 held lines')
    // Its values are options now.
    expect(optionsOf('Ledger')).toEqual(['All', 'fee_payable', 'fee_receivable'])
    await user.click(clearButton())
    expect(shownIds()).toEqual(['old_card', 'old_scheme', 'old_inv', 'win_card'])

    // Live drops the block; the filters stay as they are.
    await user.selectOptions(filter('Product'), 'p_scheme')
    expect(shownIds()).toEqual(['old_scheme'])
    await user.click(screen.getByRole('button', { name: 'Live' }))
    expect(shownIds()).toEqual([])
    expect(filter('Product').value).toBe('p_scheme')
    expect(within(movementList()).getByText('(no held line matches the filters)')).toBeInTheDocument()
    session.stop()
  })

  it('filters a line that arrives on the stream at once, without changing the filters', async () => {
    const { session, es, user } = await startMovements()
    await user.selectOptions(filter('Ledger'), 'cash_ref')
    expect(shownIds()).toEqual(['post_a2'])
    await emit(
      es,
      posting(8, { tick_id: 7, product_id: 'p_card', posting_id: 'post_late', source_ledger_ref: 'cash_ref', destination_ledger_ref: 'exp_ref' }),
      posting(9, { tick_id: 7, product_id: 'p_card', posting_id: 'post_other', source_ledger_ref: 'exp_ref', destination_ledger_ref: 'fee_payable' }),
    )
    expect(shownIds()).toEqual(['post_a2', 'post_late'])
    expect(session.getState().logs.books).toHaveLength(9)
    session.stop()
  })
})

// ---- In-app links (handoff 94 criterion 9; spec 60 §In-app links, Books)

/** The whole page, on Books. A link switches sub-tab and moves focus. */
async function startApp(snapshot: Snapshot = makeSnapshot(), envelopes: Envelope[] = movementFixture()) {
  const server = createServer({ snapshot })
  const { session, es } = await connect(server)
  render(<App session={session} />)
  const user = userEvent.setup()
  await emit(es, ...envelopes)
  await user.click(screen.getByRole('tab', { name: /Books$/ }))
  await user.selectOptions(productSelect(), SCOPE_ALL)
  return { server, session, es, user }
}

const headingLink = (productId: string) => within(ledgerRegion()).getByRole('button', { name: productId })
/** The link of the ledger line that shows `path`. */
function rowLink(path: string): HTMLElement {
  const row = within(ledgerRegion())
    .getAllByTestId('ledger-row')
    .find((el) => el.querySelector('[data-cell="path"]')?.textContent === path)
  if (!row) throw new Error(`no ledger row for ${path}`)
  return within(row).getByTitle(ROW_LINK_TITLE)
}
const onMovements = () => {
  expect(screen.getByRole('tab', { name: /Books$/ })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('tab', { name: 'Movements' })).toHaveAttribute('aria-selected', 'true')
}

describe('Books / Ledgers links to Movements (handoff 94 criterion 9)', () => {
  beforeEach(() => MockEventSource.reset())

  it('makes each product heading and each ledger row one button, with the totals as its text', async () => {
    const { session } = await startApp()
    const headings = within(ledgerRegion()).getAllByTestId('ledger-group-heading')
    expect(headings.map((h) => within(h).getByRole('button').textContent)).toEqual(['p_card', 'p_scheme'])
    for (const row of within(ledgerRegion()).getAllByTestId('ledger-row')) {
      const buttons = within(row).getAllByRole('button')
      // The line is the link: one button holding every cell, and no control
      // inside it. `Open in Flows` is a second button beside it, a sibling
      // (handoff 103).
      expect(buttons).toHaveLength(2)
      expect(buttons[0].tagName).toBe('BUTTON')
      expect(buttons[0]).toHaveAttribute('type', 'button')
      expect(buttons[0]).toHaveAttribute('title', ROW_LINK_TITLE)
      expect(buttons[0].querySelectorAll('[data-cell]')).toHaveLength(4)
      expect(row.querySelectorAll('[data-cell]')).toHaveLength(4)
      expect(buttons[0].querySelector('button, a, select, input, [tabindex]')).toBeNull()
      expect(buttons[1]).toHaveAttribute('data-flow-link')
      expect(buttons[1].closest(`[title="${ROW_LINK_TITLE}"]`)).toBeNull()
    }
    // The link text is the line itself.
    expect(rowLink(CARD_PATH)).toHaveAccessibleName(`${CARD_PATH} fee_payable 6 42.10 USD`)
    // The totals are unchanged by being links.
    expect(rowCells()).toEqual([
      [CARD_PATH, 'fee_payable', '6', '42.10 USD'],
      [SCHEME_PATH, 'fee_receivable', '6', '42.10 USD'],
    ])
    session.stop()
  })

  it('a product heading opens Movements with product set and every other filter All', async () => {
    const { server, session, user } = await startApp()
    const requests = server.calls.length
    await user.click(headingLink('p_card'))
    onMovements()
    expect(filterValues()).toEqual(['p_card', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(shownIds()).toEqual(['post_a1', 'post_a2', 'inv_three'])
    expect(movementList()).toHaveFocus()
    // A link is navigation inside the page: nothing is fetched.
    expect(server.calls.length).toBe(requests)

    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    await user.click(headingLink('p_scheme'))
    expect(filterValues()).toEqual(['p_scheme', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(shownIds()).toEqual(['inv_one', 'post_b1', 'inv_two', 'post_nt'])
    session.stop()
  })

  it('a ledger row opens Movements with product and ledger set, shows that ledger’s postings and focuses the list', async () => {
    const { session, user } = await startApp()
    await user.click(rowLink(CARD_PATH))
    onMovements()
    expect(filterValues()).toEqual(['p_card', 'fee_payable', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(session.getState().ui.scope[filterKey('books', 'product')]).toBe('p_card')
    expect(session.getState().ui.scope[filterKey('books', 'ledger')]).toBe('fee_payable')
    // The postings whose source or destination ref is that ledger. The
    // settlement of the same product stays hidden while a ledger is set.
    expect(shownIds()).toEqual(['post_a1', 'post_a2'])
    expect(movementLines().join('\n')).not.toContain('settle ')
    expect(movementList()).toHaveFocus()
    expect(clearButton()).toBeEnabled()
    // The Ledgers scope selector is not what the link changed.
    expect(session.getState().ui.scope.booksProduct).toBe(SCOPE_ALL)

    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    await user.click(rowLink(SCHEME_PATH))
    expect(filterValues()).toEqual(['p_scheme', 'fee_receivable', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(shownIds()).toEqual(['post_b1', 'post_nt'])
    expect(movementList()).toHaveFocus()
    session.stop()
  })

  it('resets every filter that was set before', async () => {
    const { session, user } = await startApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await user.selectOptions(filter('Product'), 'p_scheme')
    await user.selectOptions(filter('Counterparty'), 'v_issuer')
    await user.selectOptions(filter('Category'), 'settlement_demand')
    await user.selectOptions(filter('Status'), 'failed')
    await setTick(user, tickFrom(), '6')
    await setTick(user, tickTo(), '6')
    await search(user, 'sd_sigma')
    expect(shownIds()).toEqual(['inv_two'])

    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    await user.click(rowLink(CARD_PATH))
    expect(filterValues()).toEqual(['p_card', 'fee_payable', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(shownIds()).toEqual(['post_a1', 'post_a2'])

    // A heading link resets the ledger the row link had set.
    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    await user.click(headingLink('p_card'))
    expect(filterValues()).toEqual(['p_card', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(shownIds()).toEqual(['post_a1', 'post_a2', 'inv_three'])
    session.stop()
  })

  it('shows the linked ledger in the control when no held line carries it, with an empty list', async () => {
    const snapshot = makeSnapshot()
    snapshot.ledgers = [
      ...(snapshot.ledgers ?? []),
      { product_id: 'p_card', ledger_ref: 'quiet_ref', path: '[Quiet][p_card]', currency: 'USD', net_amount: usd('3.00'), posting_count: 1 },
    ]
    const { server, session, user } = await startApp(snapshot)
    const requests = server.calls.length
    await user.click(rowLink('[Quiet][p_card]'))
    onMovements()
    // The control states the filter although no held posting names the ledger.
    expect(filter('Ledger').value).toBe('quiet_ref')
    expect(optionsOf('Ledger')).toContain('quiet_ref')
    expect(filter('Product').value).toBe('p_card')
    expect(shownIds()).toEqual([])
    expect(within(movementList()).getByText('(no held line matches the filters)')).toBeInTheDocument()
    expect(session.getState().logs.books).toHaveLength(7)
    expect(movementList()).toHaveFocus()
    // The link itself asks the server for nothing.
    expect(server.calls.length).toBe(requests)
    // Back to All, the value no line carries is no longer offered.
    await user.selectOptions(filter('Ledger'), SCOPE_ALL)
    expect(optionsOf('Ledger')).not.toContain('quiet_ref')
    session.stop()
  })

  it('a link with nothing held still sets the filters, and Older still fetches the Books events', async () => {
    const server = createServer({
      snapshot: makeSnapshot({ last_event_seq: 2 }),
      records: [
        rec(1, 1, 'posting_entry_event', { posting_id: 'old_payable', product_id: 'p_card', destination_ledger_ref: 'fee_payable' }),
        rec(2, 1, 'posting_entry_event', { posting_id: 'old_other', product_id: 'p_card', destination_ledger_ref: 'other_ref' }),
      ],
    })
    const { session } = await connect(server)
    render(<App session={session} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: /Books$/ }))
    await user.click(rowLink(CARD_PATH))
    expect(filterValues()).toEqual(['p_card', 'fee_payable', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(shownIds()).toEqual([])
    expect(within(movementList()).getByText('(no lines in the window)')).toBeInTheDocument()

    const before = server.callsTo('GET', '/history/events').length
    await user.click(screen.getByRole('button', { name: 'Older' }))
    await waitFor(() => expect(session.getState().logs.books).toHaveLength(2))
    expect(server.callsTo('GET', '/history/events')[before].query.getAll('event')).toEqual([
      'posting_entry_event',
      'settlement_resolution_event',
    ])
    expect(shownIds()).toEqual(['old_payable'])
    session.stop()
  })

  it('links a row with no ledger_ref by product only, and leaves a row that names nothing as plain text', async () => {
    const snapshot = makeSnapshot({
      ledgers: [
        { product_id: 'p_card', path: '[NoRef][p_card]', currency: 'USD', net_amount: usd('1.00'), posting_count: 1 },
        // On the wire an absent ref may be null.
        { product_id: 'p_card', ledger_ref: null as unknown as undefined, path: '[NullRef][p_card]', currency: 'USD', net_amount: usd('1.00'), posting_count: 1 },
        { ledger_ref: 'fee_payable', path: '[NoProduct]', currency: 'USD', net_amount: usd('2.00'), posting_count: 2 },
        { path: '[Nothing]', currency: 'USD', net_amount: usd('3.00'), posting_count: 3 },
      ],
    })
    const { session, user } = await startApp(snapshot)
    // The group with no product id has no heading link: there is no product
    // to filter by.
    const headings = within(ledgerRegion()).getAllByTestId('ledger-group-heading')
    expect(headings.map((h) => h.textContent)).toEqual(['(no product id)', 'p_card'])
    expect(within(headings[0]).queryByRole('button')).toBeNull()
    const nothing = within(ledgerRegion())
      .getAllByTestId('ledger-row')
      .find((el) => el.textContent?.includes('[Nothing]'))!
    expect(within(nothing).queryByRole('button')).toBeNull()
    expect([...nothing.querySelectorAll('[data-cell]')].map((c) => c.textContent)).toEqual(['[Nothing]', '', '3', '3.00 USD'])

    await user.click(rowLink('[NoRef][p_card]'))
    expect(filterValues()).toEqual(['p_card', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(shownIds()).toEqual(['post_a1', 'post_a2', 'inv_three'])

    // null counts as absent.
    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    await user.click(rowLink('[NullRef][p_card]'))
    expect(filterValues()).toEqual(['p_card', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])

    // A row that names a ledger and no product filters by the ledger alone.
    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    await user.click(rowLink('[NoProduct]'))
    expect(filterValues()).toEqual([SCOPE_ALL, 'fee_payable', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(shownIds()).toEqual(['post_a1', 'post_a2'])
    session.stop()
  })

  it('works by keyboard: Tab reaches the heading and the row, Enter opens the movements', async () => {
    const { session, user } = await startApp()
    ledgerRegion().focus()
    await user.tab()
    expect(headingLink('p_card')).toHaveFocus()
    await user.tab()
    expect(rowLink(CARD_PATH)).toHaveFocus()
    await user.keyboard('{Enter}')
    onMovements()
    expect(filterValues()).toEqual(['p_card', 'fee_payable', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(movementList()).toHaveFocus()
    // The arrow keys act on the list at once.
    await user.keyboard('{ArrowDown}')
    expect(detailPane().textContent).toContain('posting_id: post_a1')

    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    ledgerRegion().focus()
    await user.tab()
    await user.keyboard('{Enter}')
    expect(filterValues()).toEqual(['p_card', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(movementList()).toHaveFocus()
    session.stop()
  })

  it('keeps a focused row link under the operator when a new ledger sorts above it', async () => {
    const { session, es, user } = await start()
    await user.selectOptions(productSelect(), SCOPE_ALL)
    const link = rowLink(SCHEME_PATH)
    link.focus()
    const base = makeSnapshot()
    await emit(es, {
      event: 'state_snapshot',
      seq: 1,
      data: makeSnapshot({
        tick_id: 6,
        ledgers: [
          ...(base.ledgers ?? []),
          // Sorts before the focused row, in the same product and in another.
          { product_id: 'p_scheme', ledger_ref: 'inc_ref', path: INCOME_PATH, currency: 'USD', net_amount: usd('1.00'), posting_count: 1 },
          { product_id: 'p_card', ledger_ref: 'cash_ref', path: CASH_PATH, currency: 'USD', net_amount: usd('1.00'), posting_count: 1 },
        ],
      }),
    })
    expect(rowCells().map((cells) => cells[0])).toEqual([CASH_PATH, CARD_PATH, INCOME_PATH, SCHEME_PATH])
    // The same button, still focused: Enter opens the row the operator was on.
    expect(rowLink(SCHEME_PATH)).toBe(link)
    expect(link).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(session.getState().ui.scope[filterKey('books', 'ledger')]).toBe('fee_receivable')
    session.stop()
  })

  it('does not take focus when Movements is opened by its sub-tab, and keeps the links while no stream is live', async () => {
    const { session, user } = await startApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(movementList()).not.toHaveFocus()
    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))

    // A link is client-local: it stays available after Exit.
    await user.click(screen.getByRole('button', { name: 'Exit' }))
    expect(session.getState().conn).toBe('exited')
    expect(rowLink(CARD_PATH)).toBeEnabled()
    await user.click(rowLink(CARD_PATH))
    onMovements()
    expect(shownIds()).toEqual(['post_a1', 'post_a2'])
    // Older is a command and is disabled; the filters are not.
    expect(screen.getByRole('button', { name: 'Older' })).toBeDisabled()
    await user.selectOptions(filter('Ledger'), SCOPE_ALL)
    expect(shownIds()).toEqual(['post_a1', 'post_a2', 'inv_three'])
    session.stop()
  })

  it('moves focus to the ledger totals when a link lands on Ledgers', async () => {
    const { session, user } = await startApp()
    await user.click(screen.getByRole('tab', { name: /World$/ }))
    await act(async () => {
      session.openBooksLedgers('p_scheme')
      await settle(1)
    })
    expect(screen.getByRole('tab', { name: 'Ledgers' })).toHaveAttribute('aria-selected', 'true')
    expect(productSelect().value).toBe('p_scheme')
    expect(groupHeadings()).toEqual(['p_scheme'])
    expect(ledgerRegion()).toHaveFocus()

    // The request is spent: showing Ledgers again does not take focus.
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    expect(ledgerRegion()).not.toHaveFocus()
    session.stop()
  })
})

// ---- Detail-pane links on Movements (handoff 94 criterion 10; spec 60
// §In-app links, Detail panes)

describe('Books / Movements detail-pane links (handoff 94 criterion 10)', () => {
  beforeEach(() => MockEventSource.reset())

  const lineOf = (id: string) => {
    const line = within(movementList())
      .getAllByRole('option')
      .find((el) => el.textContent?.includes(`=${id} `))
    if (!line) throw new Error(`no movement line for ${id}`)
    return line
  }
  /** The id links of the pane. `Open in Flows`, the second action beside a
   *  party or product id (handoff 103), is not one of them. */
  const paneLinks = () =>
    within(detailPane())
      .queryAllByRole('button')
      .filter((el) => !el.hasAttribute('data-flow-link'))
      .map((el) => `${el.getAttribute('data-link-kind')}:${el.textContent}`)

  it('links the party, product and invoice ids of the selected line, and no other field', async () => {
    const { session, user } = await startApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(paneLinks()).toEqual([])

    // A settlement: both parties, the invoice and the product. The fee id,
    // the mode and the status are plain text.
    await user.click(lineOf('inv_three'))
    expect(paneLinks()).toEqual(['party:v_proc', 'party:v_scheme', 'invoice:inv_three', 'product:p_card'])
    // One `key: value` per line, as without links; a party or product id is
    // followed by `Open in Flows`, an invoice id is not (handoff 103).
    expect(detailPane().textContent).toContain('\n  creditor_agent_id: v_proc · Open in Flows\n')
    expect(detailPane().textContent).toContain('\n  invoice_id: inv_three\n')
    expect(detailPane().textContent).toContain('\n  fee_id: fee_kappa\n')

    // A posting names a product and no party.
    await user.click(lineOf('post_b1'))
    expect(paneLinks()).toEqual(['product:p_scheme'])
    session.stop()
  })

  it('a product link opens World / Agents on that product; an id the snapshot lacks stays on Movements and says so', async () => {
    const { session, user } = await startApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await user.click(lineOf('inv_three'))

    // No vendor of the snapshot has this id: the operator stays, with the
    // filters, the selection and the pane as they were.
    await user.click(within(detailPane()).getByRole('button', { name: 'v_proc' }))
    onMovements()
    expect(screen.getByTestId('link-notice')).toHaveTextContent('v_proc is not in the snapshot')
    expect(detailPane().textContent).toContain('invoice_id: inv_three')

    // By keyboard: Tab from the pane reaches its first link, then that id's
    // `Open in Flows`, then the next link; Enter follows it.
    detailPane().focus()
    await user.tab()
    expect(within(detailPane()).getByRole('button', { name: 'v_proc' })).toHaveFocus()
    await user.tab()
    expect(within(detailPane()).getByRole('button', { name: 'Open in Flows: v_proc' })).toHaveFocus()
    await user.tab()
    expect(within(detailPane()).getByRole('button', { name: 'v_scheme' })).toHaveFocus()
    await user.keyboard('{Enter}')
    const ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('agents')
    expect(ui.scope.worldAgent).toBe('v_scheme')
    expect(screen.queryByTestId('link-notice')).not.toBeInTheDocument()

    // The product link selects the product's vendor and the product.
    await user.click(screen.getByRole('tab', { name: /Books$/ }))
    await user.click(within(detailPane()).getByRole('button', { name: 'p_card' }))
    expect(session.getState().ui.section).toBe('world')
    expect(session.getState().ui.scope.worldAgent).toBe('v_issuer')
    expect(session.getState().ui.scope.worldProduct).toBe('p_card')
    // The Books filters and the stored selection are not touched by leaving.
    expect(session.getState().ui.selected.books).not.toBeNull()
    session.stop()
  })
})

// ---- Open in Flows (handoff 103 criterion 8; spec 60 §Open in Flows): Books
// / Ledgers offers the action for the product of a row, beside the row; the
// Movements detail pane offers it beside each party and product id.

describe('Books: Open in Flows (handoff 103 criterion 8)', () => {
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

  const rowOf = (path: string) => {
    const row = within(ledgerRegion())
      .getAllByTestId('ledger-row')
      .find((el) => el.querySelector('[data-cell="path"]')?.textContent === path)
    if (!row) throw new Error(`no ledger row for ${path}`)
    return row
  }
  /** The `Open in Flows` actions of a row: `visible text | accessible name`. */
  const flowActions = (row: HTMLElement) =>
    [...row.querySelectorAll<HTMLElement>('button[data-flow-link]')].map((el) => `${el.textContent} | ${el.getAttribute('aria-label')}`)
  const flowAction = (path: string) => {
    const actions = rowOf(path).querySelectorAll<HTMLElement>('button[data-flow-link]')
    expect(actions).toHaveLength(1)
    return actions[0]
  }

  it('offers the product of every row beside the row, and nothing on a row that names no product or on a heading', async () => {
    const snapshot = makeSnapshot()
    snapshot.ledgers = [
      ...(snapshot.ledgers ?? []),
      { product_id: 'p_card', ledger_ref: 'customer_funds', holder_id: 'pop_a', path: '[Funds][p_card][pop_a]', currency: 'USD', net_amount: usd('10.00'), posting_count: 1 },
      { ledger_ref: 'fee_payable', path: '[NoProduct]', currency: 'USD', net_amount: usd('2.00'), posting_count: 2 },
      { path: '[Nothing]', currency: 'USD', net_amount: usd('3.00'), posting_count: 3 },
    ]
    const { session } = await startApp(snapshot)
    expect(flowActions(rowOf(CARD_PATH))).toEqual(['Open in Flows | Open in Flows: p_card'])
    expect(flowActions(rowOf(SCHEME_PATH))).toEqual(['Open in Flows | Open in Flows: p_scheme'])
    // A ledger kept per holder: the product of the row, not its holder.
    expect(flowActions(rowOf('[Funds][p_card][pop_a]'))).toEqual(['Open in Flows | Open in Flows: p_card'])
    expect(flowActions(rowOf('[NoProduct]'))).toEqual([])
    expect(flowActions(rowOf('[Nothing]'))).toEqual([])
    for (const heading of within(ledgerRegion()).getAllByTestId('ledger-group-heading')) {
      expect(heading.querySelector('[data-flow-link]')).toBeNull()
    }
    // The action is a sibling of the line's button inside the list item, in
    // a cell of its own after the four ledger cells: no button in a button.
    for (const row of within(ledgerRegion()).getAllByTestId('ledger-row')) {
      expect(row.tagName).toBe('LI')
      for (const action of row.querySelectorAll('button[data-flow-link]')) {
        expect(action).toHaveAttribute('type', 'button')
        expect(action).toHaveClass('link')
        expect(action.parentElement).toHaveAttribute('data-flow-cell')
        expect(action.parentElement?.parentElement).toBe(row)
        expect(action.parentElement?.previousElementSibling).toBe(within(row).getByTitle(ROW_LINK_TITLE))
        expect(action.closest('button:not([data-flow-link])')).toBeNull()
      }
    }
    expect(ledgerRegion().querySelector('button button, a button, button a')).toBeNull()
    // The ledger cells read as before.
    expect(rowCells()).toContainEqual([CARD_PATH, 'fee_payable', '6', '42.10 USD'])
    session.stop()
  })

  it.each(['click', 'keyboard'] as const)('opens Flows on the product of a ledger row, and does not open Movements (%s)', async (how) => {
    const { server, session, user } = await startApp()
    const opened = vi.spyOn(session, 'openBooksMovements')
    const scope = session.getState().ui.scope
    const arrivals = watchFlows(session)
    const action = flowAction(SCHEME_PATH)
    if (how === 'click') await user.click(action)
    else {
      // Tab goes from the line to its action; Enter activates it.
      rowLink(SCHEME_PATH).focus()
      await user.tab()
      expect(action).toHaveFocus()
      await user.keyboard('{Enter}')
    }
    expectOnFlows(session, arrivals, { kind: 'product', id: 'p_scheme' })
    expect(opened).not.toHaveBeenCalled()
    expect(session.getState().ui.subtab.books).toBe('ledgers')
    // No Books filter was set or cleared, and the Ledgers scope stays.
    expect(session.getState().ui.scope).toEqual(scope)
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    session.stop()
  })

  it('leaves the line and the heading as they were: each still opens Movements', async () => {
    const { session, user } = await startApp()
    const arrivals = watchFlows(session)
    await user.click(rowLink(CARD_PATH))
    onMovements()
    expect(filterValues()).toEqual(['p_card', 'fee_payable', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    await user.click(headingLink('p_scheme'))
    onMovements()
    expect(filterValues()).toEqual(['p_scheme', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(arrivals).toEqual([])
    expect(session.getState().flows.focus).toBeNull()
    session.stop()
  })

  it('keeps the whole row the link to Movements: a click beside the action opens them once, and so does the line', async () => {
    // Spec 60 §In-app links, Books: the whole row is the link. The action
    // has a column of its own, so the rest of that column is the row still.
    const snapshot = makeSnapshot()
    snapshot.ledgers = [...(snapshot.ledgers ?? []), { path: '[Nothing]', currency: 'USD', net_amount: usd('3.00'), posting_count: 3 }]
    const { session, user } = await startApp(snapshot)
    const opened = vi.spyOn(session, 'openBooksMovements')
    const arrivals = watchFlows(session)

    // Beside the action, in its cell: the row, not the action.
    const cell = flowAction(SCHEME_PATH).parentElement as HTMLElement
    await user.click(cell)
    expect(opened).toHaveBeenCalledTimes(1)
    onMovements()
    expect(filterValues()).toEqual(['p_scheme', 'fee_receivable', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])
    expect(arrivals).toEqual([])

    // The line itself opens them once, not a second time through the row.
    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    opened.mockClear()
    await user.click(rowLink(CARD_PATH))
    expect(opened).toHaveBeenCalledTimes(1)
    onMovements()
    expect(filterValues()).toEqual(['p_card', 'fee_payable', SCOPE_ALL, SCOPE_ALL, SCOPE_ALL])

    // A row with nothing to filter Movements by is no link, wherever it is clicked.
    await user.click(screen.getByRole('tab', { name: 'Ledgers' }))
    opened.mockClear()
    await user.click(rowOf('[Nothing]'))
    expect(opened).not.toHaveBeenCalled()
    expect(screen.getByRole('tab', { name: 'Ledgers' })).toHaveAttribute('aria-selected', 'true')
    expect(rowOf('[Nothing]')).not.toHaveClass('cursor-pointer')
    expect(rowOf(CARD_PATH)).toHaveClass('cursor-pointer')
    expect(session.getState().flows.focus).toBeNull()
    session.stop()
  })

  it('orders Tab: the heading, then each line followed by its action', async () => {
    const { session, user } = await startApp()
    ledgerRegion().focus()
    const stops: (Element | null)[] = []
    for (let i = 0; i < 6; i++) {
      await user.tab()
      stops.push(document.activeElement)
    }
    expect(stops).toEqual([
      headingLink('p_card'),
      rowLink(CARD_PATH),
      flowAction(CARD_PATH),
      headingLink('p_scheme'),
      rowLink(SCHEME_PATH),
      flowAction(SCHEME_PATH),
    ])
    session.stop()
  })

  it('keeps a focused action under the operator when a new ledger sorts above it', async () => {
    const { session, es, user } = await startApp()
    const action = flowAction(SCHEME_PATH)
    action.focus()
    const base = makeSnapshot()
    await emit(es, {
      event: 'state_snapshot',
      seq: 40,
      data: makeSnapshot({
        tick_id: 6,
        ledgers: [
          ...(base.ledgers ?? []),
          { product_id: 'p_scheme', ledger_ref: 'inc_ref', path: INCOME_PATH, currency: 'USD', net_amount: usd('1.00'), posting_count: 1 },
          { product_id: 'p_card', ledger_ref: 'cash_ref', path: CASH_PATH, currency: 'USD', net_amount: usd('1.00'), posting_count: 1 },
        ],
      }),
    })
    expect(rowCells().map((cells) => cells[0])).toEqual([CASH_PATH, CARD_PATH, INCOME_PATH, SCHEME_PATH])
    expect(flowAction(SCHEME_PATH)).toBe(action)
    expect(action).toHaveFocus()
    const arrivals = watchFlows(session)
    await user.keyboard('{Enter}')
    expectOnFlows(session, arrivals, { kind: 'product', id: 'p_scheme' })
    session.stop()
  })

  it('a product the snapshot does not carry leaves the operator on Ledgers and says so', async () => {
    const snapshot = makeSnapshot()
    snapshot.ledgers = [
      ...(snapshot.ledgers ?? []),
      { product_id: 'p_gone', ledger_ref: 'old_ref', path: '[Old][p_gone]', currency: 'USD', net_amount: usd('1.00'), posting_count: 1 },
    ]
    const { session, user } = await startApp(snapshot)
    const opened = vi.spyOn(session, 'openBooksMovements')
    const before = session.getState().ui
    const arrivals = watchFlows(session)
    const action = flowAction('[Old][p_gone]')
    await user.click(action)
    expect(arrivals).toEqual([])
    expect(session.getState().ui).toEqual(before)
    expect(session.getState().flows.focus).toBeNull()
    expect(opened).not.toHaveBeenCalled()
    expect(screen.getByRole('tab', { name: 'Ledgers' })).toHaveAttribute('aria-selected', 'true')
    const notice = screen.getByRole('status', { name: 'Link notice' })
    expect(within(notice).getByTestId('link-notice')).toHaveTextContent(/^p_gone is not in the snapshot: no product has that id\.$/)
    expect(action).toHaveFocus()
    // By keyboard the same.
    await user.keyboard('{Enter}')
    expect(session.getState().ui).toEqual(before)
    expect(screen.getByTestId('link-notice')).toHaveTextContent('p_gone is not in the snapshot')
    session.stop()
  })

  it('a ledger kept on a Pop id opens the Pop, and one kept on the MAL id opens MAL', async () => {
    const snapshot = makeSnapshot()
    snapshot.ledgers = [
      { product_id: 'pop_a', ledger_ref: 'pop_ref', path: '[Pop][pop_a]', currency: 'USD', net_amount: usd('1.00'), posting_count: 1 },
      { product_id: 'MAL_X', ledger_ref: 'mal_ref', path: '[Mal][MAL_X]', currency: 'USD', net_amount: usd('1.00'), posting_count: 1 },
    ]
    const { session, user } = await startApp(snapshot)
    const arrivals = watchFlows(session)
    await user.click(flowAction('[Pop][pop_a]'))
    expectOnFlows(session, arrivals, { kind: 'pop', id: 'pop_a' })
    await user.click(screen.getByRole('tab', { name: /Books$/ }))
    arrivals.length = 0
    await user.click(flowAction('[Mal][MAL_X]'))
    expectOnFlows(session, arrivals, { kind: 'mal', id: 'MAL_X' })
    session.stop()
  })

  it('stays available while no stream is live', async () => {
    const { session, user } = await startApp()
    await user.click(screen.getByRole('button', { name: 'Exit' }))
    expect(session.getState().conn).toBe('exited')
    const action = flowAction(CARD_PATH)
    expect(action).toBeEnabled()
    expect(action).not.toHaveAttribute('aria-disabled')
    const arrivals = watchFlows(session)
    await user.click(action)
    expectOnFlows(session, arrivals, { kind: 'product', id: 'p_card' })
    session.stop()
  })

  it('on the default world every ledger row opens the product it is kept on', async () => {
    const world = defaultWorld()
    const { session, user } = await startApp(world.snapshot, [])
    const ledgers = world.snapshot.ledgers ?? []
    expect(ledgers.length).toBeGreaterThan(5)
    const products = Object.values(world.snapshot.vendors ?? {}).flatMap((vendor) => Object.keys(vendor.products ?? {}))
    const rows = () => within(ledgerRegion()).getAllByTestId('ledger-row')
    expect(rows()).toHaveLength(ledgers.length)
    for (let i = 0; i < ledgers.length; i++) {
      const row = rows()[i]
      const path = row.querySelector('[data-cell="path"]')?.textContent
      // Rows may share a path (one per holder): the row is found by position,
      // its product by the ledger of that path and holder.
      const holder = (row.querySelector('[data-field="holder_id"]')?.textContent ?? '').replace(' holder=', '')
      const ledger = ledgers.find((l) => l.path === path && String(l.holder_id ?? '') === holder)!
      const product = String(ledger.product_id)
      expect(products).toContain(product)
      const actions = row.querySelectorAll<HTMLElement>('button[data-flow-link]')
      expect(actions).toHaveLength(1)
      const arrivals = watchFlows(session)
      await user.click(actions[0])
      expectOnFlows(session, arrivals, { kind: 'product', id: product })
      await user.click(screen.getByRole('tab', { name: /Books$/ }))
    }
    session.stop()
  })

  // ---- the Movements detail pane

  const lineOf = (id: string) => {
    const line = within(movementList())
      .getAllByRole('option')
      .find((el) => el.textContent?.includes(`=${id} `))
    if (!line) throw new Error(`no movement line for ${id}`)
    return line
  }
  const paneAction = (field: string) => {
    const action = [...detailPane().querySelectorAll<HTMLElement>('button[data-flow-link]')].find((el) =>
      (el.closest('[data-flow-action]')!.parentElement!.textContent ?? '').startsWith(`\n  ${field}: `),
    )
    if (!action) throw new Error(`no Open in Flows beside ${field}`)
    return action
  }

  it('offers the action beside the party and product ids of the selected line, and none beside the invoice id', async () => {
    const { session, user } = await startApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    expect(detailPane().querySelector('[data-flow-link]')).toBeNull()
    await user.click(lineOf('inv_three'))
    const fields = [...detailPane().querySelectorAll<HTMLElement>('[data-flow-action]')].map(
      (el) => /^\n {2}([a-z_]+): /.exec(el.parentElement!.textContent ?? '')?.[1],
    )
    expect(fields).toEqual(['creditor_agent_id', 'debtor_agent_id', 'product_id'])
    const lines = (detailPane().textContent ?? '').split('\n')
    expect(lines).toContain('  debtor_agent_id: v_scheme · Open in Flows')
    expect(lines).toContain('  product_id: p_card · Open in Flows')
    expect(lines).toContain('  invoice_id: inv_three')
    session.stop()
  })

  it.each(['click', 'keyboard'] as const)('the action beside a product id and a party id of the pane opens Flows on that node (%s)', async (how) => {
    const { session, user } = await startApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await user.click(lineOf('inv_three'))
    const scope = session.getState().ui.scope
    const selected = session.getState().ui.selected.books
    const open = async (field: string) => {
      const action = paneAction(field)
      if (how === 'click') await user.click(action)
      else {
        const idLink = action.closest('[data-flow-action]')!.parentElement!.querySelector<HTMLElement>('button[data-link-kind]')!
        idLink.focus()
        await user.tab()
        expect(action).toHaveFocus()
        await user.keyboard('{Enter}')
      }
    }

    const arrivals = watchFlows(session)
    await open('product_id')
    expectOnFlows(session, arrivals, { kind: 'product', id: 'p_card' })
    // The Books filters and the selected line are as they were on return.
    expect(session.getState().ui.scope).toEqual(scope)
    expect(session.getState().ui.selected.books).toBe(selected)
    await user.click(screen.getByRole('tab', { name: /Books$/ }))
    onMovements()
    expect(detailPane().textContent).toContain('invoice_id: inv_three')

    arrivals.length = 0
    await open('debtor_agent_id')
    expectOnFlows(session, arrivals, { kind: 'vendor', id: 'v_scheme' })
    session.stop()
  })

  it('a party of the pane the snapshot does not carry stays on Movements and says so; the World link beside it is as before', async () => {
    const { session, user } = await startApp()
    await user.click(screen.getByRole('tab', { name: 'Movements' }))
    await user.click(lineOf('inv_three'))
    const before = session.getState().ui
    const arrivals = watchFlows(session)
    await user.click(paneAction('creditor_agent_id'))
    expect(arrivals).toEqual([])
    expect(session.getState().ui).toEqual(before)
    onMovements()
    expect(screen.getByTestId('link-notice')).toHaveTextContent(/^v_proc is not in the snapshot: no party has that id\.$/)
    expect(detailPane().textContent).toContain('invoice_id: inv_three')

    // The World link of the product still opens World / Agents on it.
    await user.click(within(detailPane()).getByRole('button', { name: 'p_card' }))
    expect(session.getState().ui).toMatchObject({ section: 'world', scope: { worldAgent: 'v_issuer', worldProduct: 'p_card' } })
    expect(arrivals).toEqual([])
    session.stop()
  })
})
