// The Focus control of Flows (handoff 103 criteria 1 and 2; spec 60 §Flows
// navigation, layout and layer names, Focus; ADR-0011 decision 11). The
// control is rendered on a session built with the mocked fetch and
// EventSource. "The default world" is `src/test/default-world.json`, captured
// from the engine on the default config; what the list must hold is computed
// here from that snapshot, not with the control's own helpers. Other ids are
// fixture data of an invented world.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { buildGraph, neighborhood, nodeKey, resolveFocus } from '../flows'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { defaultWorld } from '../test/defaultWorld'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, settle } from '../test/harness'
import type { FlowNodeRef, ProductSnap, Snapshot, VendorSnap } from '../types'
import { FocusPicker } from './FocusPicker'

const DEFAULT_WORLD = defaultWorld().snapshot

/** The vendors of a fixture snapshot, which always has some. */
const vendorsOf = (snapshot: Snapshot) => snapshot.vendors as Record<string, VendorSnap>
const productsOf = (vendor: VendorSnap) => vendor.products as Record<string, ProductSnap>

// ---------------------------------------------------------------- what the snapshot holds

interface Entry {
  key: string
  kind: FlowNodeRef['kind']
  id: string
  label: string
}

/** Every vendor, product, Pop and `MAL` of a snapshot, in snapshot order,
 *  read from the snapshot's own fields. */
function entriesOf(snapshot: Snapshot): Record<'Vendors' | 'Products' | 'Pops' | 'MAL', Entry[]> {
  const vendors = Object.entries(snapshot.vendors ?? {})
  const entry = (kind: Entry['kind'], id: string, label: unknown): Entry => ({
    key: `${kind}:${id}`,
    kind,
    id,
    label: typeof label === 'string' && label !== '' ? label : id,
  })
  return {
    Vendors: vendors.map(([id, vendor]) => entry('vendor', id, vendor.vendor_label)),
    Products: vendors.flatMap(([, vendor]) =>
      Object.entries(vendor.products ?? {}).map(([id, product]) => entry('product', id, product.product_label)),
    ),
    Pops: Object.entries(snapshot.pops ?? {}).map(([id, pop]) => entry('pop', id, pop.pop_label)),
    MAL: snapshot.mal?.mal_id ? [entry('mal', String(snapshot.mal.mal_id), snapshot.mal.mal_label)] : [],
  }
}

const HEADINGS = ['Vendors', 'Products', 'Pops', 'MAL'] as const

function allEntries(snapshot: Snapshot): Entry[] {
  const groups = entriesOf(snapshot)
  return HEADINGS.flatMap((heading) => groups[heading])
}

/** The entries a typed text keeps: label or id contains it, ignoring case. */
function matching(snapshot: Snapshot, typed: string): Entry[] {
  const needle = typed.toLowerCase()
  return allEntries(snapshot).filter((item) => item.label.toLowerCase().includes(needle) || item.id.toLowerCase().includes(needle))
}

const shownText = (item: Entry): string => (item.label === item.id ? item.id : `${item.label} (${item.id})`)

// ---------------------------------------------------------------- mounting

async function mount(snapshot: Snapshot = DEFAULT_WORLD) {
  const server = createServer({ snapshot, records: [] })
  const { session, es } = await connect(server)
  render(
    <SessionContext.Provider value={session}>
      <FocusPicker />
      <button type="button">Elsewhere</button>
    </SessionContext.Provider>,
  )
  await act(async () => {
    await settle()
  })
  return { server, session, es, user: userEvent.setup() }
}

// ---------------------------------------------------------------- reading the control

const box = () => screen.getByRole<HTMLInputElement>('combobox', { name: 'Focus' })
const list = () => screen.getByRole('listbox', { name: 'Focus' })
const options = () => within(list()).queryAllByRole('option')
const optionKeys = () => options().map((option) => option.getAttribute('data-node-key'))
const option = (key: string): HTMLElement => {
  const found = options().find((item) => item.getAttribute('data-node-key') === key)
  if (!found) throw new Error(`no entry ${key}`)
  return found
}
const activeKey = (): string | null => {
  const id = box().getAttribute('aria-activedescendant')
  return id ? (document.getElementById(id)?.getAttribute('data-node-key') ?? null) : null
}

/** The headings shown, each with the keys of its entries, in DOM order. */
function shownGroups(): [string, (string | null)[]][] {
  return within(list())
    .queryAllByRole('group')
    .map((group) => [
      group.getAttribute('aria-label') as string,
      within(group)
        .getAllByRole('option')
        .map((item) => item.getAttribute('data-node-key')),
    ])
}

/** The canvas fitted the view: the session's fit request is answered. */
function fitDone(session: Session) {
  act(() => session.setFlowView(session.getState().flows.view))
  expect(session.getState().flows.fitPending).toBe(false)
}

/** Whether the diagram shows a node now: it is in the neighborhood of the
 *  focus in force at the current hop count. */
function onScreen(session: Session, key: string): boolean {
  const state = session.getState()
  const focus = resolveFocus(state.snapshot, state.flows.focus) as FlowNodeRef
  return neighborhood(buildGraph(state.snapshot), focus, state.flows.hops)?.shown.has(key) ?? false
}

beforeEach(() => {
  MockEventSource.reset()
})

// ---------------------------------------------------------------- criterion 1

describe('Focus lists the whole snapshot (criterion 1)', () => {
  it('the default world has the vendors, products, Pop and MAL this test reads from its snapshot', () => {
    const groups = entriesOf(DEFAULT_WORLD)
    expect(groups.Vendors.length).toBeGreaterThan(1)
    expect(groups.Products.length).toBeGreaterThan(1)
    expect(groups.Pops.length).toBeGreaterThan(0)
    expect(groups.MAL).toHaveLength(1)
  })

  it('closed, it is a labelled text box that shows the current focus as label and id', async () => {
    await mount()
    const first = entriesOf(DEFAULT_WORLD).Vendors[0]
    expect(first.label).not.toBe(first.id)
    expect(screen.getByText('Focus')).toBeVisible()
    expect(box()).toHaveValue(`${first.label} (${first.id})`)
    expect(box()).toBeEnabled()
    expect(box()).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('opened, it lists exactly every vendor, product, Pop and MAL under the four headings, in snapshot order', async () => {
    const { user } = await mount()
    await user.click(box())
    const expected = entriesOf(DEFAULT_WORLD)
    expect(shownGroups()).toEqual(HEADINGS.map((heading) => [heading, expected[heading].map((item) => item.key)]))
    expect(options()).toHaveLength(allEntries(DEFAULT_WORLD).length)
  })

  it('each entry shows the label and the id', async () => {
    const { user } = await mount()
    await user.click(box())
    for (const item of allEntries(DEFAULT_WORLD)) {
      expect(item.label).not.toBe(item.id)
      const entry = option(item.key)
      expect(entry).toHaveTextContent(item.label)
      expect(entry).toHaveTextContent(item.id)
      expect(entry).toHaveAccessibleName(`${item.label} ${item.id}`)
    }
  })

  it('a node with no label of its own is shown by its id, once', async () => {
    const snapshot = makeSnapshot()
    delete vendorsOf(snapshot).v_issuer.vendor_label
    const { user } = await mount(snapshot)
    expect(box()).toHaveValue('v_issuer')
    await user.click(box())
    expect(option('vendor:v_issuer').textContent).toBe('v_issuer')
  })

  it('keyboard focus opens the list too, with the text selected so typing replaces it', async () => {
    const { user } = await mount()
    await user.tab()
    expect(box()).toHaveFocus()
    expect(box()).toHaveAttribute('aria-expanded', 'true')
    expect(options()).toHaveLength(allEntries(DEFAULT_WORLD).length)
    expect(box().selectionStart).toBe(0)
    expect(box().selectionEnd).toBe(box().value.length)
    await user.keyboard('a')
    expect(box()).toHaveValue('a')
  })

  it('a click opens the list with the text selected, though the press puts the caret where it lands', async () => {
    const { user } = await mount()
    // A press in the middle of the text. A browser puts the caret there after
    // the focus event; the test library does not, so the test does.
    await user.pointer({ keys: '[MouseLeft>]', target: box() })
    expect(box()).toHaveFocus()
    act(() => box().setSelectionRange(5, 5))
    await user.pointer({ keys: '[/MouseLeft]', target: box() })
    expect(box()).toHaveAttribute('aria-expanded', 'true')
    expect(box().selectionStart).toBe(0)
    expect(box().selectionEnd).toBe(box().value.length)
  })

  it('a click on the box after a choice selects the text again once the click is over, so typing replaces it', async () => {
    const { user } = await mount()
    const target = entriesOf(DEFAULT_WORLD).Vendors[1]
    await user.click(box())
    await user.click(option(target.key))
    expect(box()).toHaveValue(shownText(target))
    expect(box()).toHaveFocus()
    // The box still has the keyboard. A browser undoes a selection made
    // during the click on it: the caret ends where the press was. The test
    // library does not, so the test collapses the selection after the click.
    // (The press and the click are sent in one go, so that the select that
    // follows the click has not run yet when the selection is collapsed.)
    fireEvent.mouseDown(box())
    fireEvent.mouseUp(box())
    fireEvent.click(box())
    expect(box()).toHaveAttribute('aria-expanded', 'true')
    act(() => box().setSelectionRange(box().value.length, box().value.length))
    await act(async () => {
      await new Promise((done) => setTimeout(done, 0))
    })
    expect(box().selectionStart).toBe(0)
    expect(box().selectionEnd).toBe(box().value.length)
    await user.keyboard('beta')
    expect(box()).toHaveValue('beta')
    expect(optionKeys()).toEqual(matching(DEFAULT_WORLD, 'beta').map((item) => item.key))
  })

  it('a key that arrives before the click is over still replaces the focus text', async () => {
    const { user } = await mount()
    const target = entriesOf(DEFAULT_WORLD).Vendors[1]
    await user.click(box())
    await user.click(option(target.key))
    fireEvent.mouseDown(box())
    fireEvent.mouseUp(box())
    fireEvent.click(box())
    // The browser has collapsed the selection and the select that follows the
    // click has not run yet: the key comes first.
    act(() => box().setSelectionRange(box().value.length, box().value.length))
    fireEvent.keyDown(box(), { key: 'b' })
    expect(box().selectionStart).toBe(0)
    expect(box().selectionEnd).toBe(box().value.length)
    await user.keyboard('beta')
    expect(box()).toHaveValue('beta')
  })

  it('text typed straight after the click is kept: the later select does not replace it', async () => {
    const { user } = await mount()
    await user.click(box())
    await user.keyboard('al')
    await act(async () => {
      await new Promise((done) => setTimeout(done, 0))
    })
    expect(box()).toHaveValue('al')
    expect(box().selectionStart).toBe(2)
    await user.keyboard('p')
    expect(box()).toHaveValue('alp')
  })

  it('choosing by click a node that is not on screen sets the focus and asks for a fit', async () => {
    const { user, session } = await mount()
    const target = entriesOf(DEFAULT_WORLD).Products.find((item) => !onScreen(session, item.key)) as Entry
    expect(target).toBeDefined()
    expect(onScreen(session, target.key)).toBe(false)
    fitDone(session)

    await user.click(box())
    await user.click(option(target.key))

    expect(session.getState().flows.focus).toEqual({ kind: 'product', id: target.id })
    expect(session.getState().flows.fitPending).toBe(true)
    expect(onScreen(session, target.key)).toBe(true)
    // The list is closed and the box shows the new focus.
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(box()).toHaveAttribute('aria-expanded', 'false')
    expect(box()).toHaveValue(shownText(target))
    expect(box()).toHaveFocus()
  })

  it('choosing keeps the hop count', async () => {
    const { user, session } = await mount()
    act(() => session.setFlowHops(3))
    const pop = entriesOf(DEFAULT_WORLD).Pops[0]
    await user.click(box())
    await user.click(option(pop.key))
    expect(session.getState().flows.focus).toEqual({ kind: 'pop', id: pop.id })
    expect(session.getState().flows.hops).toBe(3)
  })

  it('a Pop and MAL are chosen as that kind', async () => {
    const { user, session } = await mount()
    const mal = entriesOf(DEFAULT_WORLD).MAL[0]
    await user.click(box())
    await user.click(option(mal.key))
    expect(session.getState().flows.focus).toEqual({ kind: 'mal', id: mal.id })
    expect(box()).toHaveValue(shownText(mal))
  })

  it('choosing the entry that is already the focus still asks for a fit', async () => {
    const { user, session } = await mount()
    const first = entriesOf(DEFAULT_WORLD).Vendors[0]
    fitDone(session)
    const setFlowFocus = vi.spyOn(session, 'setFlowFocus')

    await user.click(box())
    expect(option(first.key)).toHaveAttribute('aria-selected', 'true')
    await user.click(option(first.key))

    expect(setFlowFocus).toHaveBeenCalledWith({ kind: 'vendor', id: first.id })
    expect(session.getState().flows.fitPending).toBe(true)
    expect(resolveFocus(session.getState().snapshot, session.getState().flows.focus)).toEqual({ kind: 'vendor', id: first.id })
    expect(box()).toHaveValue(shownText(first))
  })

  it('with no snapshot it is disabled and empty', async () => {
    const session = newSession(createServer())
    render(
      <SessionContext.Provider value={session}>
        <FocusPicker />
      </SessionContext.Provider>,
    )
    expect(session.getState().snapshot).toBeNull()
    expect(box()).toBeDisabled()
    expect(box()).toHaveValue('')
    expect(box()).toHaveAttribute('aria-expanded', 'false')
    await userEvent.setup().click(box())
    expect(screen.queryByRole('listbox')).toBeNull()
  })
})

// ---------------------------------------------------------------- criterion 2

describe('typing filters the list (criterion 2)', () => {
  it('part of a label, in another letter case, keeps the entries whose label or id contains it', async () => {
    const { user } = await mount()
    const typed = 'REPAID CA'
    const expected = matching(DEFAULT_WORLD, typed)
    // Found in labels only, and not in every entry.
    expect(expected.length).toBeGreaterThan(0)
    expect(expected.length).toBeLessThan(allEntries(DEFAULT_WORLD).length)
    expect(expected.every((item) => item.label.toLowerCase().includes(typed.toLowerCase()) && !item.label.includes(typed))).toBe(true)
    expect(expected.some((item) => item.id.toLowerCase().includes(typed.toLowerCase()))).toBe(false)

    await user.click(box())
    await user.keyboard(typed)
    expect(box()).toHaveValue(typed)
    expect(optionKeys()).toEqual(expected.map((item) => item.key))
  })

  it('part of an id, in upper case, keeps the entries whose id contains it; a heading with no entry left is not shown', async () => {
    const { user } = await mount()
    const typed = '_ROW'
    const expected = matching(DEFAULT_WORLD, typed)
    // Found in ids only, and only among the vendors.
    expect(expected.length).toBeGreaterThan(1)
    expect(expected.every((item) => item.kind === 'vendor' && item.id.includes(typed.toLowerCase()))).toBe(true)
    expect(expected.some((item) => item.label.toLowerCase().includes(typed.toLowerCase()))).toBe(false)

    await user.click(box())
    await user.keyboard(typed)
    expect(shownGroups()).toEqual([['Vendors', expected.map((item) => item.key)]])
  })

  it('a text found in labels and in ids keeps both kinds of match, in snapshot order under their headings', async () => {
    const { user } = await mount()
    const expected = matching(DEFAULT_WORLD, 'aLpHa')
    expect(new Set(expected.map((item) => item.kind)).size).toBeGreaterThan(1)
    await user.click(box())
    await user.keyboard('aLpHa')
    expect(optionKeys()).toEqual(expected.map((item) => item.key))
    const groups = entriesOf(DEFAULT_WORLD)
    const kept = new Set(expected.map((item) => item.key))
    expect(shownGroups().map(([heading]) => heading)).toEqual(HEADINGS.filter((heading) => groups[heading].some((item) => kept.has(item.key))))
  })

  it('emptying the text shows every entry again', async () => {
    const { user } = await mount()
    await user.click(box())
    await user.keyboard('beta')
    expect(options().length).toBeLessThan(allEntries(DEFAULT_WORLD).length)
    await user.clear(box())
    expect(box()).toHaveValue('')
    expect(optionKeys()).toEqual(allEntries(DEFAULT_WORLD).map((item) => item.key))
  })

  it('choosing a filtered entry by click sets the focus to a node that was not on screen', async () => {
    const { user, session } = await mount()
    const target = entriesOf(DEFAULT_WORLD).Products.find((item) => !onScreen(session, item.key)) as Entry
    expect(onScreen(session, target.key)).toBe(false)
    fitDone(session)

    await user.click(box())
    await user.keyboard(target.id.slice(2).toUpperCase())
    expect(optionKeys()).toEqual([target.key])
    await user.click(option(target.key))

    expect(session.getState().flows.focus).toEqual({ kind: 'product', id: target.id })
    expect(session.getState().flows.fitPending).toBe(true)
    expect(box()).toHaveValue(shownText(target))
  })

  it('choosing a filtered entry by keyboard: Down, Down, Enter', async () => {
    const { user, session } = await mount()
    const expected = matching(DEFAULT_WORLD, 'BETA')
    expect(expected.length).toBeGreaterThan(1)
    const target = expected[1]
    expect(onScreen(session, target.key)).toBe(false)
    fitDone(session)

    await user.tab()
    await user.keyboard('BETA')
    expect(optionKeys()).toEqual(expected.map((item) => item.key))
    expect(activeKey()).toBeNull()
    await user.keyboard('{ArrowDown}')
    expect(activeKey()).toBe(expected[0].key)
    await user.keyboard('{ArrowDown}')
    expect(activeKey()).toBe(target.key)
    await user.keyboard('{Enter}')

    expect(session.getState().flows.focus).toEqual({ kind: target.kind, id: target.id })
    expect(session.getState().flows.fitPending).toBe(true)
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(box()).toHaveValue(shownText(target))
  })

  it('Enter chooses the only entry left when none is marked', async () => {
    const { user, session } = await mount()
    const target = entriesOf(DEFAULT_WORLD).Pops[0]
    expect(matching(DEFAULT_WORLD, target.id.toUpperCase())).toEqual([target])
    await user.tab()
    await user.keyboard(target.id.toUpperCase())
    expect(activeKey()).toBeNull()
    await user.keyboard('{Enter}')
    expect(session.getState().flows.focus).toEqual({ kind: 'pop', id: target.id })
  })

  it('Enter chooses nothing while several entries are left and none is marked', async () => {
    const { user, session } = await mount()
    const setFlowFocus = vi.spyOn(session, 'setFlowFocus')
    await user.tab()
    await user.keyboard('beta{Enter}')
    expect(setFlowFocus).not.toHaveBeenCalled()
    expect(box()).toHaveAttribute('aria-expanded', 'true')
    expect(box()).toHaveValue('beta')
  })

  it('no entry left: the list says so in words, and Enter and the arrows choose nothing', async () => {
    const { user, session } = await mount()
    const setFlowFocus = vi.spyOn(session, 'setFlowFocus')
    expect(matching(DEFAULT_WORLD, 'no such node')).toEqual([])
    await user.click(box())
    await user.keyboard('no such node')
    expect(options()).toEqual([])
    expect(within(list()).queryAllByRole('group')).toEqual([])
    const words = screen.getByRole('status')
    expect(words).toHaveTextContent('No vendor, product, Pop or MAL matches "no such node".')
    expect(list()).not.toContainElement(words)
    await user.keyboard('{ArrowDown}{ArrowUp}{Home}{End}{Enter}')
    expect(activeKey()).toBeNull()
    expect(setFlowFocus).not.toHaveBeenCalled()
    expect(box()).toHaveAttribute('aria-expanded', 'true')
  })

  it('the typed text is matched as typed: a label with a space in it is found by both words', async () => {
    const { user } = await mount()
    const spaced = allEntries(DEFAULT_WORLD).find((item) => item.label.includes(' ')) as Entry
    await user.click(box())
    await user.keyboard(spaced.label.toUpperCase())
    expect(optionKeys()).toContain(spaced.key)
  })
})

// ---------------------------------------------------------------- keys

describe('keys', () => {
  it('Down and Up move through the shown entries across the headings and wrap at the ends; Home and End go to the first and last', async () => {
    const { user } = await mount()
    const all = allEntries(DEFAULT_WORLD).map((item) => item.key)
    const lastVendor = entriesOf(DEFAULT_WORLD).Vendors.length - 1
    await user.tab()
    expect(activeKey()).toBeNull()

    await user.keyboard('{ArrowDown}')
    expect(activeKey()).toBe(all[0])
    // From the last vendor to the first product: the next heading.
    for (let step = 0; step < lastVendor; step++) await user.keyboard('{ArrowDown}')
    expect(activeKey()).toBe(all[lastVendor])
    await user.keyboard('{ArrowDown}')
    expect(activeKey()).toBe(entriesOf(DEFAULT_WORLD).Products[0].key)

    await user.keyboard('{End}')
    expect(activeKey()).toBe(all[all.length - 1])
    await user.keyboard('{ArrowDown}')
    expect(activeKey()).toBe(all[0])
    await user.keyboard('{ArrowUp}')
    expect(activeKey()).toBe(all[all.length - 1])
    await user.keyboard('{ArrowUp}')
    expect(activeKey()).toBe(all[all.length - 2])
    await user.keyboard('{Home}')
    expect(activeKey()).toBe(all[0])
  })

  it('Up with no entry marked goes to the last one', async () => {
    const { user } = await mount()
    const all = allEntries(DEFAULT_WORLD)
    await user.tab()
    await user.keyboard('{ArrowUp}')
    expect(activeKey()).toBe(all[all.length - 1].key)
  })

  it('the marked entry is named by aria-activedescendant and marked for the eye; typing unmarks it', async () => {
    const { user } = await mount()
    await user.tab()
    await user.keyboard('{ArrowDown}{ArrowDown}')
    const marked = options().filter((item) => item.hasAttribute('data-active'))
    expect(marked).toHaveLength(1)
    expect(box()).toHaveAttribute('aria-activedescendant', marked[0].id)
    expect(marked[0].id).not.toBe('')
    await user.keyboard('a')
    expect(box()).not.toHaveAttribute('aria-activedescendant')
    expect(options().filter((item) => item.hasAttribute('data-active'))).toEqual([])
  })

  it('Escape closes, puts the current focus back and chooses nothing', async () => {
    const { user, session } = await mount()
    const setFlowFocus = vi.spyOn(session, 'setFlowFocus')
    const before = box().value
    await user.click(box())
    await user.keyboard('beta{ArrowDown}')
    expect(box()).toHaveValue('beta')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(box()).toHaveAttribute('aria-expanded', 'false')
    expect(box()).not.toHaveAttribute('aria-activedescendant')
    expect(box()).toHaveValue(before)
    expect(box()).toHaveFocus()
    expect(setFlowFocus).not.toHaveBeenCalled()
    expect(session.getState().flows.focus).toBeNull()
  })

  it('after Escape the keyboard is still in the box: Down opens the whole list again, and so does typing', async () => {
    const { user } = await mount()
    await user.tab()
    await user.keyboard('beta{Escape}')
    await user.keyboard('{ArrowDown}')
    expect(box()).toHaveAttribute('aria-expanded', 'true')
    expect(options()).toHaveLength(allEntries(DEFAULT_WORLD).length)
    expect(activeKey()).toBeNull()
    await user.keyboard('{Escape}')
    // The focus text is selected, so the typed text replaces it.
    await user.keyboard('ALPHA')
    expect(box()).toHaveValue('ALPHA')
    expect(optionKeys()).toEqual(matching(DEFAULT_WORLD, 'alpha').map((item) => item.key))
  })

  it('Down on the closed box opens the list with the text selected again, wherever the caret was', async () => {
    const { user } = await mount()
    await user.tab()
    await user.keyboard('{Escape}')
    act(() => box().setSelectionRange(3, 3))
    await user.keyboard('{ArrowDown}')
    expect(box()).toHaveAttribute('aria-expanded', 'true')
    expect(box().selectionStart).toBe(0)
    expect(box().selectionEnd).toBe(box().value.length)
    expect(box().value.length).toBeGreaterThan(3)
  })

  it('after a choice, typing starts a new filter and a click opens the whole list', async () => {
    const { user } = await mount()
    const pop = entriesOf(DEFAULT_WORLD).Pops[0]
    await user.click(box())
    await user.click(option(pop.key))
    expect(screen.queryByRole('listbox')).toBeNull()
    await user.keyboard('beta')
    expect(box()).toHaveValue('beta')
    expect(optionKeys()).toEqual(matching(DEFAULT_WORLD, 'beta').map((item) => item.key))
    await user.keyboard('{Escape}')
    await user.click(box())
    expect(options()).toHaveLength(allEntries(DEFAULT_WORLD).length)
    expect(option(pop.key)).toHaveAttribute('aria-selected', 'true')
  })

  it('Tab leaves and closes without choosing', async () => {
    const { user, session } = await mount()
    const setFlowFocus = vi.spyOn(session, 'setFlowFocus')
    const before = box().value
    await user.tab()
    await user.keyboard('beta{ArrowDown}')
    await user.tab()
    expect(screen.getByRole('button', { name: 'Elsewhere' })).toHaveFocus()
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(box()).toHaveValue(before)
    expect(setFlowFocus).not.toHaveBeenCalled()
  })

  it('a click elsewhere closes without choosing', async () => {
    const { user, session } = await mount()
    const setFlowFocus = vi.spyOn(session, 'setFlowFocus')
    const before = box().value
    await user.click(box())
    await user.keyboard('beta{ArrowDown}')
    await user.click(screen.getByRole('button', { name: 'Elsewhere' }))
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(box()).toHaveValue(before)
    expect(setFlowFocus).not.toHaveBeenCalled()
  })

  it('the window losing the keyboard, and getting it back, leaves the open list and the typed text as they are', async () => {
    const { user } = await mount()
    await user.click(box())
    await user.keyboard('beta{ArrowDown}')
    const marked = activeKey()
    // Another window takes the keyboard: the box is sent a blur and is still
    // the active element of the page.
    fireEvent.blur(box())
    expect(document.activeElement).toBe(box())
    expect(box()).toHaveAttribute('aria-expanded', 'true')
    expect(box()).toHaveValue('beta')
    fireEvent.focus(box())
    expect(box()).toHaveAttribute('aria-expanded', 'true')
    expect(box()).toHaveValue('beta')
    expect(activeKey()).toBe(marked)
  })

  it('a press elsewhere closes the list even when the box is sent no blur', async () => {
    const { user, session } = await mount()
    const setFlowFocus = vi.spyOn(session, 'setFlowFocus')
    const before = box().value
    await user.click(box())
    await user.keyboard('beta')
    fireEvent.pointerDown(screen.getByRole('button', { name: 'Elsewhere' }))
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(box()).toHaveValue(before)
    expect(setFlowFocus).not.toHaveBeenCalled()
    // A press on the control itself is not a press elsewhere.
    await user.click(box())
    fireEvent.pointerDown(options()[0])
    expect(box()).toHaveAttribute('aria-expanded', 'true')
  })

  it('a press on the list keeps the keyboard in the text box', async () => {
    const { user } = await mount()
    await user.click(box())
    await user.pointer({ keys: '[MouseLeft>]', target: within(list()).getAllByRole('group')[0] })
    expect(box()).toHaveFocus()
    expect(box()).toHaveAttribute('aria-expanded', 'true')
  })
})

// ---------------------------------------------------------------- in the Flows section

/** The app on the default world with Flows open: the real shell, the real
 *  section and the real control. */
async function openFlows() {
  const server = createServer({ snapshot: DEFAULT_WORLD, records: [] })
  const { session } = await connect(server)
  render(<App session={session} />)
  const user = userEvent.setup()
  // The key `8` opens Flows: the shell's own key handler is at work.
  await user.keyboard('8')
  await act(async () => {
    await settle()
  })
  expect(session.getState().ui.section).toBe('flows')
  expect(screen.getByRole('tab', { name: /Flows$/ })).toHaveAttribute('aria-selected', 'true')
  return { server, session, user }
}

const diagram = () => screen.getByRole('region', { name: 'Neighborhood diagram' })
const drawnKeys = () => Array.from(diagram().querySelectorAll('[data-node]')).map((node) => node.getAttribute('data-node'))
const focusNodeKeys = () =>
  Array.from(diagram().querySelectorAll('[data-node][data-focus="true"]')).map((node) => node.getAttribute('data-node'))

describe('the Focus control in the Flows section (criteria 1 and 2)', () => {
  it('is among the controls of Flows, above the diagram, and shows the focus the diagram draws', async () => {
    await openFlows()
    const first = entriesOf(DEFAULT_WORLD).Vendors[0]
    expect(screen.getByTestId('flows-controls')).toContainElement(box())
    expect(box().compareDocumentPosition(diagram()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(box()).toHaveValue(shownText(first))
    expect(focusNodeKeys()).toEqual([first.key])
  })

  it('choosing a node the diagram does not draw draws that neighborhood with the node as the focus', async () => {
    const { user, session } = await openFlows()
    const hops = session.getState().flows.hops
    const target = entriesOf(DEFAULT_WORLD).Products.find((item) => !drawnKeys().includes(item.key)) as Entry
    expect(target).toBeDefined()
    const before = drawnKeys()
    expect(before).not.toContain(target.key)

    await user.click(box())
    // The list lies in the controls, not in the diagram: no entry is a node.
    expect(options()).toHaveLength(allEntries(DEFAULT_WORLD).length)
    await user.click(option(target.key))

    await waitFor(() => expect(focusNodeKeys()).toEqual([target.key]))
    expect(drawnKeys()).not.toEqual(before)
    // What is drawn is the neighborhood of the new focus at the hop count held.
    const shown = neighborhood(buildGraph(DEFAULT_WORLD), { kind: 'product', id: target.id }, hops)?.shown as Set<string>
    expect(new Set(drawnKeys())).toEqual(new Set(shown))
    expect(session.getState().flows.hops).toBe(hops)
    expect(box()).toHaveValue(shownText(target))
    expect(screen.queryByRole('listbox', { name: 'Focus' })).toBeNull()
  })

  it('typing part of an id in upper case and pressing Enter on the entry left does the same by keyboard', async () => {
    const { user } = await openFlows()
    const target = entriesOf(DEFAULT_WORLD).Products.find((item) => !drawnKeys().includes(item.key)) as Entry
    const typed = target.id.slice(2).toUpperCase()
    expect(matching(DEFAULT_WORLD, typed)).toEqual([target])

    await user.click(box())
    await user.keyboard(typed)
    expect(optionKeys()).toEqual([target.key])
    await user.keyboard('{Enter}')

    await waitFor(() => expect(focusNodeKeys()).toEqual([target.key]))
    expect(box()).toHaveValue(shownText(target))
    expect(box()).toHaveFocus()
  })

  it('a click on a shown node is shown by the control', async () => {
    const { user } = await openFlows()
    const first = entriesOf(DEFAULT_WORLD).Vendors[0]
    const other = drawnKeys().find((key) => key !== first.key) as string
    const entry = allEntries(DEFAULT_WORLD).find((item) => item.key === other) as Entry
    await user.click(within(diagram().querySelector(`[data-node="${other}"]`) as HTMLElement).getAllByRole('button')[0])
    await waitFor(() => expect(focusNodeKeys()).toEqual([other]))
    expect(box()).toHaveValue(shownText(entry))
    expect(screen.queryByRole('listbox', { name: 'Focus' })).toBeNull()
  })

  it('leaving Flows and returning draws the same control, ids included', async () => {
    const { user } = await openFlows()
    const shown = (box().closest('.focus-picker') as HTMLElement).outerHTML
    await user.keyboard('1')
    expect(screen.queryByRole('combobox', { name: 'Focus' })).toBeNull()
    await user.keyboard('8')
    await act(async () => {
      await settle()
    })
    expect((box().closest('.focus-picker') as HTMLElement).outerHTML).toBe(shown)
  })

  it('the keys 1–8 and Shift+arrows do not switch section or sub-tab while the text box has the keyboard', async () => {
    const { user, session } = await openFlows()
    const subtabs = { ...session.getState().ui.subtab }

    await user.click(box())
    await user.keyboard('12345678')
    expect(box()).toHaveValue('12345678')
    expect(session.getState().ui.section).toBe('flows')
    await user.keyboard('{Shift>}{ArrowLeft}{ArrowRight}{/Shift}')
    expect(session.getState().ui.section).toBe('flows')
    expect(session.getState().ui.subtab).toEqual(subtabs)
    expect(box()).toHaveFocus()
    expect(box()).toHaveAttribute('aria-expanded', 'true')

    // Out of the box the same key switches the section again.
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('tab', { name: /Flows$/ }))
    expect(box()).not.toHaveFocus()
    await user.keyboard('1')
    expect(session.getState().ui.section).toBe('world')
  })
})

// ---------------------------------------------------------------- ARIA

describe('the combobox and its list', () => {
  it('the text box names its list, says whether it is open and that the list filters', async () => {
    const { user } = await mount()
    expect(box()).toHaveAttribute('aria-autocomplete', 'list')
    expect(box()).toHaveAttribute('aria-expanded', 'false')
    expect(box()).not.toHaveAttribute('aria-activedescendant')
    const controls = box().getAttribute('aria-controls') as string
    expect(controls).toBeTruthy()

    await user.click(box())
    expect(box()).toHaveAttribute('aria-expanded', 'true')
    expect(list().id).toBe(controls)
    expect(screen.getAllByRole('listbox')).toHaveLength(1)
    expect(
      within(list())
        .getAllByRole('group')
        .map((group) => group.getAttribute('aria-label')),
    ).toEqual([...HEADINGS])
  })

  it('every entry carries aria-selected, true on the current focus only', async () => {
    const { user } = await mount()
    const all = allEntries(DEFAULT_WORLD)
    await user.click(box())
    expect(options().map((item) => item.getAttribute('aria-selected'))).toEqual(all.map((_, at) => (at === 0 ? 'true' : 'false')))

    const target = entriesOf(DEFAULT_WORLD).Products[1]
    await user.click(option(target.key))
    await user.click(box())
    expect(options().filter((item) => item.getAttribute('aria-selected') === 'true').map((item) => item.getAttribute('data-node-key'))).toEqual([
      target.key,
    ])
  })

  it('every entry has an id of its own that a filter does not change', async () => {
    const { user } = await mount()
    await user.click(box())
    const ids = new Map(options().map((item) => [item.getAttribute('data-node-key'), item.id]))
    expect(new Set(ids.values()).size).toBe(ids.size)
    await user.keyboard('beta')
    for (const item of options()) expect(item.id).toBe(ids.get(item.getAttribute('data-node-key')))
  })
})

// ---------------------------------------------------------------- ids that meet

describe('ids that two things carry', () => {
  it('a product id that is also a Pop id is listed once, as the Pop', async () => {
    const snapshot = makeSnapshot()
    vendorsOf(snapshot).v_issuer.products = {
      ...vendorsOf(snapshot).v_issuer.products,
      pop_a: { product_id: 'pop_a', product_label: 'A product with the id of a Pop' },
    }
    const { user, session } = await mount(snapshot)
    await user.click(box())
    expect(optionKeys().filter((key) => key?.endsWith(':pop_a'))).toEqual(['pop:pop_a'])
    expect(option('pop:pop_a')).toHaveTextContent('Pop A')
    expect(screen.queryByText('A product with the id of a Pop')).toBeNull()
    expect(shownGroups()).toEqual([
      ['Vendors', ['vendor:v_issuer', 'vendor:v_scheme']],
      ['Products', ['product:p_card', 'product:p_scheme']],
      ['Pops', ['pop:pop_a']],
      ['MAL', ['mal:MAL_X']],
    ])
    await user.click(option('pop:pop_a'))
    expect(session.getState().flows.focus).toEqual({ kind: 'pop', id: 'pop_a' })
  })

  it('a product id that is also the MAL id is listed once, as MAL', async () => {
    const snapshot = makeSnapshot()
    vendorsOf(snapshot).v_scheme.products = {
      ...vendorsOf(snapshot).v_scheme.products,
      MAL_X: { product_id: 'MAL_X', product_label: 'A product with the id of MAL' },
    }
    const { user } = await mount(snapshot)
    await user.click(box())
    expect(optionKeys().filter((key) => key?.endsWith(':MAL_X'))).toEqual(['mal:MAL_X'])
  })

  it('a vendor and a product with the same id are two entries, and each sets its own kind', async () => {
    const snapshot = makeSnapshot()
    snapshot.vendors = {
      ...snapshot.vendors,
      twin: { vendor_id: 'twin', vendor_label: 'Twin Vendor', operational: true, products: { twin: { product_id: 'twin', product_label: 'Twin Product' } } },
    }
    const { user, session } = await mount(snapshot)
    await user.click(box())
    await user.keyboard('TWIN')
    expect(shownGroups()).toEqual([
      ['Vendors', [nodeKey('vendor', 'twin')]],
      ['Products', [nodeKey('product', 'twin')]],
    ])

    await user.click(option('product:twin'))
    expect(session.getState().flows.focus).toEqual({ kind: 'product', id: 'twin' })
    expect(box()).toHaveValue('Twin Product (twin)')

    await user.keyboard('twin')
    await user.click(option('vendor:twin'))
    expect(session.getState().flows.focus).toEqual({ kind: 'vendor', id: 'twin' })
    expect(box()).toHaveValue('Twin Vendor (twin)')

    // Only the entry of the focused kind is the selected one.
    await user.click(box())
    expect(option('vendor:twin')).toHaveAttribute('aria-selected', 'true')
    expect(option('product:twin')).toHaveAttribute('aria-selected', 'false')
  })
})

// ---------------------------------------------------------------- a new snapshot

describe('a new snapshot while the list is open', () => {
  it('keeps the typed text and the open list, and updates the entries', async () => {
    const { user, es } = await mount(makeSnapshot({ last_event_seq: 10 }))
    await user.click(box())
    await user.keyboard('ONE')
    expect(optionKeys()).toEqual(['vendor:v_issuer', 'vendor:v_scheme', 'product:p_card'])
    await user.keyboard('{ArrowDown}{ArrowDown}')
    expect(activeKey()).toBe('vendor:v_scheme')

    // The next world state: one vendor more, and a label changed.
    const next = makeSnapshot({ tick_id: 6, last_event_seq: 11 })
    next.vendors = {
      ...next.vendors,
      v_new: { vendor_id: 'v_new', vendor_label: 'Newcomer One', operational: true, products: { p_new: { product_id: 'p_new', product_label: 'Fresh' } } },
    }
    productsOf(vendorsOf(next).v_issuer).p_card.product_label = 'Card Two'
    await act(async () => {
      es.emit({ event: 'state_snapshot', seq: 12, data: next })
      await settle()
    })

    expect(box()).toHaveValue('ONE')
    expect(box()).toHaveAttribute('aria-expanded', 'true')
    expect(optionKeys()).toEqual(['vendor:v_issuer', 'vendor:v_scheme', 'vendor:v_new'])
    // The marked entry is still there, so it stays marked.
    expect(activeKey()).toBe('vendor:v_scheme')
  })

  it('a world without a node drops its entry, and a marked entry that is gone is marked no more', async () => {
    const { user, es } = await mount(makeSnapshot({ last_event_seq: 10 }))
    await user.click(box())
    await user.keyboard('{End}')
    expect(activeKey()).toBe('mal:MAL_X')
    expect(optionKeys()).toContain('pop:pop_a')

    const next = makeSnapshot({ tick_id: 6, last_event_seq: 11 })
    next.pops = {}
    delete (next as { mal?: unknown }).mal
    await act(async () => {
      es.emit({ event: 'state_snapshot', seq: 12, data: next })
      await settle()
    })

    expect(box()).toHaveAttribute('aria-expanded', 'true')
    expect(shownGroups()).toEqual([
      ['Vendors', ['vendor:v_issuer', 'vendor:v_scheme']],
      ['Products', ['product:p_card', 'product:p_scheme']],
    ])
    expect(activeKey()).toBeNull()
    await user.keyboard('{Enter}')
    expect(box()).toHaveAttribute('aria-expanded', 'true')
  })

  it('closed, the box follows the focus the session holds', async () => {
    const { session } = await mount(makeSnapshot())
    expect(box()).toHaveValue('Issuer One (v_issuer)')
    act(() => session.setFlowFocus({ kind: 'pop', id: 'pop_a' }))
    expect(box()).toHaveValue('Pop A (pop_a)')
  })

  it('a world reload closes the list: with no snapshot the control is disabled, and the next snapshot does not open it', async () => {
    const { user, es, session } = await mount(makeSnapshot({ last_event_seq: 10 }))
    await user.click(box())
    await user.keyboard('one{ArrowDown}')
    expect(box()).toHaveAttribute('aria-expanded', 'true')

    await act(async () => {
      es.emit({ event: 'world_restarted', data: { world_generation: 1 }, seq: 1 })
      await settle()
    })
    expect(session.getState().snapshot).toBeNull()
    expect(box()).toBeDisabled()
    expect(box()).toHaveValue('')
    expect(screen.queryByRole('listbox')).toBeNull()

    await act(async () => {
      es.emit({ event: 'state_snapshot', data: makeSnapshot({ world_generation: 1, last_event_seq: 1 }), seq: 2 })
      await settle()
    })
    expect(box()).toBeEnabled()
    expect(box()).toHaveAttribute('aria-expanded', 'false')
    expect(box()).not.toHaveAttribute('aria-activedescendant')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(box()).toHaveValue('Issuer One (v_issuer)')
  })
})

// ---------------------------------------------------------------- the width of the box

/** The characters the text box is made wide enough for. The font of the
 *  client has one width for every character, so the width is stated in `ch`. */
const roomInChars = (): number => {
  const width = /^calc\((\d+)ch \+ \d+px\)$/.exec(box().style.width)
  if (!width) throw new Error(`the box states no width in characters: "${box().style.width}"`)
  return Number(width[1])
}

describe('the closed box has room for the focus it shows', () => {
  it('on the default world it is as wide as the longest label and id, so no focus is cut', async () => {
    const { user } = await mount()
    const longest = Math.max(...allEntries(DEFAULT_WORLD).map((item) => shownText(item).length))
    // Longer than a short default would hold: the longest vendor of this world.
    expect(longest).toBeGreaterThan(46)
    expect(roomInChars()).toBeGreaterThanOrEqual(longest)
    expect(roomInChars()).toBeLessThanOrEqual(longest + 2)
    // Every focus fits in it, whichever is chosen.
    const widest = allEntries(DEFAULT_WORLD).find((item) => shownText(item).length === longest) as Entry
    for (const item of [widest, entriesOf(DEFAULT_WORLD).MAL[0]]) {
      await user.click(box())
      await user.click(option(item.key))
      expect(box().value.length).toBeLessThanOrEqual(roomInChars())
    }
  })

  it('follows the world: a longer label widens it, and a world of short names keeps a width to type in', async () => {
    const snapshot = makeSnapshot({ last_event_seq: 10 })
    const { es } = await mount(snapshot)
    const short = roomInChars()
    expect(short).toBeGreaterThanOrEqual(Math.max(...allEntries(snapshot).map((item) => shownText(item).length)))
    // Room to type a filter though every name is short.
    expect(short).toBeGreaterThanOrEqual(24)

    const next = makeSnapshot({ tick_id: 6, last_event_seq: 11 })
    const label = 'A Vendor With A Label Much Longer Than Any Other In This World'
    vendorsOf(next).v_scheme.vendor_label = label
    await act(async () => {
      es.emit({ event: 'state_snapshot', seq: 12, data: next })
      await settle()
    })
    expect(roomInChars()).toBeGreaterThanOrEqual(`${label} (v_scheme)`.length)
    expect(roomInChars()).toBeGreaterThan(short)
  })
})
