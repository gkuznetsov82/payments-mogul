// Handoff 93 criteria 17 and 18 for the shell: the section switcher, the
// keys, keyboard reach, the order of the page and the web tokens (spec 60
// §Web client "Shell", §Sub-tabs; spec 12 §Keyboard and focus behavior;
// spec 62 §Web client tokens). Handoff 94: the three web World sub-tabs, the
// keys while a filter has focus, and the notice of a link that did not
// navigate (spec 60 §World / Agents on the web client, §In-app links).
// Handoff 95 criterion 1: key `8` opens Flows, the eighth section, and keys
// `1`–`7` still open the parity sections (spec 60 §Web client "Shell",
// §Neighborhood flows; spec 12 §Web client; ADR-0011 decision 3).
// Handoff 103, for the shell: Flows has places to type (the Focus box, the
// gaps), so a digit typed there is text; `Open in Flows` is a stop of the
// Tab order; the view the canvas fitted is kept through a new tick and
// through leaving Flows and returning (spec 60 §Flows navigation, layout and
// layer names).

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { ScopeSelect } from './components/ScopeSelect'
import { SubTabs } from './components/SubTabs'
import { fmtAmount, fmtCount } from './format'
import { SECTIONS, SUBTABS } from './nav'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, settle } from './test/harness'
import type { MockServer } from './test/harness'
import type { Session } from './session/session'
import type { SectionId } from './types'

/** The parity sections of keys `1`–`7`, then Flows on key `8`. */
const LABELS = ['World', 'Pipeline', 'Books', 'Accounts', 'Obligations', 'Messages', 'Logs', 'Flows']
const IDS: SectionId[] = ['world', 'pipeline', 'books', 'accounts', 'obligations', 'messages', 'logs', 'flows']
/** The section keys, in order. */
const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8']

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
/** The hop control, which only Flows carries (spec 60 §Focus and hops: "The
 *  hop control is labeled `Hops`"). */
const hopControl = () => within(content()).queryByRole('group', { name: 'Hops' })
/** The canvas has answered the fit that was pending (handoff 103): from
 *  here on the pan and the zoom are what the session holds, until the
 *  operator or a focus change moves them. */
const fitAnswered = (session: Session) => waitFor(() => expect(session.getState().flows.fitPending).toBe(false))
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

  it('offers the eight sections in order, each with its key', async () => {
    const { session } = await openApp()
    expect(SECTIONS.map((s) => s.label)).toEqual(LABELS)
    expect(SECTIONS.map((s) => s.id)).toEqual(IDS)
    expect(sectionTabs().map((tab) => tab.textContent)).toEqual(LABELS.map((label, i) => `${i + 1} ${label}`))
    expect(selectedSections()).toEqual(['1 World'])
    // The parity sections keep their keys; Flows is the eighth tab, after Logs.
    expect(sectionTabs()).toHaveLength(8)
    expect(sectionTabs().map((tab) => tab.textContent).slice(0, 7)).toEqual([
      '1 World',
      '2 Pipeline',
      '3 Books',
      '4 Accounts',
      '5 Obligations',
      '6 Messages',
      '7 Logs',
    ])
    expect(sectionTabs()[7]).toHaveTextContent(/^8 Flows$/)
    expect(sectionTabs()[7]).toBe(screen.getByRole('tab', { name: /Flows$/ }))
    // Flows has no sub-tabs (spec 60 §Sub-tabs names World, Books and Accounts).
    expect(Object.keys(SUBTABS)).toEqual(['world', 'books', 'accounts'])
    session.stop()
  })

  it('switches World, Pipeline, Books, Accounts, Obligations, Messages, Logs on keys 1–7 and Flows on key 8', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    const seen = new Map<string, string>()

    // Backwards first, so key 1 is a real switch too.
    for (const index of [7, 6, 5, 4, 3, 2, 1, 0]) {
      await user.keyboard(String(index + 1))
      await waitFor(() => expect(selectedSections()).toEqual([`${index + 1} ${LABELS[index]}`]))
      expect(session.getState().ui.section).toBe(IDS[index])
      // The hop control is on the page in Flows and in no other section.
      expect(hopControl() !== null, LABELS[index]).toBe(index === 7)
      seen.set(LABELS[index], content().innerHTML)
    }
    // Each key shows different content.
    expect(new Set(seen.values()).size).toBe(8)

    await user.keyboard('2')
    expect(await screen.findByRole('listbox', { name: 'Pipeline events' })).toBeInTheDocument()
    expect(screen.queryByRole('listbox', { name: 'Log lines' })).not.toBeInTheDocument()
    await user.keyboard('7')
    expect(await screen.findByRole('listbox', { name: 'Log lines' })).toBeInTheDocument()
    expect(screen.queryByRole('listbox', { name: 'Pipeline events' })).not.toBeInTheDocument()
    // Key 8 replaces the section with Flows: no list of another section stays.
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toBeInTheDocument())
    expect(within(content()).queryAllByRole('listbox')).toHaveLength(0)
    await user.keyboard('7')
    expect(await screen.findByRole('listbox', { name: 'Log lines' })).toBeInTheDocument()
    expect(hopControl()).not.toBeInTheDocument()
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

    // The Flows tab is a section tab like the others: click, Enter, Space.
    await user.click(screen.getByRole('tab', { name: /Flows$/ }))
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    expect(session.getState().ui.section).toBe('flows')
    expect(hopControl()).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: /World$/ }))
    await waitFor(() => expect(selectedSections()).toEqual(['1 World']))
    for (const key of ['{Enter}', ' ']) {
      screen.getByRole('tab', { name: /Flows$/ }).focus()
      await user.keyboard(key)
      await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
      screen.getByRole('tab', { name: /Books$/ }).focus()
      await user.keyboard(key)
      await waitFor(() => expect(selectedSections()).toEqual(['3 Books']))
    }
    session.stop()
  })

  it('ignores other keys, and digits pressed with Ctrl, Alt or Meta', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    // There are eight sections: 9 and 0 are not section keys.
    await user.keyboard('9')
    await user.keyboard('0')
    await user.keyboard('a')
    await user.keyboard('{Control>}2{/Control}')
    await user.keyboard('{Alt>}3{/Alt}')
    await user.keyboard('{Meta>}4{/Meta}')
    // 8 is a browser shortcut with a modifier, like the other digits.
    await user.keyboard('{Control>}8{/Control}')
    await user.keyboard('{Alt>}8{/Alt}')
    await user.keyboard('{Meta>}8{/Meta}')
    await settle()
    expect(selectedSections()).toEqual(['1 World'])
    expect(session.getState().ui.section).toBe('world')

    // The same keys leave Flows where it is, and are not taken from the page.
    await user.keyboard('8')
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    const held = session.getState()
    await user.keyboard('9')
    await user.keyboard('0')
    await user.keyboard('a')
    await user.keyboard('{Control>}1{/Control}')
    await user.keyboard('{Alt>}1{/Alt}')
    await user.keyboard('{Meta>}1{/Meta}')
    await settle()
    expect(selectedSections()).toEqual(['8 Flows'])
    expect(session.getState()).toBe(held)
    for (const key of ['9', '0', 'a']) expect(fireEvent.keyDown(window, { key }), key).toBe(true)
    for (const modifier of ['ctrlKey', 'altKey', 'metaKey']) {
      expect(fireEvent.keyDown(window, { key: '8', [modifier]: true }), modifier).toBe(true)
      expect(fireEvent.keyDown(window, { key: '1', [modifier]: true }), modifier).toBe(true)
    }
    expect(selectedSections()).toEqual(['8 Flows'])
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

    // 8 with Shift held opens Flows like the other digits; `*`, which Shift+8
    // types on a US layout, is not a section key; 9 and 0 with Shift are none.
    expect(fireEvent.keyDown(window, { key: '*', shiftKey: true })).toBe(true)
    expect(fireEvent.keyDown(window, { key: '9', shiftKey: true })).toBe(true)
    expect(fireEvent.keyDown(window, { key: '0', shiftKey: true })).toBe(true)
    await settle()
    expect(selectedSections()).toEqual(['1 World'])
    expect(fireEvent.keyDown(window, { key: '8', shiftKey: true })).toBe(false)
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    expect(session.getState().ui.section).toBe('flows')
    fireEvent.keyDown(window, { key: '1', shiftKey: true })
    await waitFor(() => expect(selectedSections()).toEqual(['1 World']))
    for (const modifier of ['ctrlKey', 'altKey', 'metaKey']) {
      expect(fireEvent.keyDown(window, { key: '8', shiftKey: true, [modifier]: true }), modifier).toBe(true)
    }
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
    await user.keyboard('8')
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    await settle()
    expect(selectedSections()).toEqual(['1 World'])
    expect(session.getState().ui.subtab.world).toBe('summary')
    // The digit is left to the field: 8 is not taken from it either.
    expect(fireEvent.keyDown(field, { key: '8' })).toBe(true)
    expect(fireEvent.keyDown(field, { key: '8', shiftKey: true })).toBe(true)
    expect(selectedSections()).toEqual(['1 World'])
    expect(field).toHaveFocus()

    // The same key outside the field switches.
    field.blur()
    await user.keyboard('3')
    await waitFor(() => expect(selectedSections()).toEqual(['3 Books']))
    await user.keyboard('8')
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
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

    // Flows has no sub-tabs either (key 8).
    for (const key of ['2', '5', '6', '7', '8']) {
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
    expect(footer).toHaveTextContent('1–8 sections')
    expect(footer).toHaveTextContent('Shift+←/→ sub-tabs')
    expect(footer).toHaveTextContent('Enter opens a focused link')
    expect(footer).toHaveTextContent('off while a selector or a filter box has focus')
    // The keys that are off are the section keys the footer names: all eight.
    expect(footer).toHaveTextContent('1–8 and Shift+←/→ are off while a selector or a filter box has focus')
    // The range of before handoff 95 is named nowhere.
    expect(footer.textContent).not.toContain('1–7')
    expect(footer.textContent?.match(/1–\d/g)).toEqual(['1–8', '1–8'])
    // The footer is the same on every section, Flows included.
    const text = footer.textContent
    for (const key of ['8', '4', '1']) {
      await userEvent.setup().keyboard(key)
      expect(screen.getByRole('contentinfo').textContent, key).toBe(text)
    }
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
      // Handoff 95: 8 is a section key, so it is ignored here like the others.
      await user.keyboard('8')
      expect(fireEvent.keyDown(select, { key: '8' })).toBe(true)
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
    // The last section tab is Flows (handoff 95); Logs is the one before it.
    const tabs = sectionTabs()
    expect(tabs).toHaveLength(8)
    expect(stops[at - 1]).toBe(screen.getByRole('tab', { name: /Flows$/ }))
    expect(stops[at - 1]).toBe(tabs[7])
    expect(stops[at - 2]).toBe(screen.getByRole('tab', { name: /Logs$/ }))
    expect(stops.slice(at - 8, at)).toEqual(tabs)
    expect(content().contains(stops[at + 1])).toBe(true)

    screen.getByRole('tab', { name: /Logs$/ }).focus()
    await user.tab()
    expect(screen.getByRole('tab', { name: /Flows$/ })).toHaveFocus()
    await user.tab()
    expect(dismiss).toHaveFocus()
    await user.tab()
    expect(content().contains(document.activeElement)).toBe(true)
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

// Handoff 95 criterion 1. Spec 60 §Web client, Shell: "After handoff `95`,
// key `8` opens Flows." Spec 60 §Neighborhood flows, Focus and hops: "Leaving
// Flows and returning keeps the focus and the hop count." The shell around
// the section is the same as around the other seven: run strip, lifecycle
// banner, section tabs, link notice, footer.
describe('App shell: Flows on key 8 (handoff 95 criterion 1)', () => {
  beforeEach(() => MockEventSource.reset())

  const filterBar = (name: string) => within(screen.getByRole('group', { name }))
  const hopButtons = () => within(hopControl() as HTMLElement).getAllByRole('button')

  it('opens Flows on key 8 from every parity section, and every parity section from Flows', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    for (const index of [0, 1, 2, 3, 4, 5, 6]) {
      await user.keyboard(KEYS[index])
      await waitFor(() => expect(selectedSections()).toEqual([`${index + 1} ${LABELS[index]}`]))
      expect(hopControl()).not.toBeInTheDocument()

      await user.keyboard('8')
      await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
      expect(session.getState().ui.section).toBe('flows')
      expect(hopControl()).toBeInTheDocument()

      // And back: the key of the section the operator came from still opens it.
      await user.keyboard(KEYS[index])
      await waitFor(() => expect(selectedSections()).toEqual([`${index + 1} ${LABELS[index]}`]))
      expect(session.getState().ui.section).toBe(IDS[index])
    }
    session.stop()
  })

  it('takes key 8 from the page, and a second press on Flows changes nothing', async () => {
    const { session } = await openApp()
    // Taken (the browser does not also act on it), as keys 1–7 are.
    expect(fireEvent.keyDown(window, { key: '8' })).toBe(false)
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    await fitAnswered(session)
    const held = session.getState()
    expect(fireEvent.keyDown(window, { key: '8' })).toBe(false)
    await settle()
    expect(session.getState()).toBe(held)
    expect(selectedSections()).toEqual(['8 Flows'])
    for (const key of ['1', '2', '3', '4', '5', '6', '7']) {
      expect(fireEvent.keyDown(window, { key }), key).toBe(false)
      await waitFor(() => expect(session.getState().ui.section).toBe(IDS[Number(key) - 1]))
    }
    session.stop()
  })

  it('opens Flows on 8 while a button or a list has focus, and leaves Flows on a digit while its controls have focus', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    screen.getByRole('button', { name: 'Pause' }).focus()
    await user.keyboard('8')
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))

    await user.keyboard('2')
    ;(await screen.findByRole('listbox', { name: 'Pipeline events' })).focus()
    await user.keyboard('8')
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))

    // A digit pressed on a button of Flows is still a section key.
    // (The section is drawn again on every return, so each is found afresh.)
    const controls = () => within(content()).getAllByRole('button')
    expect(controls().length).toBeGreaterThan(hopButtons().length)
    const picks = [() => hopButtons()[0], () => hopButtons()[1], () => controls()[controls().length - 1]]
    for (const [i, pick] of picks.entries()) {
      const control = pick()
      control.focus()
      expect(control).toHaveFocus()
      const key = KEYS[i]
      await user.keyboard(key)
      await waitFor(() => expect(selectedSections()).toEqual([`${key} ${LABELS[i]}`]))
      await user.keyboard('8')
      await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    }
    // Handoff 103: Flows has places to type, the Focus box among them. A
    // digit typed there is text, as in every selector and filter box (spec 60
    // §Review rulings (handoff 95): the section keys are ignored while a
    // selector or a filter box has focus).
    const entries = () => [...content().querySelectorAll<HTMLInputElement>('input, select, textarea')].filter((el) => !el.disabled)
    expect(entries()).toContain(within(content()).getByRole('combobox', { name: 'Focus' }))
    for (let at = 0; at < entries().length; at++) {
      const entry = entries()[at]
      entry.focus()
      expect(entry).toHaveFocus()
      for (const key of ['1', '7', '8']) {
        await user.keyboard(key)
        await settle(2)
        expect(selectedSections(), `${entry.outerHTML.slice(0, 80)} ${key}`).toEqual(['8 Flows'])
      }
    }
    session.stop()
  })

  it.each(['Text', 'Tick from', 'Tick to'])('types 8 into the %s box of a filter bar instead of opening Flows', async (name) => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('2')
    const box = filterBar('Pipeline filters').getByLabelText(name) as HTMLInputElement
    await user.click(box)
    await user.keyboard('8')
    await settle()
    expect(session.getState().ui.section).toBe('pipeline')
    expect(selectedSections()).toEqual(['2 Pipeline'])
    expect(box.value).toBe('8')
    expect(box).toHaveFocus()
    // The key is left to the box, with Shift too.
    expect(fireEvent.keyDown(box, { key: '8' })).toBe(true)
    expect(fireEvent.keyDown(box, { key: '8', shiftKey: true })).toBe(true)
    expect(session.getState().ui.section).toBe('pipeline')

    // Outside the box the same key opens Flows, and the filter is still set
    // when the operator returns (handoff 94: a filter lives in the session).
    box.blur()
    await user.keyboard('8')
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    await user.keyboard('2')
    await waitFor(() => expect(selectedSections()).toEqual(['2 Pipeline']))
    expect((filterBar('Pipeline filters').getByLabelText(name) as HTMLInputElement).value).toBe('8')
    session.stop()
  })

  it('keeps the focus, the hop count and the layers of the session when the operator leaves Flows and returns', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toHaveTextContent('1'))
    // The first visit shows the defaults (spec 60: hop count 1; Transfers and
    // Payments on, Population and Messages off).
    expect(session.getState().flows.hops).toBe(1)
    expect(session.getState().flows.layers).toEqual({ money: true, settlement: true, population: false, messages: false })

    session.setFlowFocus({ kind: 'product', id: 'p_scheme' })
    session.setFlowHops(3)
    session.setFlowLayer('messages', true)
    session.setFlowLayer('money', false)
    await waitFor(() => expect(hopControl()).toHaveTextContent('3'))
    // The focus change asked for a fit; the canvas answers it.
    await fitAnswered(session)
    const held = session.getState().flows
    // The whole Flows state: what the operator set, the defaults of what they
    // did not touch, and the view the canvas fitted.
    expect(held).toEqual({
      focus: { kind: 'product', id: 'p_scheme' },
      hops: 3,
      layers: { money: false, settlement: true, population: false, messages: true },
      gaps: { node: 48, layer: 160 },
      motion: true,
      dragged: {},
      view: { x: expect.any(Number), y: expect.any(Number), zoom: expect.any(Number) },
      fitPending: false,
    })
    expect(held.view.zoom).toBeGreaterThanOrEqual(0.1)
    expect(held.view.zoom).toBeLessThanOrEqual(1)
    // The markup of the section, without the ids React makes for one mount
    // (a label and its box are joined by one; it is no part of the picture).
    const picture = () => content().innerHTML.replace(/:r[0-9a-z]+:/g, ':id:')
    const shown = picture()
    expect(shown).toContain('Focus')

    // Leave by key to each other section and return by key 8.
    for (const key of ['1', '2', '3', '4', '5', '6', '7']) {
      await user.keyboard(key)
      await waitFor(() => expect(session.getState().ui.section).toBe(IDS[Number(key) - 1]))
      expect(hopControl()).not.toBeInTheDocument()
      // Leaving does not write to the Flows state.
      expect(session.getState().flows, key).toBe(held)
      await user.keyboard('8')
      await waitFor(() => expect(hopControl()).toBeInTheDocument())
      expect(session.getState().flows, key).toBe(held)
      expect(hopControl()).toHaveTextContent('3')
      expect(hopControl()).not.toHaveTextContent('1')
    }
    // The section is drawn from what the session holds: the same picture.
    expect(picture()).toBe(shown)

    // The same by the tabs, and after stepping sub-tabs elsewhere.
    await user.click(screen.getByRole('tab', { name: /Accounts$/ }))
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    await waitFor(() => expect(session.getState().ui.subtab.accounts).toBe('movements'))
    await user.click(screen.getByRole('tab', { name: /Flows$/ }))
    await waitFor(() => expect(hopControl()).toHaveTextContent('3'))
    expect(session.getState().flows).toBe(held)
    expect(picture()).toBe(shown)
    // Flows wrote nothing to the other sections either.
    expect(session.getState().ui.subtab).toEqual({ world: 'summary', books: 'ledgers', accounts: 'movements' })
    session.stop()
  })

  it('does nothing on Shift+Left and Shift+Right in Flows, and does not throw', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toBeInTheDocument())
    // The first frame is fitted; after that nothing here writes to the session.
    await fitAnswered(session)
    const held = session.getState()
    const shown = content().innerHTML

    const errors: Event[] = []
    const onError = (ev: Event) => {
      ev.preventDefault()
      errors.push(ev)
    }
    window.addEventListener('error', onError)
    try {
      await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
      await user.keyboard('{Shift>}{ArrowLeft}{/Shift}')
      // With a control of the section focused too.
      hopButtons()[0].focus()
      await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
      await user.keyboard('{Shift>}{ArrowLeft}{/Shift}')
      // The keys are not taken: Flows has no sub-tabs to step.
      expect(fireEvent.keyDown(window, { key: 'ArrowRight', shiftKey: true })).toBe(true)
      expect(fireEvent.keyDown(window, { key: 'ArrowLeft', shiftKey: true })).toBe(true)
      await settle()
    } finally {
      window.removeEventListener('error', onError)
    }
    expect(errors).toHaveLength(0)
    expect(session.getState()).toBe(held)
    expect(session.getState().ui.subtab).toEqual({ world: 'summary', books: 'ledgers', accounts: 'balances' })
    expect(selectedSections()).toEqual(['8 Flows'])
    expect(content().innerHTML).toBe(shown)
    // No sub-tab bar is drawn in Flows.
    expect(within(content()).queryAllByRole('tablist')).toHaveLength(0)

    // The step still works in the sections that have sub-tabs.
    await user.keyboard('3')
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    await waitFor(() => expect(session.getState().ui.subtab.books).toBe('movements'))
    session.stop()
  })

  it('sends Pause from the run strip while Flows is open, and stays on Flows', async () => {
    const user = userEvent.setup()
    const { session, server } = await openApp(createServer({ snapshot: makeSnapshot({ run_mode: 'running' }) }))
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toBeInTheDocument())
    await fitAnswered(session)
    const flows = session.getState().flows
    expect(screen.getByTestId('run-mode')).toHaveTextContent('RUNNING')

    await user.click(screen.getByRole('button', { name: 'Pause' }))
    await waitFor(() => expect(server.callsTo('POST', '/control/pause')).toHaveLength(1))
    await waitFor(() => expect(screen.getByTestId('run-mode')).toHaveTextContent('PAUSED'))
    expect(selectedSections()).toEqual(['8 Flows'])
    expect(hopControl()).toBeInTheDocument()
    // A run command is not a Flows change: focus, hops and layers stay.
    expect(session.getState().flows).toBe(flows)
    // Nothing but the command was posted: the hop control and the layers are
    // client state, never a command.
    expect(server.calls.filter((c) => c.method === 'POST').map((c) => c.path)).toEqual(['/control/pause'])
    session.stop()
  })

  it('sends Next Day from the run strip while Flows is open, and follows the next committed tick', async () => {
    const user = userEvent.setup()
    const { session, es, server } = await openApp()
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toBeInTheDocument())
    session.setFlowHops(2)
    // Hop 2 added a node, so the view is fitted once more (spec 60 §Canvas).
    await fitAnswered(session)
    const flows = session.getState().flows
    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^5$/)

    // Next Day is enabled only while paused; the harness world is paused.
    const nextDay = screen.getByRole('button', { name: 'Next Day' })
    expect(nextDay).toBeEnabled()
    await user.click(nextDay)
    await waitFor(() => expect(server.callsTo('POST', '/control/next_day')).toHaveLength(1))
    expect(selectedSections()).toEqual(['8 Flows'])

    es.emit({ event: 'tick_committed', data: { tick_id: 6, simulation_date: '2030-03-07' }, seq: 1 })
    es.emit({
      event: 'state_snapshot',
      data: makeSnapshot({ tick_id: 6, simulation_date: '2030-03-07', last_event_seq: 1 }),
      seq: 2,
    })
    await waitFor(() => expect(screen.getByTestId('run-tick')).toHaveTextContent(/^6$/))
    expect(screen.getByTestId('run-date')).toHaveTextContent('2030-03-07')
    // The new frame arrived under Flows: the section, the focus and the hop
    // count are where the operator left them, and so are the pan and the
    // zoom (spec 60 §Canvas: a new tick keeps them).
    expect(selectedSections()).toEqual(['8 Flows'])
    await settle()
    expect(session.getState().flows).toEqual(flows)
    expect(session.getState().flows.view).toBe(flows.view)
    expect(hopControl()).toHaveTextContent('2')
    expect(server.calls.filter((c) => c.method === 'POST').map((c) => c.path)).toEqual(['/control/next_day'])
    session.stop()
  })

  it('shows the lifecycle banner over Flows after Exit, keeps the frame, and reconnects from there', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toBeInTheDocument())
    session.setFlowHops(4)
    await waitFor(() => expect(hopControl()).toHaveTextContent('4'))
    expect(screen.queryByLabelText('Lifecycle banner')).not.toBeInTheDocument()
    await fitAnswered(session)
    const flows = session.getState().flows

    await user.click(screen.getByRole('button', { name: 'Exit' }))
    const banner = await screen.findByLabelText('Lifecycle banner')
    const reconnect = within(banner).getByRole('button', { name: 'Reconnect' })
    const strip = screen.getByRole('banner', { name: 'Run strip' })
    const switcher = screen.getByRole('tablist', { name: 'Sections' })
    expect(before(strip, banner)).toBe(true)
    expect(before(banner, switcher)).toBe(true)
    expect(before(switcher, content())).toBe(true)
    // The banner text is the session's, whatever the section.
    expect(within(banner).getByTestId('banner-text').textContent).toBe(session.getState().banner?.text)

    // Spec 60 §Empty and offline: the last frame stays and the hop control
    // stays usable. The run-strip commands are disabled as on every section.
    expect(selectedSections()).toEqual(['8 Flows'])
    expect(session.getState().flows).toBe(flows)
    expect(hopControl()).toHaveTextContent('4')
    for (const button of hopButtons()) expect(button).toBeEnabled()
    for (const command of ['Pause', 'Resume', 'Next Day', 'Reload', 'Shutdown']) {
      expect(screen.getByRole('button', { name: command }), command).toBeDisabled()
    }
    expect(screen.getByRole('button', { name: 'Exit' })).toBeEnabled()
    // The section keys work with no stream.
    await user.keyboard('7')
    await waitFor(() => expect(selectedSections()).toEqual(['7 Logs']))
    await user.keyboard('8')
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    expect(session.getState().flows).toBe(flows)

    await user.click(reconnect)
    await settle()
    MockEventSource.last.open()
    await waitFor(() => expect(screen.queryByLabelText('Lifecycle banner')).not.toBeInTheDocument())
    expect(selectedSections()).toEqual(['8 Flows'])
    expect(session.getState().flows).toEqual(flows)
    expect(hopControl()).toHaveTextContent('4')
    expect(screen.getByRole('button', { name: 'Next Day' })).toBeEnabled()
    session.stop()
  })

  it('says on Flows that a link did not navigate, between the section tabs and the section, and stays on Flows', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toBeInTheDocument())
    await fitAnswered(session)
    const shown = session.getState().ui
    const flows = session.getState().flows

    expect(session.openProduct('p_not_there')).toBe(false)
    const status = await screen.findByRole('status', { name: 'Link notice' })
    expect(status).toHaveTextContent('p_not_there is not in the snapshot')
    expect(session.getState().ui).toEqual(shown)
    expect(session.getState().flows).toBe(flows)
    expect(selectedSections()).toEqual(['8 Flows'])
    expect(hopControl()).toBeInTheDocument()
    expect(before(screen.getByRole('tablist', { name: 'Sections' }), status)).toBe(true)
    expect(before(status, content())).toBe(true)

    // Dismiss by keyboard; Flows is untouched.
    within(status).getByRole('button', { name: 'Dismiss' }).focus()
    await user.keyboard('{Enter}')
    expect(screen.queryByRole('status', { name: 'Link notice' })).not.toBeInTheDocument()
    expect(selectedSections()).toEqual(['8 Flows'])
    expect(session.getState().flows).toBe(flows)
    session.stop()
  })

  it('drops the link notice when the operator opens Flows by key 8 or by its tab, or leaves Flows by key', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    const notice = () => screen.queryByRole('status', { name: 'Link notice' })

    session.openParty('v_not_there')
    await screen.findByRole('status', { name: 'Link notice' })
    await user.keyboard('8')
    await waitFor(() => expect(notice()).not.toBeInTheDocument())
    expect(selectedSections()).toEqual(['8 Flows'])

    session.openParty('v_not_there')
    await screen.findByRole('status', { name: 'Link notice' })
    await user.keyboard('5')
    await waitFor(() => expect(notice()).not.toBeInTheDocument())

    session.openParty('v_not_there')
    await screen.findByRole('status', { name: 'Link notice' })
    await user.click(screen.getByRole('tab', { name: /Flows$/ }))
    await waitFor(() => expect(notice()).not.toBeInTheDocument())
    expect(selectedSections()).toEqual(['8 Flows'])
    session.stop()
  })

  it('orders Tab on Flows: run strip, banner when shown, section tabs, link notice when shown, then the section', async () => {
    const user = userEvent.setup()
    const { session, container } = await openApp()
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toBeInTheDocument())
    const app = container.firstElementChild as HTMLElement
    const name = (el: Element) => el.getAttribute('aria-label') ?? el.textContent ?? ''
    const COMMANDS = ['Pause', 'Resume', 'Next Day', 'Speed 1×', 'Speed 2×', 'Speed 3×', 'Reload', 'Shutdown']
    const TABS = ['1 World', '2 Pipeline', '3 Books', '4 Accounts', '5 Obligations', '6 Messages', '7 Logs', '8 Flows']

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
    /** The stops inside the section, which must come last and hold the hop control. */
    const expectSectionLast = (walked: Element[], lead: number) => {
      const inSection = walked.slice(lead)
      expect(inSection.length).toBeGreaterThan(2)
      expect(inSection.every((el) => content().contains(el))).toBe(true)
      expect(walked.slice(0, lead).some((el) => content().contains(el))).toBe(false)
      for (const button of hopButtons()) expect(inSection).toContain(button)
      // Every control of the section is a stop: nothing is left out of reach.
      for (const control of content().querySelectorAll<HTMLElement>('button, [tabindex]')) expect(inSection).toContain(control)
    }

    // Live: the run strip, the eight section tabs, the section. No banner, no notice.
    let walked = await walk()
    let lead = COMMANDS.length + 1 + TABS.length
    expect(walked.slice(0, lead).map(name)).toEqual([...COMMANDS, 'Exit', ...TABS])
    expectSectionLast(walked, lead)
    const liveSection = walked.slice(lead)

    // With a link notice: Dismiss sits after the Flows tab and before the section.
    session.openParty('v_not_there')
    await screen.findByRole('button', { name: 'Dismiss' })
    walked = await walk()
    lead += 1
    expect(walked.slice(0, lead).map(name)).toEqual([...COMMANDS, 'Exit', ...TABS, 'Dismiss'])
    expectSectionLast(walked, lead)

    // No stream, banner and notice both shown: Exit, Reconnect, the tabs,
    // Dismiss, the section. The disabled run-strip commands are skipped; the
    // stops of the section are the ones it had while live.
    await user.click(screen.getByRole('button', { name: 'Exit' }))
    await screen.findByRole('button', { name: 'Reconnect' })
    expect(screen.getByRole('button', { name: 'Dismiss' })).toBeInTheDocument()
    walked = await walk()
    lead = 2 + TABS.length + 1
    expect(walked.slice(0, lead).map(name)).toEqual(['Exit', 'Reconnect', ...TABS, 'Dismiss'])
    expect(screen.getByRole('banner', { name: 'Run strip' }).contains(walked[0])).toBe(true)
    expect(screen.getByLabelText('Lifecycle banner').contains(walked[1])).toBe(true)
    expect(walked.slice(2, 2 + TABS.length).every((el) => screen.getByRole('tablist', { name: 'Sections' }).contains(el))).toBe(true)
    expect(screen.getByRole('status', { name: 'Link notice' }).contains(walked[lead - 1])).toBe(true)
    expectSectionLast(walked, lead)
    expect(walked.slice(lead).map(name)).toEqual(liveSection.map(name))

    // Shift+Tab from the first stop of the section lands on Dismiss, then on the Flows tab.
    ;(walked[lead] as HTMLElement).focus()
    await user.tab({ shift: true })
    expect(screen.getByRole('button', { name: 'Dismiss' })).toHaveFocus()
    await user.tab({ shift: true })
    expect(screen.getByRole('tab', { name: /Flows$/ })).toHaveFocus()
    session.stop()
  })

  it('stays on Flows through a world reset', async () => {
    const user = userEvent.setup()
    const { session, es } = await openApp()
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toBeInTheDocument())
    es.emit({ event: 'world_restarted', seq: 1, data: { world_generation: 1, tick_id: 0, snapshot: makeSnapshot({ world_generation: 1, tick_id: 0 }) } })
    await waitFor(() => expect(session.getState().worldGeneration).toBe(1))
    await settle()
    // The primary section stays where the operator left it.
    expect(selectedSections()).toEqual(['8 Flows'])
    expect(session.getState().ui.section).toBe('flows')
    expect(hopControl()).toBeInTheDocument()
    expect(screen.getByTestId('run-tick')).toHaveTextContent(/^0$/)
    session.stop()
  })

  it('opens Flows on key 8 before any snapshot has been received, and says that no world is loaded', async () => {
    const user = userEvent.setup()
    const server = createServer()
    server.down = new Error('connection refused')
    const session = newSession(server)
    render(<App session={session} />)
    await settle()
    expect(session.getState().snapshot).toBeNull()

    const errors: Event[] = []
    const onError = (ev: Event) => {
      ev.preventDefault()
      errors.push(ev)
    }
    window.addEventListener('error', onError)
    try {
      await user.keyboard('8')
      await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
      // Spec 60 §Empty and offline: "With no snapshot, the section says that
      // no world is loaded."
      expect(content()).toHaveTextContent(/no world is loaded/i)
      await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
      await user.keyboard('1')
      await waitFor(() => expect(selectedSections()).toEqual(['1 World']))
      await user.keyboard('8')
      await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    } finally {
      window.removeEventListener('error', onError)
    }
    expect(errors).toHaveLength(0)
    expect(sectionTabs()).toHaveLength(8)
    session.stop()
  })

  it('opens the list of a flow from Flows, and key 8 returns to the diagram as it was', async () => {
    // Spec 60 §Neighborhood flows, Clicks: a money edge opens Accounts /
    // Movements with the tick range set to that tick. The shell shows the
    // section, the sub-tab and the filter boxes the session navigated to.
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toBeInTheDocument())
    session.setFlowHops(2)
    await fitAnswered(session)
    const flows = session.getState().flows

    session.openFlow('money', 5)
    await waitFor(() => expect(selectedSections()).toEqual(['4 Accounts']))
    expect(session.getState().ui.subtab.accounts).toBe('movements')
    expectSubtabBarAgrees('accounts', 'movements')
    expect((filterBar('Accounts filters').getByLabelText('Tick from') as HTMLInputElement).value).toBe('5')
    expect((filterBar('Accounts filters').getByLabelText('Tick to') as HTMLInputElement).value).toBe('5')
    expect(screen.getByRole('button', { name: 'Clear filters' })).toBeEnabled()
    // Spec 60 §In-app links: a navigation moves focus to the destination list.
    await waitFor(() => expect(screen.getByRole('listbox', { name: 'Accounts movements' })).toHaveFocus())
    expect(hopControl()).not.toBeInTheDocument()
    expect(screen.queryByRole('status', { name: 'Link notice' })).not.toBeInTheDocument()

    await user.keyboard('8')
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    expect(session.getState().flows).toBe(flows)
    expect(hopControl()).toHaveTextContent('2')

    session.openFlow('messages', 5, { intentId: 'Spend-Clearing' })
    await waitFor(() => expect(selectedSections()).toEqual(['2 Pipeline']))
    expect((filterBar('Pipeline filters').getByLabelText('Text') as HTMLInputElement).value).toBe('Spend-Clearing')
    expect((filterBar('Pipeline filters').getByLabelText('Tick from') as HTMLInputElement).value).toBe('5')
    expect((filterBar('Pipeline filters').getByLabelText('Tick to') as HTMLInputElement).value).toBe('5')
    await waitFor(() => expect(screen.getByRole('listbox', { name: 'Pipeline events' })).toHaveFocus())
    // The list has focus, not the Text box that carries the intent id: 8 is
    // a section key again.
    await user.keyboard('8')
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    expect(session.getState().flows).toBe(flows)

    session.openFlow('settlement', 5)
    await waitFor(() => expect(selectedSections()).toEqual(['3 Books']))
    expectSubtabBarAgrees('books', 'movements')
    expect((filterBar('Books filters').getByLabelText('Tick from') as HTMLInputElement).value).toBe('5')
    expect((filterBar('Books filters').getByLabelText('Tick to') as HTMLInputElement).value).toBe('5')
    await waitFor(() => expect(screen.getByRole('listbox', { name: 'Books movements' })).toHaveFocus())
    await user.keyboard('8')
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    expect(session.getState().flows).toBe(flows)
    expect(hopControl()).toHaveTextContent('2')
    session.stop()
  })
})

describe('App shell: Open in Flows (handoff 103 criterion 8; spec 60 §Open in Flows)', () => {
  beforeEach(() => MockEventSource.reset())
  /** Decrease, then increase. */
  const hopButtons = () => within(hopControl() as HTMLElement).getAllByRole('button')

  it('switches the shell to Flows with the named node as the focus, from every other section', async () => {
    const user = userEvent.setup()
    const { session, server } = await openApp()
    const posts = () => server.calls.filter((c) => c.method === 'POST')
    const opens: [string, () => boolean, { kind: string; id: string }][] = [
      ['1', () => session.openInFlows({ kind: 'vendor', id: 'v_scheme' }), { kind: 'vendor', id: 'v_scheme' }],
      ['2', () => session.openProductInFlows('p_card'), { kind: 'product', id: 'p_card' }],
      ['3', () => session.openProductInFlows('p_scheme'), { kind: 'product', id: 'p_scheme' }],
      ['4', () => session.openIdInFlows('pop_a'), { kind: 'pop', id: 'pop_a' }],
      ['5', () => session.openPartyInFlows('MAL_X'), { kind: 'mal', id: 'MAL_X' }],
      ['6', () => session.openPartyInFlows('v_issuer'), { kind: 'vendor', id: 'v_issuer' }],
      ['7', () => session.openPartyInFlows('pop_a'), { kind: 'pop', id: 'pop_a' }],
    ]
    for (const [key, open, focus] of opens) {
      await user.keyboard(key)
      await waitFor(() => expect(session.getState().ui.section).toBe(IDS[Number(key) - 1]))
      expect(hopControl()).not.toBeInTheDocument()
      expect(open(), key).toBe(true)
      await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
      expect(session.getState().flows.focus).toEqual(focus)
      // The hop count is the default until the operator sets one in Flows.
      await waitFor(() => expect(hopControl()).toHaveTextContent('1'))
      // The view is fitted on the new focus, and keyboard focus is in Flows
      // (spec 60 §In-app links: a navigation moves focus to where it leads).
      await fitAnswered(session)
      await waitFor(() => expect(content().contains(document.activeElement)).toBe(true))
      expect(screen.queryByRole('status', { name: 'Link notice' })).not.toBeInTheDocument()
    }
    // Client state: nothing was sent.
    expect(posts()).toEqual([])
    session.stop()
  })

  it('keeps the hop count the operator set in Flows', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('8')
    await waitFor(() => expect(hopControl()).toHaveTextContent('1'))
    await user.click(hopButtons()[1])
    await user.click(hopButtons()[1])
    await waitFor(() => expect(hopControl()).toHaveTextContent('3'))
    await user.keyboard('4')
    await waitFor(() => expect(hopControl()).not.toBeInTheDocument())
    expect(session.openProductInFlows('p_scheme')).toBe(true)
    await waitFor(() => expect(hopControl()).toHaveTextContent('3'))
    expect(session.getState().flows).toMatchObject({ focus: { kind: 'product', id: 'p_scheme' }, hops: 3 })
    session.stop()
  })

  it('an id the snapshot does not carry leaves the operator where they are and says so', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    await user.keyboard('4')
    await waitFor(() => expect(selectedSections()).toEqual(['4 Accounts']))
    const ui = session.getState().ui
    const flows = session.getState().flows
    for (const open of [
      () => session.openInFlows({ kind: 'product', id: 'p_not_there' }),
      () => session.openProductInFlows('p_not_there'),
      () => session.openPartyInFlows('p_not_there'),
      () => session.openIdInFlows('p_not_there'),
    ]) {
      expect(open()).toBe(false)
      const status = await screen.findByRole('status', { name: 'Link notice' })
      expect(status).toHaveTextContent('p_not_there is not in the snapshot')
      expect(selectedSections()).toEqual(['4 Accounts'])
      expect(session.getState().ui).toBe(ui)
      expect(session.getState().flows).toBe(flows)
      expect(hopControl()).not.toBeInTheDocument()
      // The sentence stands between the section tabs and the section.
      expect(before(screen.getByRole('tablist', { name: 'Sections' }), status)).toBe(true)
      expect(before(status, content())).toBe(true)
      session.dismissLinkNotice()
      await waitFor(() => expect(screen.queryByRole('status', { name: 'Link notice' })).not.toBeInTheDocument())
    }
    // A link that does open Flows takes the sentence away.
    session.openPartyInFlows('p_not_there')
    await screen.findByRole('status', { name: 'Link notice' })
    expect(session.openPartyInFlows('pop_a')).toBe(true)
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    expect(screen.queryByRole('status', { name: 'Link notice' })).not.toBeInTheDocument()
    session.stop()
  })

  it('key 8 after Open in Flows changes nothing, and the keys 1–7 leave Flows as before', async () => {
    const user = userEvent.setup()
    const { session } = await openApp()
    expect(session.openPartyInFlows('pop_a')).toBe(true)
    await waitFor(() => expect(selectedSections()).toEqual(['8 Flows']))
    await fitAnswered(session)
    // Keyboard focus is on the diagram, not in a box: the digits are section keys.
    await waitFor(() => expect(content().contains(document.activeElement)).toBe(true))
    const held = session.getState()
    await user.keyboard('8')
    await settle()
    expect(session.getState()).toBe(held)
    await user.keyboard('3')
    await waitFor(() => expect(selectedSections()).toEqual(['3 Books']))
    expect(session.getState().flows).toBe(held.flows)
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
    for (const key of KEYS) {
      await user.keyboard(key)
      expect(selectedSections()).toEqual([`${key} ${LABELS[Number(key) - 1]}`])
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

    for (const key of KEYS) {
      await user.keyboard(key)
      await settle(2)
      expect(session.getState().ui.section).toBe(IDS[Number(key) - 1])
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
    // Eight section tabs after handoff 95: Flows is reached after Logs.
    expect(TABS).toEqual(['1 World', '2 Pipeline', '3 Books', '4 Accounts', '5 Obligations', '6 Messages', '7 Logs', '8 Flows'])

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
    // Handoff 103: Pipeline offers `Open in Flows` for the product of the
    // selected intent. It is one more stop, after the list whose selected
    // line it acts on; every other stop is where it was.
    const isFlowLink = (text: string) => text === 'Open in Flows' || text.startsWith('Open in Flows:')
    const withoutFlowLink = (texts: string[]) => {
      const stops = texts.filter(isFlowLink)
      expect(stops).toHaveLength(1)
      expect(texts.findIndex(isFlowLink)).toBeGreaterThan(texts.indexOf('Pipeline events'))
      return texts.filter((text) => !isFlowLink(text))
    }
    let walked = await walk()
    expect(withoutFlowLink(walked.map(name))).toEqual(liveOrder)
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
    expect(withoutFlowLink(names)).toEqual(['Exit', 'Reconnect', ...TABS, 'Live', ...FILTERS, 'Pipeline events', 'Pipeline detail'])
    expect(screen.getByRole('banner', { name: 'Run strip' }).contains(walked[0])).toBe(true)
    expect(screen.getByLabelText('Lifecycle banner').contains(walked[1])).toBe(true)
    expect(walked.slice(2, 2 + TABS.length).every((el) => screen.getByRole('tablist', { name: 'Sections' }).contains(el))).toBe(true)
    expect(walked.slice(2 + TABS.length).every((el) => content().contains(el))).toBe(true)

    // And back: Shift+Tab returns to the stop before the detail pane.
    await user.tab({ shift: true })
    expect(walked[walked.length - 2]).toHaveFocus()
    expect(content().contains(document.activeElement)).toBe(true)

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
    expect(withoutFlowLink(walked.map(name))).toEqual(liveOrder)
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

    for (const key of KEYS) {
      await user.keyboard(key)
      await settle(2)
      expect(session.getState().ui.section).toBe(IDS[Number(key) - 1])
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
