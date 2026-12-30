// Handoff 94 criteria 3, 6 and 7 for the shared filter bar (spec 60 §Web
// client filters and World layout, Filter rules): the controls of a view, in
// order; values kept in the session; options from the held rows and the
// snapshot; the tick boxes; Clear filters; and bounded work on a full list.
// Ids are fixture data of an invented world.

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { filterKey, filterOptionsFor, heldFilterValues } from '../filters'
import type { FilterRow, FilterView } from '../filters'
import { SCOPE_ALL } from '../scope'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, newSession, settle } from '../test/harness'
import { FilterBar } from './FilterBar'

// The real engine, counted: the bar must not walk the held rows again, or
// rebuild a selector, for a key typed in the text box.
vi.mock('../filters', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../filters')>()
  return {
    ...actual,
    heldFilterValues: vi.fn(actual.heldFilterValues),
    filterOptionsFor: vi.fn(actual.filterOptionsFor),
  }
})

const ROWS: FilterRow[] = [
  {
    event: 'transaction_intent_event',
    text: 'intent[original] T4',
    data: { tick_id: 4, product_id: 'p_scheme', root_kind: 'Spend', message_kind: 'authorization', root_intent_id: 'root-4-a', pop_id: 'pop_a' },
  },
  {
    event: 'transaction_intent_event',
    text: 'intent[routed/executed] T5',
    data: {
      tick_id: 5,
      product_id: 'p_scheme',
      destination_product_id: 'p_card',
      root_kind: 'Return',
      message_kind: 'clearing',
      root_intent_id: 'root-5-b',
      status: 'executed',
      instrument_vendor_id: 'v_issuer',
    },
  },
  { event: 'fee_accrual_event', text: 'fee T5', data: { tick_id: 5, product_id: 'p_zeta', fee_id: 'fee_scheme', status: 'accrued' } },
]

function renderBar(session: Session, view: FilterView = 'pipeline', rows: readonly FilterRow[] = ROWS, omit?: readonly string[]) {
  return render(
    <SessionContext.Provider value={session}>
      <FilterBar view={view} rows={rows} label="Probe filters" omit={omit} />
    </SessionContext.Provider>,
  )
}

const bar = () => screen.getByRole('group', { name: 'Probe filters' })
const selector = (name: string) => within(bar()).getByRole('combobox', { name }) as HTMLSelectElement
const optionsOf = (name: string) => [...selector(name).options].map((o) => o.value)
const tickFrom = () => within(bar()).getByLabelText('Tick from') as HTMLInputElement
const tickTo = () => within(bar()).getByLabelText('Tick to') as HTMLInputElement
const textBox = () => within(bar()).getByLabelText('Text') as HTMLInputElement
const clearButton = () => within(bar()).getByRole('button', { name: 'Clear filters' })
const stored = (session: Session, view: FilterView, key: string) => session.getState().ui.scope[filterKey(view, key)]

/** Controls of the bar in document order, by accessible name. */
const controlNames = () =>
  [...bar().querySelectorAll<HTMLElement>('select, input, button')].map((el) => el.getAttribute('aria-label') ?? el.textContent ?? '')

describe('FilterBar: the controls of a view (spec 60 §Filter rules)', () => {
  beforeEach(() => MockEventSource.reset())

  it.each<[FilterView, string[]]>([
    ['books', ['Product', 'Ledger', 'Counterparty', 'Category', 'Status']],
    ['accounts', ['Product', 'Container', 'Counterparty', 'Holder', 'Claim', 'Status']],
    ['pipeline', ['Product', 'Counterparty', 'Kind', 'Root kind', 'Message kind', 'Category', 'Status', 'Root intent']],
    ['logs', ['Event']],
    ['obligations', ['Category', 'Hold', 'Due']],
    ['messages', ['Severity', 'Agent', 'Show', 'Message type', 'Correlation']],
  ])('%s: its selectors, then tick from, tick to, the text box and Clear filters', (view, selectors) => {
    const session = newSession(createServer())
    renderBar(session, view, [])
    expect(controlNames()).toEqual([...selectors, 'Tick from', 'Tick to', 'Text', 'Clear filters'])
    // Every selector is a real select on its All value, the default.
    for (const name of selectors) {
      expect(selector(name).tagName).toBe('SELECT')
      expect(selector(name).value).toBe(SCOPE_ALL)
      expect(selector(name).options[0].value).toBe(SCOPE_ALL)
    }
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(clearButton()).toHaveAttribute('type', 'button')
  })

  it('wraps: the bar is a wrapping row, so no filter is cut off on a narrow page', () => {
    const session = newSession(createServer())
    renderBar(session)
    expect(bar().className.split(' ')).toEqual(expect.arrayContaining(['flex', 'flex-wrap']))
  })

  it('leaves out a selector the view renders itself', () => {
    const session = newSession(createServer())
    renderBar(session, 'messages', [], ['severity', 'agent', 'show'])
    expect(controlNames()).toEqual(['Message type', 'Correlation', 'Tick from', 'Tick to', 'Text', 'Clear filters'])
  })

  it('reaches every control by Tab, in order; the disabled Clear filters is skipped', async () => {
    const user = userEvent.setup()
    const session = newSession(createServer())
    renderBar(session, 'books', [])
    const walked: string[] = []
    for (let i = 0; i < 8; i++) {
      await user.tab()
      walked.push(document.activeElement?.getAttribute('aria-label') ?? '')
    }
    expect(walked).toEqual(['Product', 'Ledger', 'Counterparty', 'Category', 'Status', 'Tick from', 'Tick to', 'Text'])

    session.setFilter('books', 'text', 'x')
    await user.tab()
    expect(clearButton()).toHaveFocus()
  })
})

describe('FilterBar: options (criterion 7)', () => {
  beforeEach(() => MockEventSource.reset())

  it('builds the options from the held rows and the snapshot, sorted, All first', async () => {
    const { session } = await connect(createServer())
    renderBar(session)
    // Products: the two the snapshot carries and one only a held row names.
    expect(optionsOf('Product')).toEqual([SCOPE_ALL, 'p_card', 'p_scheme', 'p_zeta'])
    expect(optionsOf('Counterparty')).toEqual([SCOPE_ALL, 'pop_a', 'v_issuer'])
    expect(optionsOf('Root kind')).toEqual([SCOPE_ALL, 'Return', 'Spend'])
    expect(optionsOf('Message kind')).toEqual([SCOPE_ALL, 'authorization', 'clearing'])
    expect(optionsOf('Status')).toEqual([SCOPE_ALL, 'accrued', 'executed'])
    expect(optionsOf('Root intent')).toEqual([SCOPE_ALL, 'root-4-a', 'root-5-b'])
    // Fixed values are contract tokens, in the order of the spec.
    expect(optionsOf('Category')).toEqual([SCOPE_ALL, 'fee', 'settlement_demand'])
    expect([...selector('Kind').options].map((o) => o.textContent)).toEqual([
      'All',
      'transaction_intent_event',
      'fee_accrual_event',
      'invoice_transaction_event',
      'settlement_demand_event',
    ])
    session.stop()
  })

  it('offers no id before anything is held or read: nothing is written into the client', () => {
    const session = newSession(createServer())
    renderBar(session, 'accounts', [])
    for (const name of ['Product', 'Container', 'Counterparty', 'Holder', 'Claim', 'Status']) {
      expect(optionsOf(name)).toEqual([SCOPE_ALL])
    }
  })

  it('follows the held rows: a new row adds its values', async () => {
    const { session } = await connect(createServer())
    const view = renderBar(session)
    expect(optionsOf('Root intent')).not.toContain('root-6-c')
    const more = [...ROWS, { event: 'transaction_intent_event', text: 'intent T6', data: { tick_id: 6, root_intent_id: 'root-6-c' } }]
    view.rerender(
      <SessionContext.Provider value={session}>
        <FilterBar view="pipeline" rows={more} label="Probe filters" />
      </SessionContext.Provider>,
    )
    expect(optionsOf('Root intent')).toEqual([SCOPE_ALL, 'root-4-a', 'root-5-b', 'root-6-c'])
    session.stop()
  })

  it('shows a value a link set that no held row carries, and keeps it selected', async () => {
    const { session } = await connect(createServer())
    session.openPipelineForProduct('p_not_held')
    renderBar(session)
    expect(selector('Product').value).toBe('p_not_held')
    expect(optionsOf('Product')).toEqual([SCOPE_ALL, 'p_card', 'p_not_held', 'p_scheme', 'p_zeta'])
    expect(clearButton()).toBeEnabled()
    session.stop()
  })

  it('renders an option text literally', () => {
    const session = newSession(createServer())
    const hostile = '[A][<b>x</b>]<img src=x onerror=alert(1)>'
    const { container } = renderBar(session, 'books', [{ event: 'posting_entry_event', text: 'post', data: { source_ledger_ref: hostile } }])
    expect(optionsOf('Ledger')).toEqual([SCOPE_ALL, hostile])
    expect(selector('Ledger').options[1].textContent).toBe(hostile)
    expect(container.querySelector('b, img')).toBeNull()
  })
})

describe('FilterBar: values live in the session (spec 60 §Filter rules)', () => {
  beforeEach(() => MockEventSource.reset())

  it('stores a chosen value under the filter key and returns to All by removing it', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    renderBar(session)

    await user.selectOptions(selector('Product'), 'p_card')
    expect(stored(session, 'pipeline', 'product')).toBe('p_card')
    expect(selector('Product').value).toBe('p_card')
    await user.selectOptions(selector('Kind'), 'fee_accrual_event')
    expect(stored(session, 'pipeline', 'kind')).toBe('fee_accrual_event')

    await user.selectOptions(selector('Product'), SCOPE_ALL)
    expect(stored(session, 'pipeline', 'product')).toBeUndefined()
    expect(selector('Product').value).toBe(SCOPE_ALL)
    // The other filter is untouched.
    expect(selector('Kind').value).toBe('fee_accrual_event')
    session.stop()
  })

  it('stores the text as typed and the bounds as ticks', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    renderBar(session)

    await user.type(textBox(), 'Root-5')
    expect(stored(session, 'pipeline', 'text')).toBe('Root-5')
    expect(textBox().value).toBe('Root-5')
    await user.type(tickFrom(), '4')
    await user.type(tickTo(), '12')
    expect(stored(session, 'pipeline', 'tickFrom')).toBe('4')
    expect(stored(session, 'pipeline', 'tickTo')).toBe('12')
    expect(tickFrom().value).toBe('4')
    expect(tickTo().value).toBe('12')

    // Emptying a box removes that filter.
    await user.clear(textBox())
    await user.clear(tickFrom())
    expect(stored(session, 'pipeline', 'text')).toBeUndefined()
    expect(stored(session, 'pipeline', 'tickFrom')).toBeUndefined()
    expect(stored(session, 'pipeline', 'tickTo')).toBe('12')
    session.stop()
  })

  it('keeps the values of one view apart from another view', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    const first = renderBar(session, 'books', [])
    await user.type(textBox(), 'post-1')
    first.unmount()
    renderBar(session, 'accounts', [])
    expect(textBox().value).toBe('')
    expect(clearButton()).toBeDisabled()
    session.stop()
  })

  it('shows the stored values again when the bar is opened again', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    const first = renderBar(session)
    await user.selectOptions(selector('Root kind'), 'Spend')
    await user.type(textBox(), 'abc')
    await user.type(tickTo(), '9')
    first.unmount()

    renderBar(session)
    expect(selector('Root kind').value).toBe('Spend')
    expect(textBox().value).toBe('abc')
    expect(tickTo().value).toBe('9')
    session.stop()
  })

  it('issues no request for any filter change, and works while no stream is live', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connect(server)
    renderBar(session)
    session.exit()
    await settle()
    const before = server.calls.length

    for (const el of bar().querySelectorAll<HTMLInputElement | HTMLSelectElement>('select, input')) expect(el).toBeEnabled()
    await user.selectOptions(selector('Product'), 'p_card')
    await user.type(tickFrom(), '3')
    await user.type(textBox(), 'fee')
    expect(clearButton()).toBeEnabled()
    await user.click(clearButton())
    await settle()
    expect(stored(session, 'pipeline', 'product')).toBeUndefined()
    expect(server.calls).toHaveLength(before)
    session.stop()
  })
})

describe('FilterBar: tick boxes (spec 60 §Filter rules)', () => {
  beforeEach(() => MockEventSource.reset())

  it('are number boxes that start at tick 0 and step by one', () => {
    const session = newSession(createServer())
    renderBar(session)
    for (const box of [tickFrom(), tickTo()]) {
      expect(box).toHaveAttribute('type', 'number')
      expect(box).toHaveAttribute('min', '0')
      expect(box).toHaveAttribute('step', '1')
    }
  })

  it.each(['-3', '1.5', '2e1'])('refuses "%s": the bound stays what it was and the box shows it', async (raw) => {
    const { session } = await connect(createServer())
    renderBar(session)
    session.setFilter('pipeline', 'tickFrom', '7')
    await waitFor(() => expect(tickFrom().value).toBe('7'))

    // What a browser reports for a number box holding that text.
    const box = tickFrom()
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
    setValue?.call(box, raw)
    box.dispatchEvent(new Event('input', { bubbles: true }))
    await settle(2)
    expect(stored(session, 'pipeline', 'tickFrom')).toBe('7')
    expect(tickFrom().value).toBe('7')
    session.stop()
  })

  it('types digits only: a sign, a point and an exponent are not keys of a tick box', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    renderBar(session)
    const box = tickFrom()
    for (const key of ['-', '+', '.', ',', 'e', 'E', ' ']) expect(fireEvent.keyDown(box, { key }), key).toBe(false)
    // Digits, editing and navigation keys, and shortcuts are left to the box.
    for (const key of ['0', '7', 'Backspace', 'Delete', 'ArrowUp', 'ArrowLeft', 'Tab', 'Enter']) {
      expect(fireEvent.keyDown(box, { key }), key).toBe(true)
    }
    expect(fireEvent.keyDown(box, { key: 'a', ctrlKey: true })).toBe(true)
    expect(fireEvent.keyDown(box, { key: 'v', metaKey: true })).toBe(true)

    await user.type(box, '-1e2.5')
    expect(tickFrom().value).toBe('125')
    expect(stored(session, 'pipeline', 'tickFrom')).toBe('125')
    // The text box takes every key.
    expect(fireEvent.keyDown(textBox(), { key: '-' })).toBe(true)
    session.stop()
  })

  it('keeps the bound when the browser reports a text that is no number as an empty value', async () => {
    const { session } = await connect(createServer())
    renderBar(session)
    session.setFilter('pipeline', 'tickFrom', '7')
    await waitFor(() => expect(tickFrom().value).toBe('7'))

    // A real number box holding "7-" or "7e" reports value '' with badInput
    // set. A stray key must not remove the bound the list is filtered by.
    const box = tickFrom()
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
    Object.defineProperty(box, 'validity', { configurable: true, value: { badInput: true } })
    setValue?.call(box, '')
    box.dispatchEvent(new Event('input', { bubbles: true }))
    await settle(2)
    expect(stored(session, 'pipeline', 'tickFrom')).toBe('7')
    expect(tickFrom().value).toBe('7')

    // Emptying the box for real removes the bound.
    Object.defineProperty(box, 'validity', { configurable: true, value: { badInput: false } })
    setValue?.call(box, '')
    box.dispatchEvent(new Event('input', { bubbles: true }))
    await waitFor(() => expect(stored(session, 'pipeline', 'tickFrom')).toBeUndefined())
    expect(tickFrom().value).toBe('')
    session.stop()
  })

  it('shows no bound for a stored value that is not a tick', async () => {
    const { session } = await connect(createServer())
    session.setFilter('pipeline', 'tickTo', '-2')
    renderBar(session)
    expect(tickTo().value).toBe('')
    // Nothing is filtered, so there is nothing to clear.
    expect(clearButton()).toBeDisabled()
    session.stop()
  })
})

describe('FilterBar: Clear filters (spec 60 §Filter rules)', () => {
  beforeEach(() => MockEventSource.reset())

  it('is disabled while every filter is at its default', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    renderBar(session)
    expect(clearButton()).toBeDisabled()

    // Each kind of filter enables it, and undoing that filter disables it.
    await user.selectOptions(selector('Category'), 'fee')
    expect(clearButton()).toBeEnabled()
    await user.selectOptions(selector('Category'), SCOPE_ALL)
    expect(clearButton()).toBeDisabled()
    await user.type(tickTo(), '5')
    expect(clearButton()).toBeEnabled()
    await user.clear(tickTo())
    expect(clearButton()).toBeDisabled()
    await user.type(textBox(), 'x')
    expect(clearButton()).toBeEnabled()
    await user.clear(textBox())
    expect(clearButton()).toBeDisabled()
    session.stop()
  })

  it('restores every selector to All and empties the text box and both bounds', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    renderBar(session)
    await user.selectOptions(selector('Product'), 'p_card')
    await user.selectOptions(selector('Counterparty'), 'pop_a')
    await user.selectOptions(selector('Kind'), 'transaction_intent_event')
    await user.selectOptions(selector('Root kind'), 'Spend')
    await user.selectOptions(selector('Message kind'), 'clearing')
    await user.selectOptions(selector('Category'), 'settlement_demand')
    await user.selectOptions(selector('Status'), 'executed')
    await user.selectOptions(selector('Root intent'), 'root-4-a')
    await user.type(tickFrom(), '2')
    await user.type(tickTo(), '8')
    await user.type(textBox(), 'needle')
    // Another view's filter and a scope selector are not this view's filters.
    session.setFilter('books', 'product', 'p_card')
    session.setScope('booksProduct', 'p_scheme')

    await user.click(clearButton())
    for (const select of within(bar()).getAllByRole('combobox')) expect((select as HTMLSelectElement).value).toBe(SCOPE_ALL)
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(clearButton()).toBeDisabled()
    const scope = session.getState().ui.scope
    expect(Object.keys(scope).filter((key) => scope[key] !== undefined).sort()).toEqual(['booksProduct', filterKey('books', 'product')].sort())
    session.stop()
  })

  it('works from the keyboard and leaves focus in the bar', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    renderBar(session)
    await user.type(textBox(), 'needle')
    await user.tab()
    expect(clearButton()).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(textBox().value).toBe('')
    // The button disabled itself: focus is on the first filter, not lost to the page.
    expect(selector('Product')).toHaveFocus()
    session.stop()
  })
})

describe('FilterBar: bounded work on a full list (spec 60 §Display rules)', () => {
  beforeEach(() => MockEventSource.reset())

  const FULL: FilterRow[] = Array.from({ length: 2000 }, (_, i) => ({
    event: 'transaction_intent_event',
    text: `intent T${i % 7} root=root-${i}`,
    data: { tick_id: i % 7, product_id: `p_${i % 5}`, root_intent_id: `root-${String(i).padStart(4, '0')}`, status: 'executed' },
  }))

  it('lists one root-intent option per held line, sorted', async () => {
    const { session } = await connect(createServer())
    renderBar(session, 'pipeline', FULL)
    const roots = optionsOf('Root intent')
    expect(roots).toHaveLength(2001)
    expect(roots.slice(0, 3)).toEqual([SCOPE_ALL, 'root-0000', 'root-0001'])
    expect(roots[2000]).toBe('root-1999')
    session.stop()
  })

  it('does not walk the held rows or rebuild a selector for a key typed in a box', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    renderBar(session, 'pipeline', FULL)
    const firstOption = selector('Root intent').options[1]
    const walks = vi.mocked(heldFilterValues).mock.calls.length
    const builds = vi.mocked(filterOptionsFor).mock.calls.length

    await user.type(textBox(), 'root-19')
    await user.type(tickFrom(), '3')
    await user.type(tickTo(), '6')
    expect(textBox().value).toBe('root-19')
    expect(vi.mocked(heldFilterValues).mock.calls.length).toBe(walks)
    expect(vi.mocked(filterOptionsFor).mock.calls.length).toBe(builds)
    // The option elements are the ones that were there.
    expect(selector('Root intent').options[1]).toBe(firstOption)

    // A selector change rebuilds that selector alone and walks nothing.
    await user.selectOptions(selector('Status'), 'executed')
    expect(vi.mocked(heldFilterValues).mock.calls.length).toBe(walks)
    expect(vi.mocked(filterOptionsFor).mock.calls.length).toBe(builds + 1)
    expect(selector('Root intent').options[1]).toBe(firstOption)
    session.stop()
  })

  it('rebuilds only the selector a new line brings a new value to', async () => {
    const { session } = await connect(createServer())
    const view = renderBar(session, 'pipeline', FULL)
    const firstRoot = selector('Root intent').options[1]
    const builds = vi.mocked(filterOptionsFor).mock.calls.length

    // A line whose values are all held already: no selector is rebuilt.
    const same = [...FULL, { ...FULL[0] }]
    view.rerender(
      <SessionContext.Provider value={session}>
        <FilterBar view="pipeline" rows={same} label="Probe filters" />
      </SessionContext.Provider>,
    )
    expect(vi.mocked(filterOptionsFor).mock.calls.length).toBe(builds)
    expect(selector('Root intent').options[1]).toBe(firstRoot)

    // A line with a new status: the Status selector alone is rebuilt.
    const more = [...same, { event: 'transaction_intent_event', text: 'intent', data: { tick_id: 6, product_id: 'p_0', status: 'rejected' } }]
    view.rerender(
      <SessionContext.Provider value={session}>
        <FilterBar view="pipeline" rows={more} label="Probe filters" />
      </SessionContext.Provider>,
    )
    expect(optionsOf('Status')).toEqual([SCOPE_ALL, 'executed', 'rejected'])
    expect(vi.mocked(filterOptionsFor).mock.calls.length).toBe(builds + 1)
    expect(vi.mocked(filterOptionsFor).mock.calls[builds].slice(0, 2)).toEqual(['pipeline', 'status'])
    expect(selector('Root intent').options[1]).toBe(firstRoot)
    session.stop()
  })

  it('walks the held rows once when the list or the snapshot changes', async () => {
    const { session, es } = await connect(createServer())
    const view = renderBar(session, 'pipeline', FULL)
    const walks = vi.mocked(heldFilterValues).mock.calls.length

    view.rerender(
      <SessionContext.Provider value={session}>
        <FilterBar view="pipeline" rows={[...FULL]} label="Probe filters" />
      </SessionContext.Provider>,
    )
    expect(vi.mocked(heldFilterValues).mock.calls.length).toBe(walks + 1)

    // A stream event that changes neither the list nor the snapshot walks nothing.
    es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 1 })
    await settle()
    expect(vi.mocked(heldFilterValues).mock.calls.length).toBe(walks + 1)
    session.stop()
  })
})
