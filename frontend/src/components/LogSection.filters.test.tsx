// Handoff 94 criterion 7 for the shared windowed list (spec 60 §Web client
// filters and World layout, Filter rules; §Selected-row detail; §In-app
// links): a filter hides lines and holds them, applies to Older blocks, asks
// the server nothing, and a hidden selection shows as no selection. Ids are
// fixture data of an invented world.

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { filterKey } from '../filters'
import { SCOPE_ALL } from '../scope'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, rec, settle } from '../test/harness'
import type { FocusTarget, HistoryRecord, LogId } from '../types'
import { LogSection } from './LogSection'

const LABEL = 'Lines under test'

function renderLog(session: Session, log: LogId, focusTarget?: FocusTarget) {
  return render(
    <SessionContext.Provider value={session}>
      <LogSection log={log} label={LABEL} filterView={log} focusTarget={focusTarget} />
    </SessionContext.Provider>,
  )
}

const list = () => screen.getByRole('listbox', { name: LABEL })
const rows = () => within(list()).queryAllByRole('option')
const rowTexts = () => rows().map((row) => (row.textContent ?? '').replace(/^\d\d:\d\d:\d\d /, ''))
const pane = () => screen.getByTestId('detail-pane')
const selector = (name: string) => screen.getByRole('combobox', { name }) as HTMLSelectElement
const tickFrom = () => screen.getByLabelText('Tick from') as HTMLInputElement
const tickTo = () => screen.getByLabelText('Tick to') as HTMLInputElement
const textBox = () => screen.getByLabelText('Text') as HTMLInputElement
const clearButton = () => screen.getByRole('button', { name: 'Clear filters' })
const postingIds = () => rowTexts().map((text) => /id=(\S+)/.exec(text)?.[1] ?? /inv=(\S+)/.exec(text)?.[1])

/** Per tick `from..to`: a posting of each of two products and a settlement. */
function booksHistory(from: number, to: number): HistoryRecord[] {
  const out: HistoryRecord[] = []
  let seq = 1
  for (let tick = from; tick <= to; tick++) {
    out.push(
      rec(seq++, tick, 'posting_entry_event', {
        posting_id: `post_card_t${tick}`,
        product_id: 'p_card',
        source_ledger_ref: 'fee_payable',
        destination_ledger_ref: 'cash',
        status: 'posted',
      }),
    )
    out.push(
      rec(seq++, tick, 'posting_entry_event', {
        posting_id: `post_scheme_t${tick}`,
        product_id: 'p_scheme',
        source_ledger_ref: 'cash',
        destination_ledger_ref: 'fee_receivable',
        status: 'posted',
      }),
    )
    out.push(
      rec(seq++, tick, 'settlement_resolution_event', {
        invoice_id: `inv_t${tick}`,
        invoice_category: tick % 2 ? 'fee' : 'settlement_demand',
        creditor_agent_id: 'v_scheme',
        debtor_agent_id: 'v_issuer',
        final_status: 'paid',
      }),
    )
    out.push(rec(seq++, tick, 'tick_committed', {}))
  }
  return out
}

/** A world at tick 9 holding a window of 3 ticks (7..9), history from `from`. */
function booksServer(from = 1) {
  const records = booksHistory(from, 9)
  return createServer({ snapshot: makeSnapshot({ tick_id: 9, last_event_seq: records[records.length - 1].seq }), records })
}

describe('LogSection: the filter bar (spec 60 §Filter rules)', () => {
  beforeEach(() => MockEventSource.reset())

  it.each<[LogId, string]>([
    ['pipeline', 'Pipeline filters'],
    ['books', 'Books filters'],
    ['accounts', 'Accounts filters'],
    ['logs', 'Logs filters'],
  ])('%s: the bar sits above the list, after Older and Live', async (log, name) => {
    const { session } = await connect(createServer())
    renderLog(session, log)
    const bar = screen.getByRole('group', { name })
    const follows = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    expect(follows(screen.getByRole('button', { name: 'Live' }), bar)).toBe(true)
    expect(follows(bar, list())).toBe(true)
    expect(follows(list(), pane())).toBe(true)
    // The bar is not inside the list or the pane: no control is nested in another.
    expect(list().contains(bar)).toBe(false)
    expect(bar.querySelector('[role="listbox"], [role="region"]')).toBeNull()
    session.stop()
  })

  it('reaches Older, Live, each filter, the list and the detail pane by Tab, in that order', async () => {
    const user = userEvent.setup()
    const { session } = await connect(booksServer())
    renderLog(session, 'books')
    const walked: string[] = []
    for (let i = 0; i < 12; i++) {
      await user.tab()
      const el = document.activeElement as HTMLElement
      walked.push(el.getAttribute('aria-label') ?? el.textContent ?? '')
    }
    // Clear filters is disabled until a filter is set, so Tab passes it.
    expect(walked).toEqual([
      'Older',
      'Live',
      'Product',
      'Ledger',
      'Counterparty',
      'Category',
      'Status',
      'Tick from',
      'Tick to',
      'Text',
      LABEL,
      'Books detail',
    ])
    session.stop()
  })
})

describe('LogSection: a filter hides lines and holds them (criterion 7)', () => {
  beforeEach(() => MockEventSource.reset())

  it('hides the lines that do not match, at once, and keeps every line in the session', async () => {
    const user = userEvent.setup()
    const { session } = await connect(booksServer())
    renderLog(session, 'books')
    await waitFor(() => expect(rows()).toHaveLength(9))
    const held = session.getState().logs.books
    expect(screen.queryByTestId('filter-note-books')).not.toBeInTheDocument()

    await user.selectOptions(selector('Product'), 'p_card')
    // No wait: a filter change refreshes the list at once.
    expect(postingIds()).toEqual(['post_card_t7', 'post_card_t8', 'post_card_t9'])
    expect(session.getState().logs.books).toEqual(held)
    expect(session.getState().logs.books).toHaveLength(9)
    expect(screen.getByTestId('filter-note-books')).toHaveTextContent(
      'Filters show 3 of 9 held lines. Totals are not affected.',
    )

    await user.selectOptions(selector('Product'), SCOPE_ALL)
    expect(rows()).toHaveLength(9)
    expect(screen.queryByTestId('filter-note-books')).not.toBeInTheDocument()
    session.stop()
  })

  it('leaves the snapshot, and so every ledger and container total, as it was', async () => {
    const user = userEvent.setup()
    const { session } = await connect(booksServer())
    renderLog(session, 'books')
    await waitFor(() => expect(rows()).toHaveLength(9))
    const before = session.getState()

    await user.selectOptions(selector('Category'), 'posting')
    await user.type(tickFrom(), '8')
    await user.type(textBox(), 'scheme')
    expect(postingIds()).toEqual(['post_scheme_t8', 'post_scheme_t9'])
    const after = session.getState()
    expect(after.snapshot).toBe(before.snapshot)
    expect(after.snapshot?.ledgers).toEqual(makeSnapshot().ledgers)
    expect(after.snapshot?.containers).toEqual(makeSnapshot().containers)
    // The held lists are the same arrays: nothing was dropped or rebuilt.
    for (const log of ['pipeline', 'books', 'accounts', 'logs'] as const) expect(after.logs[log]).toBe(before.logs[log])
    expect(after.older).toBe(before.older)
    session.stop()
  })

  it('combines the selectors, the tick range and the text; Clear filters restores the full held list', async () => {
    const user = userEvent.setup()
    const { session } = await connect(booksServer())
    renderLog(session, 'books')
    await waitFor(() => expect(rows()).toHaveLength(9))
    const all = rowTexts()

    await user.selectOptions(selector('Ledger'), 'cash')
    expect(rows()).toHaveLength(6)
    await user.selectOptions(selector('Product'), 'p_scheme')
    expect(postingIds()).toEqual(['post_scheme_t7', 'post_scheme_t8', 'post_scheme_t9'])
    await user.type(tickTo(), '8')
    expect(postingIds()).toEqual(['post_scheme_t7', 'post_scheme_t8'])
    await user.type(textBox(), 'T8')
    expect(postingIds()).toEqual(['post_scheme_t8'])
    // A settlement carries no ledger ref: it stays hidden while ledger is set.
    await user.selectOptions(selector('Category'), 'fee')
    expect(rows()).toHaveLength(0)
    expect(list()).toHaveTextContent('(no held line matches the filters)')
    expect(screen.getByTestId('filter-note-books')).toHaveTextContent('Filters show 0 of 9 held lines.')

    await user.click(clearButton())
    expect(rowTexts()).toEqual(all)
    expect(clearButton()).toBeDisabled()
    session.stop()
  })

  it('holds a live line the filter hides, and shows one that matches', async () => {
    const user = userEvent.setup()
    const { session, es } = await connect(createServer())
    renderLog(session, 'accounts')
    es.emit({ event: 'value_transfer_event', data: { tick_id: 5, transfer_id: 'xfer-1', status: 'executed' }, seq: 1 })
    await waitFor(() => expect(rows()).toHaveLength(1))
    await user.selectOptions(selector('Status'), 'executed')

    es.emit({ event: 'value_transfer_event', data: { tick_id: 5, transfer_id: 'xfer-2', status: 'failed', reason_code: 'insufficient_funds' }, seq: 2 })
    es.emit({ event: 'value_transfer_event', data: { tick_id: 5, transfer_id: 'xfer-3', status: 'executed' }, seq: 3 })
    await waitFor(() => expect(session.getState().logs.accounts).toHaveLength(3))
    await waitFor(() => expect(rows()).toHaveLength(2))
    expect(rowTexts().map((text) => /id=(\S+)/.exec(text)?.[1])).toEqual(['xfer-1', 'xfer-3'])
    // The new status is offered once a held line carries it.
    expect([...selector('Status').options].map((o) => o.value)).toEqual([SCOPE_ALL, 'executed', 'failed'])
    expect(screen.getByTestId('filter-note-accounts')).toHaveTextContent('Filters show 2 of 3 held lines.')
    session.stop()
  })

  it('names an empty list by what is true: nothing held, or nothing that matches', async () => {
    const user = userEvent.setup()
    const { session, es } = await connect(createServer())
    renderLog(session, 'accounts')
    expect(list()).toHaveTextContent('(no lines in the window)')

    // A filter on a list that holds nothing: still nothing is held.
    await user.type(textBox(), 'xfer-9')
    expect(list()).toHaveTextContent('(no lines in the window)')
    expect(screen.getByTestId('filter-note-accounts')).toHaveTextContent('Filters show 0 of 0 held lines.')

    es.emit({ event: 'value_transfer_event', data: { tick_id: 5, transfer_id: 'xfer-1', status: 'executed' }, seq: 1 })
    await waitFor(() => expect(session.getState().logs.accounts).toHaveLength(1))
    await waitFor(() => expect(list()).toHaveTextContent('(no held line matches the filters)'))
    expect(rows()).toHaveLength(0)

    await user.clear(textBox())
    expect(rows()).toHaveLength(1)
    session.stop()
  })

  it('moves the selection with the arrow keys over the shown lines only', async () => {
    const user = userEvent.setup()
    const { session } = await connect(booksServer())
    renderLog(session, 'books')
    await waitFor(() => expect(rows()).toHaveLength(9))
    await user.selectOptions(selector('Category'), 'fee')
    // Ticks 7 and 9 settle a fee; tick 8 a settlement demand.
    expect(postingIds()).toEqual(['inv_t7', 'inv_t9'])

    list().focus()
    await user.keyboard('{ArrowDown}')
    expect(pane()).toHaveTextContent('invoice_id: inv_t7')
    await user.keyboard('{ArrowDown}')
    expect(pane()).toHaveTextContent('invoice_id: inv_t9')
    await user.keyboard('{ArrowDown}')
    expect(pane()).toHaveTextContent('invoice_id: inv_t9')
    await user.keyboard('{Home}')
    expect(pane()).toHaveTextContent('invoice_id: inv_t7')
    session.stop()
  })
})

describe('LogSection: filters and the server (spec 60 §Filter rules)', () => {
  beforeEach(() => MockEventSource.reset())

  it('issues no request when a filter changes', async () => {
    const user = userEvent.setup()
    const server = booksServer()
    const { session } = await connect(server)
    renderLog(session, 'books')
    await waitFor(() => expect(rows()).toHaveLength(9))
    const before = server.calls.length

    await user.selectOptions(selector('Product'), 'p_card')
    await user.selectOptions(selector('Ledger'), 'fee_payable')
    await user.selectOptions(selector('Counterparty'), 'v_issuer')
    await user.selectOptions(selector('Category'), 'posting')
    await user.selectOptions(selector('Status'), 'paid')
    await user.type(tickFrom(), '7')
    await user.type(tickTo(), '9')
    await user.type(textBox(), 'post')
    await user.click(clearButton())
    await settle()
    expect(server.calls).toHaveLength(before)
    session.stop()
  })

  it('applies the filters to an Older block, and Older asks for the event names of the section alone', async () => {
    const user = userEvent.setup()
    const server = booksServer()
    const { session } = await connect(server)
    renderLog(session, 'books')
    await waitFor(() => expect(rows()).toHaveLength(9))
    await user.selectOptions(selector('Product'), 'p_card')
    await user.type(textBox(), 'post_card')
    expect(postingIds()).toEqual(['post_card_t7', 'post_card_t8', 'post_card_t9'])
    const before = server.calls.length

    await user.click(screen.getByRole('button', { name: 'Older' }))
    await waitFor(() => expect(session.getState().logs.books).toHaveLength(18))
    // The fetched block is held whole and shown through the same filters.
    await waitFor(() => expect(postingIds()).toEqual(['post_card_t4', 'post_card_t5', 'post_card_t6', 'post_card_t7', 'post_card_t8', 'post_card_t9']))
    expect(screen.getByTestId('filter-note-books')).toHaveTextContent('Filters show 6 of 18 held lines.')

    // One request, for the two Books event names and the tick range: no
    // filter value is sent.
    const fetches = server.calls.slice(before)
    expect(fetches).toHaveLength(1)
    expect(fetches[0].path).toBe('/history/events')
    expect(fetches[0].query.getAll('event')).toEqual(['posting_entry_event', 'settlement_resolution_event'])
    expect([...new Set(fetches[0].query.keys())].sort()).toEqual(['event', 'from_tick', 'limit', 'to_tick'])
    expect(fetches[0].query.get('from_tick')).toBe('4')
    expect(fetches[0].query.get('to_tick')).toBe('6')

    // A filter that names only the fetched block.
    await user.type(tickTo(), '5')
    expect(postingIds()).toEqual(['post_card_t4', 'post_card_t5'])

    // Live drops the block; the filters stay.
    await user.click(screen.getByRole('button', { name: 'Live' }))
    await waitFor(() => expect(session.getState().logs.books).toHaveLength(9))
    expect(rows()).toHaveLength(0)
    expect(selector('Product').value).toBe('p_card')
    expect(tickTo().value).toBe('5')
    session.stop()
  })

  it('shows a filter value no held line carries; the list is empty and Older still fetches', async () => {
    const user = userEvent.setup()
    const server = booksServer()
    const { session } = await connect(server)
    session.openBooksMovements({ product: 'p_not_held', ledger: 'fee_payable' })
    renderLog(session, 'books')
    await waitFor(() => expect(session.getState().logs.books).toHaveLength(9))
    expect(selector('Product').value).toBe('p_not_held')
    expect(selector('Ledger').value).toBe('fee_payable')
    expect(rows()).toHaveLength(0)
    expect(list()).toHaveTextContent('(no held line matches the filters)')

    const older = screen.getByRole('button', { name: 'Older' })
    expect(older).toBeEnabled()
    const before = server.calls.length
    await user.click(older)
    await waitFor(() => expect(session.getState().logs.books).toHaveLength(18))
    expect(server.calls[before].query.getAll('event')).toEqual(['posting_entry_event', 'settlement_resolution_event'])
    expect(rows()).toHaveLength(0)
    session.stop()
  })

  it('keeps the filters usable after Exit, while Older is disabled', async () => {
    const user = userEvent.setup()
    const { session } = await connect(booksServer())
    renderLog(session, 'books')
    await waitFor(() => expect(rows()).toHaveLength(9))
    session.exit()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Older' })).toBeDisabled())

    await user.selectOptions(selector('Category'), 'settlement_demand')
    expect(postingIds()).toEqual(['inv_t8'])
    await user.click(clearButton())
    expect(rows()).toHaveLength(9)
    session.stop()
  })
})

describe('LogSection: a selection the filter hides (spec 60 §Selected-row detail)', () => {
  beforeEach(() => MockEventSource.reset())

  it('shows no selection while the selected line is hidden, and the stored selection returns with the line', async () => {
    const user = userEvent.setup()
    const { session } = await connect(booksServer())
    renderLog(session, 'books')
    await waitFor(() => expect(rows()).toHaveLength(9))
    await user.click(rows().find((row) => row.textContent?.includes('post_card_t8')) as HTMLElement)
    const selected = session.getState().ui.selected.books
    expect(selected).not.toBeNull()
    expect(pane()).toHaveTextContent('posting_id: post_card_t8')

    // Hidden by a selector.
    await user.selectOptions(selector('Product'), 'p_scheme')
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    expect(rows().some((row) => row.getAttribute('aria-selected') === 'true')).toBe(false)
    expect(list()).not.toHaveAttribute('aria-activedescendant')
    expect(session.getState().ui.selected.books).toBe(selected)

    // Shown again.
    await user.selectOptions(selector('Product'), SCOPE_ALL)
    expect(pane()).toHaveTextContent('posting_id: post_card_t8')
    expect(rows().filter((row) => row.getAttribute('aria-selected') === 'true')).toHaveLength(1)

    // Hidden by the tick range, back by Clear filters.
    await user.type(tickFrom(), '9')
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    await user.click(clearButton())
    expect(pane()).toHaveTextContent('posting_id: post_card_t8')

    // Hidden by the text box; a filter that shows the line keeps it selected.
    await user.type(textBox(), 'inv_')
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    await user.clear(textBox())
    await user.type(textBox(), 'card_t8')
    expect(rows()).toHaveLength(1)
    expect(rows()[0]).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('posting_id: post_card_t8')
    session.stop()
  })

  it('clears for real when the window drops the hidden line', async () => {
    const user = userEvent.setup()
    const { session, es } = await connect(booksServer())
    renderLog(session, 'books')
    await waitFor(() => expect(rows()).toHaveLength(9))
    await user.click(rows().find((row) => row.textContent?.includes('post_card_t7')) as HTMLElement)
    await user.selectOptions(selector('Product'), 'p_scheme')
    expect(session.getState().ui.selected.books).not.toBeNull()

    // Tick 10 commits: the window of 3 ticks drops tick 7.
    es.emit({ event: 'tick_committed', data: { tick_id: 10 }, seq: 1000 })
    await waitFor(() => expect(session.getState().ui.selected.books).toBeNull())
    await user.click(clearButton())
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    session.stop()
  })

  it('selecting a shown line while another is hidden replaces the stored selection', async () => {
    const user = userEvent.setup()
    const { session } = await connect(booksServer())
    renderLog(session, 'books')
    await waitFor(() => expect(rows()).toHaveLength(9))
    await user.click(rows().find((row) => row.textContent?.includes('post_card_t8')) as HTMLElement)
    await user.selectOptions(selector('Product'), 'p_scheme')
    await user.click(rows()[0])
    expect(pane()).toHaveTextContent('posting_id: post_scheme_t7')
    await user.click(clearButton())
    expect(pane()).toHaveTextContent('posting_id: post_scheme_t7')
    expect(rows().filter((row) => row.getAttribute('aria-selected') === 'true')).toHaveLength(1)
    session.stop()
  })
})

describe('LogSection: the focus request of an in-app link (spec 60 §In-app links)', () => {
  beforeEach(() => MockEventSource.reset())

  it('moves keyboard focus to the list when a link lands on its target, once', async () => {
    const { session } = await connect(booksServer())
    session.openBooksMovements({ product: 'p_card' })
    const view = renderLog(session, 'books', 'books-movements')
    expect(list()).toHaveFocus()
    expect(session.getState().ui.scope[filterKey('books', 'product')]).toBe('p_card')

    // The request is spent: a later render does not take focus back.
    list().blur()
    session.setFilter('books', 'text', 'post')
    await settle(2)
    expect(list()).not.toHaveFocus()
    view.unmount()
    renderLog(session, 'books', 'books-movements')
    expect(list()).not.toHaveFocus()
    session.stop()
  })

  it('takes a request made while the list is already on the page', async () => {
    const { session } = await connect(booksServer())
    renderLog(session, 'pipeline', 'pipeline')
    expect(list()).not.toHaveFocus()
    session.openPipelineForProduct('p_card')
    await waitFor(() => expect(list()).toHaveFocus())
    expect(screen.getByRole('combobox', { name: 'Product' })).toHaveValue('p_card')
    session.stop()
  })

  it('leaves a request for another target alone, and takes none without a target', async () => {
    const { session } = await connect(booksServer())
    session.openAccountsMovements({ product: 'p_card' })
    const view = renderLog(session, 'books', 'books-movements')
    expect(list()).not.toHaveFocus()
    view.unmount()
    // A list with no target (Logs) never takes a request.
    const logs = renderLog(session, 'logs')
    expect(list()).not.toHaveFocus()
    logs.unmount()
    // The request is still there for its own list.
    renderLog(session, 'accounts', 'accounts-movements')
    expect(list()).toHaveFocus()
    session.stop()
  })
})

describe('LogSection: following the end of a filtered list', () => {
  beforeEach(() => MockEventSource.reset())

  const ROW = 16
  const VIEW = 160

  /** jsdom has no layout: rows of `ROW` px in a view of `VIEW` px. */
  function withLayout() {
    let top = 0
    const height = (el: Element) => el.querySelectorAll('[role="option"]').length * ROW
    const proto = HTMLElement.prototype
    const isList = (el: HTMLElement) => el.getAttribute('role') === 'listbox'
    vi.spyOn(proto, 'scrollHeight', 'get').mockImplementation(function (this: HTMLElement) {
      return isList(this) ? height(this) : 0
    })
    vi.spyOn(proto, 'clientHeight', 'get').mockImplementation(function (this: HTMLElement) {
      return isList(this) ? VIEW : 0
    })
    vi.spyOn(proto, 'scrollTop', 'get').mockImplementation(function (this: HTMLElement) {
      return isList(this) ? top : 0
    })
    vi.spyOn(proto, 'scrollTop', 'set').mockImplementation(function (this: HTMLElement, value: number) {
      if (isList(this)) top = Math.max(0, Math.min(value, height(this) - VIEW))
    })
    return { top: () => top, end: () => Math.max(0, height(list()) - VIEW) }
  }

  const transfer = (n: number, status: string) => ({
    event: 'value_transfer_event',
    data: { tick_id: 5, transfer_id: `xfer-${n}`, status },
    seq: n,
  })

  it('follows the newest shown line, and a hidden line moves nothing', async () => {
    const user = userEvent.setup()
    const layout = withLayout()
    const { session, es } = await connect(createServer())
    renderLog(session, 'accounts')
    for (let n = 1; n <= 60; n++) es.emit(transfer(n, n % 2 ? 'executed' : 'failed'))
    await waitFor(() => expect(rows()).toHaveLength(60))
    expect(layout.top()).toBe(layout.end())

    await user.selectOptions(selector('Status'), 'executed')
    expect(rows()).toHaveLength(30)
    expect(layout.top()).toBe(layout.end())
    const filteredEnd = layout.end()

    // A line the filter hides: the list and the view stay as they are.
    es.emit(transfer(62, 'failed'))
    await waitFor(() => expect(session.getState().logs.accounts).toHaveLength(61))
    await settle(2)
    expect(rows()).toHaveLength(30)
    expect(layout.top()).toBe(filteredEnd)

    // A line the filter shows: the view follows it.
    es.emit(transfer(63, 'executed'))
    await waitFor(() => expect(rows()).toHaveLength(31))
    expect(layout.top()).toBe(filteredEnd + ROW)
    session.stop()
  })

  it('does not pull a view the operator scrolled away back to the end when lines arrive', async () => {
    const user = userEvent.setup()
    const layout = withLayout()
    const { session, es } = await connect(createServer())
    renderLog(session, 'accounts')
    for (let n = 1; n <= 60; n++) es.emit(transfer(n, n % 2 ? 'executed' : 'failed'))
    await waitFor(() => expect(rows()).toHaveLength(60))
    await user.selectOptions(selector('Status'), 'executed')

    list().scrollTop = 48
    fireEvent.scroll(list())
    es.emit(transfer(61, 'executed'))
    es.emit(transfer(62, 'failed'))
    await waitFor(() => expect(rows()).toHaveLength(31))
    expect(layout.top()).toBe(48)
    session.stop()
  })
})
