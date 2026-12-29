// Handoff 93 criteria 17 and 18 for the shell: the section switcher, the
// keys, keyboard reach, the order of the page and the web tokens (spec 60
// §Web client "Shell", §Sub-tabs; spec 12 §Keyboard and focus behavior;
// spec 62 §Web client tokens). Handoff 94: the three web World sub-tabs, the
// keys while a filter has focus, and the notice of a link that did not
// navigate (spec 60 §World / Agents on the web client, §In-app links).

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { ScopeSelect } from './components/ScopeSelect'
import { SubTabs } from './components/SubTabs'
import { fmtAmount, fmtCount } from './format'
import { SECTIONS, SUBTABS } from './nav'
import { MockEventSource, connect, createServer, makeSnapshot, settle } from './test/harness'
import type { MockServer } from './test/harness'
import type { SectionId } from './types'

const LABELS = ['World', 'Pipeline', 'Books', 'Accounts', 'Obligations', 'Messages', 'Logs']
const IDS: SectionId[] = ['world', 'pipeline', 'books', 'accounts', 'obligations', 'messages', 'logs']

async function openApp(server: MockServer = createServer()) {
  const { session, es } = await connect(server)
  const view = render(
    <>
      <App session={session} />
      {/* Stand-ins for a selector or a text field anywhere on the page. */}
      <select aria-label="probe select" defaultValue="1">
        <option value="1">1</option>
        <option value="2">2</option>
      </select>
      <input aria-label="probe input" />
      <textarea aria-label="probe textarea" />
    </>,
  )
  return { session, es, server, ...view }
}

const sectionTabs = () => within(screen.getByRole('tablist', { name: 'Sections' })).getAllByRole('tab')
const selectedSections = () =>
  sectionTabs()
    .filter((tab) => tab.getAttribute('aria-selected') === 'true')
    .map((tab) => tab.textContent)
const content = () => screen.getByRole('main', { name: 'Section content' })
const before = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)

/** Elements the Tab key stops at, in document order. */
function tabStops(root: ParentNode): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>('button, select, input, textarea, a[href], [tabindex]')].filter(
    (el) => !(el as HTMLButtonElement).disabled && el.tabIndex >= 0,
  )
}

/**
 * The sub-tab bar of the active section agrees with the session: one sub-tab
 * is selected and it is the stored one (spec 60 §Sub-tabs).
 */
function expectSubtabBarAgrees(section: keyof typeof SUBTABS, active: string) {
  const tabs = within(within(content()).getAllByRole('tablist')[0]).getAllByRole('tab')
  expect(tabs).toHaveLength(SUBTABS[section].length)
  const selected = tabs.filter((tab) => tab.getAttribute('aria-selected') === 'true')
  expect(selected).toHaveLength(1)
  expect(tabs.indexOf(selected[0])).toBe((SUBTABS[section] as readonly string[]).indexOf(active))
  expect(selected[0].textContent?.toLowerCase()).toBe(active)
}

describe('App shell: sections and keys (criterion 18)', () => {
  beforeEach(() => MockEventSource.reset())

  it('offers the seven sections in order, each with its key', async () => {
    const { session } = await openApp()
    expect(SECTIONS.map((s) => s.label)).toEqual(LABELS)
    expect(sectionTabs().map((tab) => tab.textContent)).toEqual(LABELS.map((label, i) => `${i + 1} ${label}`))
    expect(selectedSections()).toEqual(['1 World'])
    session.stop()
  })

  it('switches World, Pipeline, Books, Accounts, Obligations, Messages, Logs on keys 1–7', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    const seen = new Map<string, string>()

    // Backwards first, so key 1 is a real switch too.
    for (const index of [6, 5, 4, 3, 2, 1, 0]) {
      await user.keyboard(String(index + 1))
      await waitFor(() => expect(selectedSections()).toEqual([`${index + 1} ${LABELS[index]}`]))
      expect(session.getState().ui.section).toBe(IDS[index])
      seen.set(LABELS[index], content().innerHTML)
    }
    // Each key shows different content.
    expect(new Set(seen.values()).size).toBe(7)

    await user.keyboard('2')
    expect(await screen.findByRole('listbox', { name: 'Pipeline events' })).toBeInTheDocument()
    expect(screen.queryByRole('listbox', { name: 'Log lines' })).not.toBeInTheDocument()
    await user.keyboard('7')
    expect(await screen.findByRole('listbox', { name: 'Log lines' })).toBeInTheDocument()
    expect(screen.queryByRole('listbox', { name: 'Pipeline events' })).not.toBeInTheDocument()
    session.stop()
  })

  it('switches by a click on a section tab and by Enter on a focused one', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.click(screen.getByRole('tab', { name: /Accounts$/ }))
    await waitFor(() => expect(selectedSections()).toEqual(['4 Accounts']))

    screen.getByRole('tab', { name: /Messages$/ }).focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(selectedSections()).toEqual(['6 Messages']))
    session.stop()
  })

  it('ignores other keys, and digits pressed with Ctrl, Alt or Meta', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('8')
    await user.keyboard('9')
    await user.keyboard('0')
    await user.keyboard('a')
    await user.keyboard('{Control>}2{/Control}')
    await user.keyboard('{Alt>}3{/Alt}')
    await user.keyboard('{Meta>}4{/Meta}')
    await settle()
    expect(selectedSections()).toEqual(['1 World'])
    session.stop()
  })

  it('switches on a digit reported with Shift held, and not on the shifted symbol', async () => {
    // Criterion 18 "1-7 switch": on a layout that types the top-row digits
    // with Shift the browser reports the digit itself with `shiftKey` set.
    const { session } = await openApp()
    fireEvent.keyDown(window, { key: '5', shiftKey: true })
    await waitFor(() => expect(selectedSections()).toEqual(['5 Obligations']))
    expect(session.getState().ui.section).toBe('obligations')

    // Shift+1 on a layout where that types `!` is not a section key.
    const before = session.getState()
    for (const key of ['!', '@', '&', '*']) fireEvent.keyDown(window, { key, shiftKey: true })
    await settle()
    expect(session.getState()).toBe(before)
    expect(selectedSections()).toEqual(['5 Obligations'])

    // The key is taken, as an unshifted digit is.
    expect(fireEvent.keyDown(window, { key: '1', shiftKey: true })).toBe(false)
    await waitFor(() => expect(selectedSections()).toEqual(['1 World']))
    expect(fireEvent.keyDown(window, { key: '!', shiftKey: true })).toBe(true)
    // Shift with Ctrl, Alt or Meta is still a browser shortcut.
    fireEvent.keyDown(window, { key: '3', shiftKey: true, ctrlKey: true })
    fireEvent.keyDown(window, { key: '3', shiftKey: true, altKey: true })
    fireEvent.keyDown(window, { key: '3', shiftKey: true, metaKey: true })
    await settle()
    expect(selectedSections()).toEqual(['1 World'])
    session.stop()
  })

  it('survives a key event that carries no key, as browser autofill sends', async () => {
    const { session } = await openApp()
    const errors: Event[] = []
    const onError = (ev: Event) => {
      ev.preventDefault()
      errors.push(ev)
    }
    window.addEventListener('error', onError)
    try {
      document.body.dispatchEvent(new Event('keydown', { bubbles: true }))
    } finally {
      window.removeEventListener('error', onError)
    }
    expect(errors).toHaveLength(0)
    expect(selectedSections()).toEqual(['1 World'])
    session.stop()
  })

  it.each(['probe select', 'probe input', 'probe textarea'])('does not switch on a digit typed in the %s', async (name) => {
    const user = userEvent.setup()
    const { session } = await openApp()
    const field = screen.getByLabelText(name)
    field.focus()
    expect(field).toHaveFocus()

    await user.keyboard('3')
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    await settle()
    expect(selectedSections()).toEqual(['1 World'])
    expect(session.getState().ui.subtab.world).toBe('summary')

    // The same key outside the field switches.
    field.blur()
    await user.keyboard('3')
    await waitFor(() => expect(selectedSections()).toEqual(['3 Books']))
    session.stop()
  })

  it('switches on a digit while a button or a list has focus', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    screen.getByRole('button', { name: 'Pause' }).focus()
    await user.keyboard('2')
    await waitFor(() => expect(selectedSections()).toEqual(['2 Pipeline']))

    screen.getByRole('listbox', { name: 'Pipeline events' }).focus()
    await user.keyboard('7')
    await waitFor(() => expect(selectedSections()).toEqual(['7 Logs']))
    session.stop()
  })

  it('steps the sub-tabs of World, Books and Accounts with Shift+Right and Shift+Left', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    const subtab = () => session.getState().ui.subtab
    const right = '{Shift>}{ArrowRight}{/Shift}'
    const left = '{Shift>}{ArrowLeft}{/Shift}'

    expect(subtab()).toEqual({ world: 'summary', books: 'ledgers', accounts: 'balances' })
    // The web World sub-tabs are Summary, Agents, Pops (spec 60 §World /
    // Agents on the web client): there is no Controls sub-tab to step to.
    expect(SUBTABS.world).toEqual(['summary', 'agents', 'pops'])
    for (const expected of ['agents', 'pops']) {
      await user.keyboard(right)
      await waitFor(() => expect(subtab().world).toBe(expected))
      expectSubtabBarAgrees('world', expected)
    }
    await user.keyboard(left)
    await waitFor(() => expect(subtab().world).toBe('agents'))
    expectSubtabBarAgrees('world', 'agents')
    // Only the active section moved.
    expect(subtab().books).toBe('ledgers')
    expect(subtab().accounts).toBe('balances')

    await user.keyboard('3')
    await user.keyboard(right)
    await waitFor(() => expect(subtab().books).toBe('movements'))
    expectSubtabBarAgrees('books', 'movements')
    await user.keyboard(left)
    await waitFor(() => expect(subtab().books).toBe('ledgers'))
    expectSubtabBarAgrees('books', 'ledgers')

    await user.keyboard('4')
    await user.keyboard(right)
    await waitFor(() => expect(subtab().accounts).toBe('movements'))
    expectSubtabBarAgrees('accounts', 'movements')
    await user.keyboard(left)
    await waitFor(() => expect(subtab().accounts).toBe('balances'))

    // The sub-tab is kept for the session: returning shows the same one.
    await user.keyboard('1')
    await settle()
    expect(subtab().world).toBe('agents')
    expectSubtabBarAgrees('world', 'agents')
    session.stop()
  })

  it('does nothing on Shift+Arrow in a section without sub-tabs, or on an arrow without Shift', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    const initial = { world: 'summary', books: 'ledgers', accounts: 'balances' }

    await user.keyboard('{ArrowRight}')
    await user.keyboard('{ArrowLeft}')
    await settle()
    expect(session.getState().ui.subtab).toEqual(initial)

    for (const key of ['2', '5', '6', '7']) {
      await user.keyboard(key)
      await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
      await user.keyboard('{Shift>}{ArrowLeft}{/Shift}')
      await settle()
      expect(session.getState().ui.subtab).toEqual(initial)
      expect(session.getState().ui.section).toBe(IDS[Number(key) - 1])
    }
    session.stop()
  })

  it('keeps plain arrows in a focused list for its rows, never for sections or sub-tabs', async () => {
    const user = userEvent.setup()
    const { session, es } = await openApp()
    es.emit({ event: 'fee_accrual_event', data: { tick_id: 5, fee_id: 'fee_x' }, seq: 1 })
    await user.keyboard('2')
    const list = await screen.findByRole('listbox', { name: 'Pipeline events' })
    await waitFor(() => expect(within(list).getAllByRole('option')).toHaveLength(1))
    list.focus()
    await user.keyboard('{ArrowDown}')
    expect(within(list).getByRole('option')).toHaveAttribute('aria-selected', 'true')
    await user.keyboard('{ArrowRight}')
    await user.keyboard('{ArrowLeft}')
    await settle()
    expect(selectedSections()).toEqual(['2 Pipeline'])
    expect(session.getState().ui.subtab).toEqual({ world: 'summary', books: 'ledgers', accounts: 'balances' })
    session.stop()
  })

  it('lets Shift+Arrow through a focused list to the sub-tabs, and keeps the selection', async () => {
    const user = userEvent.setup()
    const { session, es } = await openApp()
    for (const n of [1, 2]) {
      es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: `post-${n}` }, seq: n })
    }
    await user.keyboard('3')
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    const list = await screen.findByRole('listbox', { name: 'Books movements' })
    await waitFor(() => expect(within(list).getAllByRole('option')).toHaveLength(2))
    list.focus()
    await user.keyboard('{ArrowDown}')
    const selected = session.getState().ui.selected.books
    expect(selected).not.toBeNull()

    // Shift+Arrow is not a row key: the list leaves it to the shell, and the
    // selection does not move.
    await user.keyboard('{Shift>}{ArrowLeft}{/Shift}')
    await waitFor(() => expect(session.getState().ui.subtab.books).toBe('ledgers'))
    expect(screen.queryByRole('listbox', { name: 'Books movements' })).not.toBeInTheDocument()
    expect(session.getState().ui.selected.books).toBe(selected)

    // Back on Movements the same row is still selected, with its detail.
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    const again = await screen.findByRole('listbox', { name: 'Books movements' })
    expect(within(again).getAllByRole('option')[0]).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('region', { name: 'Books detail' })).toHaveTextContent('posting_id: post-1')
    session.stop()
  })

  it('wraps the sub-tab step at either end, over the three World sub-tabs', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    const right = '{Shift>}{ArrowRight}{/Shift}'
    const left = '{Shift>}{ArrowLeft}{/Shift}'
    const world = () => session.getState().ui.subtab.world

    // Left from the first sub-tab lands on the last one, which is Pops.
    await user.keyboard(left)
    await waitFor(() => expect(world()).toBe('pops'))
    expectSubtabBarAgrees('world', 'pops')
    expect(within(within(content()).getAllByRole('tablist')[0]).getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
      'Summary',
      'Agents',
      'Pops',
    ])
    // Right from the last one lands on the first.
    await user.keyboard(right)
    await waitFor(() => expect(world()).toBe('summary'))

    // A full turn each way visits the three and returns.
    const seen: string[] = []
    for (let i = 0; i < 3; i++) {
      await user.keyboard(right)
      seen.push(world())
    }
    expect(seen).toEqual(['agents', 'pops', 'summary'])
    seen.length = 0
    for (let i = 0; i < 3; i++) {
      await user.keyboard(left)
      seen.push(world())
    }
    expect(seen).toEqual(['pops', 'agents', 'summary'])

    // Books and Accounts wrap over their two.
    await user.keyboard('3')
    await user.keyboard(left)
    await waitFor(() => expect(session.getState().ui.subtab.books).toBe('movements'))
    await user.keyboard(left)
    await waitFor(() => expect(session.getState().ui.subtab.books).toBe('ledgers'))
    session.stop()
  })

  it('names the keys in the footer, and when they are off', async () => {
    const { session } = await openApp()
    const footer = screen.getByRole('contentinfo')
    expect(footer).toHaveTextContent('1–7 sections')
    expect(footer).toHaveTextContent('Shift+←/→ sub-tabs')
    expect(footer).toHaveTextContent('Enter opens a focused link')
    expect(footer).toHaveTextContent('off while a selector or a filter box has focus')
    session.stop()
  })
})

// Handoff 94. Spec 60 §Web client, Shell: "Keys 1–7 switch them in that
// order. Those keys are ignored while a selector has focus." A filter box is
// a place to type, so it keeps its digits and its arrow keys.
describe('App shell: keys while a filter has focus (handoff 94)', () => {
  beforeEach(() => MockEventSource.reset())

  const filterBar = (name: string) => within(screen.getByRole('group', { name }))

  it.each(['Text', 'Tick from', 'Tick to'])('types a digit into the %s box of a filter bar instead of switching section', async (name) => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('2')
    const box = filterBar('Pipeline filters').getByLabelText(name) as HTMLInputElement
    await user.click(box)
    await user.keyboard('3')
    await user.keyboard('7')
    await settle()
    expect(session.getState().ui.section).toBe('pipeline')
    expect(selectedSections()).toEqual(['2 Pipeline'])
    expect(box.value).toBe('37')
    expect(box).toHaveFocus()

    // Outside the box the same key switches.
    box.blur()
    await user.keyboard('3')
    await waitFor(() => expect(selectedSections()).toEqual(['3 Books']))
    session.stop()
  })

  it('does not switch on a digit while a filter selector has focus', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('2')
    for (const select of filterBar('Pipeline filters').getAllByRole('combobox')) {
      select.focus()
      await user.keyboard('5')
      expect(session.getState().ui.section, select.getAttribute('aria-label') ?? '').toBe('pipeline')
    }
    session.stop()
  })

  it.each(['Text', 'Tick from', 'Tick to', 'Product'])(
    'leaves Shift+Left and Shift+Right to the %s control of a movements filter bar',
    async (name) => {
      const user = userEvent.setup()
      const { session } = await openApp()
      await user.keyboard('3')
      await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
      await waitFor(() => expect(session.getState().ui.subtab.books).toBe('movements'))
      const control = filterBar('Books filters').getByLabelText(name) as HTMLElement
      control.focus()

      await user.keyboard('{Shift>}{ArrowLeft}{/Shift}')
      await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
      await settle()
      // The sub-tab did not move, and the key was not taken from the control:
      // in a text box Shift+Arrow extends the selection.
      expect(session.getState().ui.subtab.books).toBe('movements')
      expect(fireEvent.keyDown(control, { key: 'ArrowLeft', shiftKey: true })).toBe(true)
      expect(fireEvent.keyDown(control, { key: 'ArrowRight', shiftKey: true })).toBe(true)
      expect(session.getState().ui.subtab.books).toBe('movements')
      expect(control).toHaveFocus()

      // From the list of the same sub-tab the keys step as before.
      screen.getByRole('listbox', { name: 'Books movements' }).focus()
      await user.keyboard('{Shift>}{ArrowLeft}{/Shift}')
      await waitFor(() => expect(session.getState().ui.subtab.books).toBe('ledgers'))
      session.stop()
    },
  )

  it('keeps plain arrows in a tick box for the box', async () => {
    const { session } = await openApp()
    await userEvent.setup().keyboard('2')
    const box = filterBar('Pipeline filters').getByLabelText('Tick from')
    box.focus()
    for (const key of ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End']) {
      expect(fireEvent.keyDown(box, { key }), key).toBe(true)
    }
    expect(session.getState().ui.section).toBe('pipeline')
    session.stop()
  })

  it('switches on a digit while a link or Clear filters has focus: they are buttons', async () => {
    const user = userEvent.setup()
    const { session, es } = await openApp()
    es.emit({ event: 'fee_accrual_event', data: { tick_id: 5, fee_id: 'fee_x', product_id: 'p_card' }, seq: 1 })
    await user.keyboard('2')
    const list = await screen.findByRole('listbox', { name: 'Pipeline events' })
    await user.click(await within(list).findByRole('option'))
    within(screen.getByRole('region', { name: 'Pipeline detail' })).getByRole('button', { name: 'p_card' }).focus()
    await user.keyboard('7')
    await waitFor(() => expect(selectedSections()).toEqual(['7 Logs']))

    await user.keyboard('2')
    session.setFilter('pipeline', 'text', 'fee')
    const clear = await screen.findByRole('button', { name: 'Clear filters' })
    await waitFor(() => expect(clear).toBeEnabled())
    clear.focus()
    await user.keyboard('3')
    await waitFor(() => expect(selectedSections()).toEqual(['3 Books']))
    session.stop()
  })
})

// Handoff 94. Spec 60 §In-app links: "An id that the snapshot does not carry
// leaves the operator where they are and says that the party or product is
// not in the snapshot."
describe('App shell: the link notice (handoff 94 criterion 10)', () => {
  beforeEach(() => MockEventSource.reset())

  const notice = () => screen.queryByRole('status', { name: 'Link notice' })

  it('shows nothing until a link fails', async () => {
    const { session } = await openApp()
    expect(notice()).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Dismiss' })).not.toBeInTheDocument()
    // A link that navigates says nothing.
    expect(session.openParty('v_issuer')).toBe(true)
    await settle()
    expect(notice()).not.toBeInTheDocument()
    session.stop()
  })

  it('says that the id is not in the snapshot, between the section tabs and the section, and stays put', async () => {
    const { session } = await openApp()
    session.setSection('books')
    const shown = session.getState().ui

    expect(session.openParty('v_not_there')).toBe(false)
    const status = await screen.findByRole('status', { name: 'Link notice' })
    expect(status).toHaveTextContent('v_not_there is not in the snapshot')
    expect(screen.getByTestId('link-notice').textContent).toBe(session.getState().linkNotice)
    expect(session.getState().ui).toEqual(shown)
    expect(selectedSections()).toEqual(['3 Books'])
    expect(before(screen.getByRole('tablist', { name: 'Sections' }), status)).toBe(true)
    expect(before(status, content())).toBe(true)

    // A product that is not there says so too, and replaces the text.
    expect(session.openProduct('p_not_there')).toBe(false)
    await waitFor(() => expect(status).toHaveTextContent('p_not_there is not in the snapshot'))
    expect(status).not.toHaveTextContent('v_not_there')
    session.stop()
  })

  it('renders the id of the notice literally', async () => {
    const { session, container } = await openApp()
    const hostile = '<img src=x onerror=alert(1)>[b]'
    session.openParty(hostile)
    expect(await screen.findByRole('status', { name: 'Link notice' })).toHaveTextContent(hostile)
    expect(container.querySelector('img')).toBeNull()
    session.stop()
  })

  it('is dismissed by its button, by mouse and by keyboard', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    session.openProduct('p_not_there')
    const dismiss = await screen.findByRole('button', { name: 'Dismiss' })
    expect(dismiss).toHaveAttribute('type', 'button')
    await user.click(dismiss)
    expect(notice()).not.toBeInTheDocument()
    expect(session.getState().linkNotice).toBeNull()

    session.openProduct('p_not_there')
    ;(await screen.findByRole('button', { name: 'Dismiss' })).focus()
    await user.keyboard('{Enter}')
    expect(notice()).not.toBeInTheDocument()
    session.stop()
  })

  it('reaches Dismiss by Tab after the section tabs and before the section', async () => {
    const user = userEvent.setup()
    const { session, container } = await openApp()
    await user.keyboard('2')
    session.openParty('v_not_there')
    const dismiss = await screen.findByRole('button', { name: 'Dismiss' })
    const stops = tabStops(container.firstElementChild as HTMLElement)
    const at = stops.indexOf(dismiss)
    expect(at).toBeGreaterThan(-1)
    expect(stops[at - 1]).toBe(screen.getByRole('tab', { name: /Logs$/ }))
    expect(content().contains(stops[at + 1])).toBe(true)

    screen.getByRole('tab', { name: /Logs$/ }).focus()
    await user.tab()
    expect(dismiss).toHaveFocus()
    session.stop()
  })

  it('leaves when the operator switches section, by key or by tab', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    session.openParty('v_not_there')
    await screen.findByRole('status', { name: 'Link notice' })
    await user.keyboard('4')
    await waitFor(() => expect(notice()).not.toBeInTheDocument())

    session.openParty('v_not_there')
    await screen.findByRole('status', { name: 'Link notice' })
    await user.click(screen.getByRole('tab', { name: /Messages$/ }))
    await waitFor(() => expect(notice()).not.toBeInTheDocument())
    session.stop()
  })

  it('leaves on the next link that navigates, and stays through a filter change', async () => {
    const { session } = await openApp()
    session.setSection('pipeline')
    session.openParty('v_not_there')
    await screen.findByRole('status', { name: 'Link notice' })

    // A filter is not a navigation: the notice is still there to be read.
    session.setFilter('pipeline', 'text', 'fee')
    await settle()
    expect(notice()).toBeInTheDocument()

    expect(session.openParty('pop_a')).toBe(true)
    await waitFor(() => expect(notice()).not.toBeInTheDocument())
    expect(selectedSections()).toEqual(['1 World'])
    session.stop()
  })

  it('does not survive a world reset', async () => {
    const { session, es } = await openApp()
    session.openParty('v_not_there')
    await screen.findByRole('status', { name: 'Link notice' })
    es.emit({ event: 'world_restarted', seq: 1, data: { world_generation: 1, tick_id: 0, snapshot: makeSnapshot({ world_generation: 1, tick_id: 0 }) } })
    await waitFor(() => expect(notice()).not.toBeInTheDocument())
    session.stop()
  })
})

describe('App shell: keyboard reach and page order (criterion 18)', () => {
  beforeEach(() => MockEventSource.reset())

  it('orders the page: run strip, lifecycle banner, section switcher, section content', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    // Exit leaves the banner on the page, with Reconnect.
    await user.click(screen.getByRole('button', { name: 'Exit' }))
    const strip = screen.getByRole('banner', { name: 'Run strip' })
    const banner = await screen.findByLabelText('Lifecycle banner')
    const switcher = screen.getByRole('tablist', { name: 'Sections' })

    expect(before(strip, banner)).toBe(true)
    expect(before(banner, switcher)).toBe(true)
    expect(before(switcher, content())).toBe(true)
    // The run strip is always on the page, whatever the section.
    for (const key of ['1', '2', '3', '4', '5', '6', '7']) {
      await user.keyboard(key)
      expect(screen.getByRole('banner', { name: 'Run strip' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Exit' })).toBeInTheDocument()
    }
    session.stop()
  })

  it('makes every control a button, a select or a focusable region, in every section', async () => {
    const user = userEvent.setup()
    const { session, container } = await openApp()
    await user.click(screen.getByRole('button', { name: 'Exit' }))
    await screen.findByRole('button', { name: 'Reconnect' })

    for (const key of ['1', '2', '3', '4', '5', '6', '7']) {
      await user.keyboard(key)
      await settle(2)
      // Nothing is taken out of the tab order and nothing reorders it.
      for (const el of container.querySelectorAll('[tabindex]')) {
        expect(el.getAttribute('tabindex'), `${key}: ${el.outerHTML.slice(0, 80)}`).toBe('0')
      }
      // Every widget role sits on a native control or on a focusable element.
      const widgets = container.querySelectorAll<HTMLElement>(
        '[role="button"], [role="tab"], [role="listbox"], [role="combobox"], [role="checkbox"], [role="switch"], [role="link"]',
      )
      for (const el of widgets) {
        const native = el.tagName === 'BUTTON' || el.tagName === 'SELECT' || el.tagName === 'INPUT'
        expect(native || el.getAttribute('tabindex') === '0', `${key}: ${el.outerHTML.slice(0, 80)}`).toBe(true)
      }
      // A row is selected through its list, which is the focusable element.
      for (const option of container.querySelectorAll('[role="option"]')) {
        expect(option.closest('[role="listbox"][tabindex="0"]')).not.toBeNull()
      }
      for (const b of container.querySelectorAll('button')) expect(b).toHaveAttribute('type', 'button')
    }
    session.stop()
  })

  it('reaches the run strip, Reconnect, the section tabs and the section by Tab, in that order', async () => {
    // Spec 60 §Web client, Shell: while no stream is live the commands are
    // disabled, so Tab skips them; Exit and Reconnect are still reached.
    const user = userEvent.setup()
    const { session, container } = await openApp()
    await user.keyboard('2')
    await screen.findByRole('listbox', { name: 'Pipeline events' })
    const app = container.firstElementChild as HTMLElement
    const name = (el: Element) => el.getAttribute('aria-label') ?? el.textContent ?? ''
    const COMMANDS = ['Pause', 'Resume', 'Next Day', 'Speed 1×', 'Speed 2×', 'Speed 3×', 'Reload', 'Shutdown']
    const TABS = LABELS.map((label, i) => `${i + 1} ${label}`)

    /** Tab from the top of the page through every stop, once. */
    const walk = async () => {
      ;(document.activeElement as HTMLElement).blur()
      const expected = tabStops(app)
      const walked: Element[] = []
      for (let i = 0; i < expected.length; i++) {
        await user.tab()
        walked.push(document.activeElement as Element)
      }
      expect(walked).toEqual(expected)
      return walked
    }

    // Live: every run-strip command, Exit, the section tabs, then the section
    // with its controls, its list and its detail pane. No banner is shown.
    // Handoff 94: the filter bar sits between Older / Live and the list.
    // Clear filters is disabled while no filter is set, so Tab passes it.
    const FILTERS = [
      'Product',
      'Counterparty',
      'Kind',
      'Root kind',
      'Message kind',
      'Category',
      'Status',
      'Root intent',
      'Tick from',
      'Tick to',
      'Text',
    ]
    const liveOrder = [...COMMANDS, 'Exit', ...TABS, 'Older', 'Live', ...FILTERS, 'Pipeline events', 'Pipeline detail']
    let walked = await walk()
    expect(walked.map(name)).toEqual(liveOrder)
    expect(screen.queryByRole('button', { name: 'Reconnect' })).not.toBeInTheDocument()
    expect(walked.slice(COMMANDS.length + 1 + TABS.length).every((el) => content().contains(el))).toBe(true)

    // No stream: the disabled commands and Older are skipped. What is left is
    // the strip (Exit), the banner (Reconnect), the section tabs, the section.
    await user.click(screen.getByRole('button', { name: 'Exit' }))
    await screen.findByRole('button', { name: 'Reconnect' })
    for (const command of [...COMMANDS, 'Older']) {
      expect(screen.getByRole('button', { name: command }), command).toBeDisabled()
    }
    walked = await walk()
    const names = walked.map(name)
    // The filters are client-local: they stay in the tab order with no stream.
    expect(names).toEqual(['Exit', 'Reconnect', ...TABS, 'Live', ...FILTERS, 'Pipeline events', 'Pipeline detail'])
    expect(screen.getByRole('banner', { name: 'Run strip' }).contains(walked[0])).toBe(true)
    expect(screen.getByLabelText('Lifecycle banner').contains(walked[1])).toBe(true)
    expect(walked.slice(2, 2 + TABS.length).every((el) => screen.getByRole('tablist', { name: 'Sections' }).contains(el))).toBe(true)
    expect(walked.slice(2 + TABS.length).every((el) => content().contains(el))).toBe(true)

    // And back.
    await user.tab({ shift: true })
    expect(screen.getByRole('listbox', { name: 'Pipeline events' })).toHaveFocus()

    // Reconnect, reached and pressed by keyboard: the commands return to the
    // tab order where they were.
    ;(document.activeElement as HTMLElement).blur()
    await user.tab()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Reconnect' })).toHaveFocus()
    await user.keyboard('{Enter}')
    await settle()
    MockEventSource.last.open()
    await waitFor(() => expect(screen.queryByLabelText('Lifecycle banner')).not.toBeInTheDocument())
    walked = await walk()
    expect(walked.map(name)).toEqual(liveOrder)
    session.stop()
  })

  it('reaches every selector, list and action button of every section by Tab, after the strip and the tabs', async () => {
    const user = userEvent.setup()
    const { session, container } = await openApp()
    const app = container.firstElementChild as HTMLElement
    const strip = screen.getByRole('banner', { name: 'Run strip' })
    const switcher = screen.getByRole('tablist', { name: 'Sections' })

    const walk = async (where: string) => {
      ;(document.activeElement as HTMLElement).blur()
      const expected = tabStops(app)
      const walked: Element[] = []
      for (let i = 0; i < expected.length; i++) {
        await user.tab()
        walked.push(document.activeElement as Element)
      }
      // Tab stops at every enabled control, in document order, and is never trapped.
      expect(walked, where).toEqual(expected)
      for (const control of app.querySelectorAll<HTMLElement>('button:enabled, select:enabled, [role="listbox"]')) {
        expect(walked.includes(control), `${where}: ${control.outerHTML.slice(0, 80)}`).toBe(true)
      }
      // Run controls, then the section switcher, then the section (spec 60
      // §Accessibility and operability constraints).
      const zone = walked.map((el) => (strip.contains(el) ? 0 : switcher.contains(el) ? 1 : content().contains(el) ? 2 : -1))
      expect(zone.includes(-1), where).toBe(false)
      expect(zone, where).toEqual([...zone].sort())
      expect(zone.filter((z) => z === 2).length, where).toBeGreaterThan(0)
    }

    for (const key of ['1', '2', '3', '4', '5', '6', '7']) {
      await user.keyboard(key)
      await settle(2)
      await walk(`section ${key}`)
    }
    // The other sub-tabs carry controls too: the gate buttons, the movement lists.
    for (const key of ['1', '3', '4']) {
      await user.keyboard(key)
      const section = IDS[Number(key) - 1] as keyof typeof SUBTABS
      for (let step = 1; step < SUBTABS[section].length; step++) {
        await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
        await settle(2)
        await walk(`section ${key}, sub-tab ${SUBTABS[section][step]}`)
      }
    }
    session.stop()
  }, 30_000)

  it('operates a run control with the keyboard alone', async () => {
    const user = userEvent.setup()
    const { session, server } = await openApp(createServer({ snapshot: makeSnapshot({ run_mode: 'running' }) }))
    await user.tab()
    expect(screen.getByRole('button', { name: 'Pause' })).toHaveFocus()
    await user.keyboard(' ')
    await waitFor(() => expect(server.callsTo('POST', '/control/pause')).toHaveLength(1))
    await waitFor(() => expect(screen.getByTestId('run-mode')).toHaveTextContent('PAUSED'))
    session.stop()
  })
})

/** The stylesheet as written. Vitest is configured not to process CSS, so an
 *  import would be empty: the file is read from disk, beside this file. */
async function readStylesheet(): Promise<string> {
  const builtins: string[] = ['node:fs', 'node:url', 'node:path']
  const fs = (await import(/* @vite-ignore */ builtins[0])) as { readFileSync(path: string, encoding: 'utf8'): string }
  const url = (await import(/* @vite-ignore */ builtins[1])) as { fileURLToPath(href: string): string }
  const path = (await import(/* @vite-ignore */ builtins[2])) as { dirname(p: string): string; join(...p: string[]): string }
  return fs.readFileSync(path.join(path.dirname(url.fileURLToPath(import.meta.url)), 'index.css'), 'utf8')
}

describe('shared controls: SubTabs and ScopeSelect (criterion 18)', () => {
  it('SubTabs marks the active sub-tab and reports a click or a key press on another', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const tabs = [
      { id: 'one', label: 'One' },
      { id: 'two', label: 'Two' },
      { id: 'three', label: 'Three' },
    ] as const
    render(<SubTabs label="Probe sub-tabs" tabs={tabs} active="two" onChange={onChange} />)

    const bar = screen.getByRole('tablist', { name: 'Probe sub-tabs' })
    const buttons = within(bar).getAllByRole('tab')
    expect(buttons.map((b) => b.textContent)).toEqual(['One', 'Two', 'Three'])
    expect(buttons.map((b) => b.getAttribute('aria-selected'))).toEqual(['false', 'true', 'false'])
    for (const b of buttons) expect(b.tagName).toBe('BUTTON')

    await user.click(buttons[2])
    expect(onChange).toHaveBeenLastCalledWith('three')
    // The bar is reached by Tab and worked with Enter or Space.
    ;(document.activeElement as HTMLElement).blur()
    await user.tab()
    expect(buttons[0]).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(onChange).toHaveBeenLastCalledWith('one')
    await user.tab()
    await user.keyboard(' ')
    expect(onChange).toHaveBeenLastCalledWith('two')
  })

  it('ScopeSelect is a labelled select built from the options it is given', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const options = [
      { value: '__all__', label: 'All' },
      { value: 'p_card', label: 'p_card' },
      { value: 'p_scheme', label: 'p_scheme [<b>x</b>]' },
    ]
    const { container, rerender } = render(<ScopeSelect label="Product" value="p_card" options={options} onChange={onChange} />)

    const select = screen.getByRole('combobox', { name: 'Product' }) as HTMLSelectElement
    expect(select.tagName).toBe('SELECT')
    expect(select.value).toBe('p_card')
    expect([...select.options].map((o) => o.value)).toEqual(['__all__', 'p_card', 'p_scheme'])
    // Option text is text, never markup.
    expect(select.options[2].textContent).toBe('p_scheme [<b>x</b>]')
    expect(container.querySelector('b')).toBeNull()

    await user.selectOptions(select, 'p_scheme')
    expect(onChange).toHaveBeenLastCalledWith('p_scheme')
    // The value is the caller's: the select shows what it is told.
    expect(select.value).toBe('p_card')

    rerender(<ScopeSelect label="Product" value="__all__" options={options} onChange={onChange} disabled />)
    expect(select.value).toBe('__all__')
    expect(select).toBeDisabled()
  })
})

describe('web tokens and number rendering (criterion 17)', () => {
  let css = ''
  beforeAll(async () => {
    css = await readStylesheet()
  })

  it('declares the nine colours of spec 62 with their exact values', () => {
    const tokens: Record<string, string> = {
      bg: '#0f1419',
      panel: '#1a222c',
      border: '#3d4a57',
      text: '#d7dee6',
      muted: '#8b98a5',
      accent: '#6aa8c9',
      ok: '#6a9a6a',
      warning: '#d4a017',
      alert: '#d45b4a',
    }
    const declared = Object.fromEntries([...css.matchAll(/--color-([a-z]+):\s*(#[0-9a-fA-F]{6});/g)].map((m) => [m[1], m[2]]))
    expect(declared).toEqual(tokens)
    // The page is painted from the tokens: dark background, light text.
    expect(css).toMatch(/body\s*\{[^}]*background:\s*var\(--color-bg\)/)
    expect(css).toMatch(/body\s*\{[^}]*color:\s*var\(--color-text\)/)
    // What the browser draws itself (scrollbars, select pop-ups) is dark too.
    expect(css).toMatch(/html\s*\{[^}]*color-scheme:\s*dark;/)
    // No colour outside the palette, apart from the white focus ring.
    const others = [...css.matchAll(/#[0-9a-fA-F]{3,8}\b/g)].map((m) => m[0].toLowerCase())
    expect(others.filter((hex) => !Object.values(tokens).includes(hex))).toEqual(['#ffffff'])
  })

  it('uses the JetBrains Mono, ui-monospace, monospace stack', () => {
    expect(css).toMatch(/--font-mono:\s*"JetBrains Mono",\s*ui-monospace,\s*monospace;/)
    expect(css).toMatch(/body\s*\{[^}]*font-family:\s*var\(--font-mono\)/)
    expect(css).toContain('@fontsource/jetbrains-mono')
  })

  it('sets every radius to 0', () => {
    const radii = [...css.matchAll(/--radius-[a-z0-9]+:\s*([^;]+);/g)].map((m) => m[1].trim())
    expect(radii.length).toBeGreaterThan(0)
    expect(radii.every((value) => value === '0')).toBe(true)
    expect(css).toMatch(/\*\s*\{\s*border-radius:\s*0\s*!important;/)
  })

  it('uses the 4 px spacing step and a solid high-contrast focus ring', () => {
    expect(css).toMatch(/--spacing:\s*4px;/)
    expect(css).toMatch(/:focus-visible\s*\{[^}]*outline:\s*2px solid #ffffff;/)
  })

  it('keeps the element reset in the base layer, below the component states', () => {
    // Outside a layer, `color: inherit` on buttons would beat `.btn:disabled`
    // and `.btn[aria-pressed="true"]`, which live in the components layer.
    const reset = css.indexOf('button,')
    const base = css.lastIndexOf('@layer base', reset)
    expect(reset).toBeGreaterThan(-1)
    expect(base).toBeGreaterThan(-1)
    expect(css.slice(base, reset)).not.toContain('}')
    // A button that is only `aria-disabled` (it stays focusable) looks the same.
    expect(css).toMatch(
      /@layer components\s*\{[\s\S]*\.btn:disabled,\s*\.btn\[aria-disabled="true"\]\s*\{[^}]*color:\s*var\(--color-muted\)/,
    )
    const hover = /\.btn:hover([^\s{]*)\s*\{/.exec(css)?.[1] ?? ''
    expect(hover).toContain(':not(:disabled)')
    expect(hover).toContain(':not([aria-disabled="true"])')
    expect(css).toMatch(/\.btn\[aria-pressed="true"\][\s\S]*?\{[^}]*color:\s*var\(--color-accent\)/)
  })

  it('renders counts as integers', () => {
    for (const value of [0, 7, 420, 419.6, 0.4, 1234567.89, '31', '31.9', 1e6]) {
      expect(fmtCount(value)).toMatch(/^\d{1,3}(,\d{3})*$/)
    }
    expect(fmtCount(420)).toBe('420')
    expect(fmtCount(1234567)).toBe('1,234,567')
    expect(fmtCount('31')).toBe('31')
  })

  it('renders amounts with the currency and the configured scale', () => {
    // A money object carries its own currency.
    expect(fmtAmount({ amount: '1234.5', currency: 'USD' }, 2)).toBe('1,234.50 USD')
    expect(fmtAmount({ amount: '1234.5', currency: 'KWD' }, 3)).toBe('1,234.500 KWD')
    expect(fmtAmount({ amount: '1234.5', currency: 'JPY' }, 0)).toMatch(/^1,23[45] JPY$/)
    // A bare number takes the currency of its row.
    expect(fmtAmount(9000, 2, 'USD')).toBe('9,000.00 USD')
    expect(fmtAmount(15100.25, 2, 'EUR')).toBe('15,100.25 EUR')
    expect(fmtAmount(-42.1, 2, 'USD')).toBe('-42.10 USD')
    // The object's currency wins over the fallback.
    expect(fmtAmount({ amount: '1.00', currency: 'GBP' }, 2, 'USD')).toBe('1.00 GBP')
  })

  it('shows the tick as an integer and log amounts at amount_scale_dp with currency', async () => {
    MockEventSource.reset()
    const user = userEvent.setup()
    const snapshot = makeSnapshot()
    snapshot.config = { ...snapshot.config, amount_scale_dp: 3 }
    const { session, es } = await openApp(createServer({ snapshot }))
    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^5$/)

    es.emit({
      event: 'settlement_demand_event',
      data: {
        tick_id: 5,
        settlement_demand_id: 'sd_clearing',
        creditor_agent_id: 'v_scheme',
        debtor_agent_id: 'v_issuer',
        amount: { amount: '1234.5', currency: 'USD' },
      },
      seq: 1,
    })
    await user.keyboard('2')
    const list = await screen.findByRole('listbox', { name: 'Pipeline events' })
    await waitFor(() => expect(within(list).getByRole('option')).toHaveTextContent('amt=1,234.500 USD'))
    session.stop()
  })
})
