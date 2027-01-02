// Handoff 103 criterion 8, the shared action (spec 60 §Flows navigation,
// layout and layer names, Open in Flows): `Open in Flows` switches to Flows,
// sets the focus to the named node and fits the view; an id the snapshot does
// not carry leaves the operator where they are and says that the party or
// product is not in the snapshot. The places that offer the action are tested
// with their sections. Ids are fixture data of an invented world.

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { HOPS_DEFAULT } from '../flows'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, settle } from '../test/harness'
import type { FlowNodeRef, Snapshot } from '../types'
import { FlowLink } from './FlowLink'
import type { FlowLinkTarget } from './FlowLink'

function inSession(session: Session, node: ReactNode) {
  return render(<SessionContext.Provider value={session}>{node}</SessionContext.Provider>)
}

const ui = (session: Session) => session.getState().ui
const flowsOf = (session: Session) => session.getState().flows
const action = (what?: string) => screen.getByRole('button', { name: what ? `Open in Flows: ${what}` : 'Open in Flows' })

/** The invented world with a second Pop and ids shared across kinds. */
function sharedIds(): Snapshot {
  const snapshot = makeSnapshot()
  snapshot.pops!.pop_b = { pop_id: 'pop_b', pop_label: 'Pop B', pop_count: 10 }
  // A product whose id is a Pop's, one whose id is MAL's, and a vendor whose
  // id is a product's and another whose id is a Pop's.
  snapshot.vendors!.v_issuer.products!.pop_b = { product_id: 'pop_b', product_label: 'Same As Pop' }
  snapshot.vendors!.v_issuer.products!.MAL_X = { product_id: 'MAL_X', product_label: 'Same As MAL' }
  snapshot.vendors!.p_card = { vendor_id: 'p_card', vendor_label: 'Same As Product', operational: true, products: {} }
  snapshot.vendors!.pop_a = { vendor_id: 'pop_a', vendor_label: 'Same As Pop', operational: true, products: {} }
  return snapshot
}

describe('FlowLink (spec 60 §Open in Flows)', () => {
  beforeEach(() => MockEventSource.reset())

  it('is a button labeled Open in Flows, named for what it opens', async () => {
    const { session } = await connect(createServer())
    const hostile = '[A][<b>x</b>]<img src=x onerror=alert(1)>'
    const { container } = inSession(
      session,
      <>
        <FlowLink target={{ node: { kind: 'vendor', id: 'v_issuer' } }} />
        <FlowLink target={{ node: { kind: 'product', id: 'p_card' } }} />
        <FlowLink target={{ node: { kind: 'pop', id: 'pop_a' } }} />
        <FlowLink target={{ node: { kind: 'mal', id: 'MAL_X' } }} />
        <FlowLink target={{ party: 'v_scheme' }} />
        <FlowLink target={{ product: 'p_scheme' }} />
        <FlowLink target={{ any: hostile }} />
      </>,
    )
    const buttons = screen.getAllByRole('button')
    // The visible label is the same everywhere; the accessible name adds the
    // node. A node is named by kind; an id alone is named as it is, since a
    // product id may be a Pop's or MAL's.
    expect(buttons.map((b) => b.textContent)).toEqual(Array(7).fill('Open in Flows'))
    expect(buttons.map((b) => b.getAttribute('aria-label'))).toEqual([
      'Open in Flows: v_issuer (vendor)',
      'Open in Flows: p_card (product)',
      'Open in Flows: pop_a (Pop)',
      'Open in Flows: MAL_X (MAL)',
      'Open in Flows: v_scheme',
      'Open in Flows: p_scheme',
      `Open in Flows: ${hostile}`,
    ])
    for (const button of buttons) {
      expect(button.tagName).toBe('BUTTON')
      expect(button).toHaveAttribute('type', 'button')
      expect(button).toHaveAttribute('data-flow-link')
      expect(button).toHaveClass('link')
      expect(button).not.toHaveAttribute('aria-disabled')
      expect(button).toBeEnabled()
      // One text node: nothing is nested in the action.
      expect(button.children).toHaveLength(0)
    }
    expect(container.querySelector('a, b, img')).toBeNull()
    session.stop()
  })

  it('shows the id after the label when it is given one, so two actions in one place differ by eye', async () => {
    const { session } = await connect(createServer())
    inSession(
      session,
      <>
        <FlowLink target={{ product: 'p_card' }} suffix="p_card" />
        <FlowLink target={{ node: { kind: 'pop', id: 'pop_a' } }} suffix="pop_a" />
      </>,
    )
    expect(action('p_card')).toHaveTextContent(/^Open in Flows: p_card$/)
    expect(action('pop_a (Pop)')).toHaveTextContent(/^Open in Flows: pop_a$/)
    session.stop()
  })

  it('is named beginning with the words it shows, so what is read on the button is what is spoken to press it', async () => {
    const { session } = await connect(createServer())
    const targets: FlowLinkTarget[] = [
      { node: { kind: 'vendor', id: 'v_issuer' } },
      { node: { kind: 'product', id: 'p_card' } },
      { node: { kind: 'pop', id: 'pop_a' } },
      { node: { kind: 'mal', id: 'MAL_X' } },
      { party: 'v_scheme' },
      { product: 'p_scheme' },
      { any: 'pop_a' },
    ]
    const idOf = (target: FlowLinkTarget) =>
      'node' in target ? target.node.id : 'party' in target ? target.party : 'product' in target ? target.product : target.any
    inSession(
      session,
      <>
        {targets.map((target, index) => (
          <FlowLink key={`plain-${index}`} target={target} />
        ))}
        {targets.map((target, index) => (
          <FlowLink key={`shown-${index}`} target={target} suffix={idOf(target)} />
        ))}
        <FlowLink target={null} />
      </>,
    )
    const buttons = screen.getAllByRole('button')
    expect(buttons).toHaveLength(2 * targets.length + 1)
    for (const button of buttons) {
      const shown = button.textContent ?? ''
      const name = button.getAttribute('aria-label') ?? ''
      expect(shown).toMatch(/^Open in Flows/)
      expect(name.startsWith(shown), `"${name}" begins with "${shown}"`).toBe(true)
    }
    session.stop()
  })

  it('reads as a link in text and as a button among buttons, and takes the classes of its place', async () => {
    const { session } = await connect(createServer())
    inSession(
      session,
      <>
        <FlowLink target={{ product: 'p_card' }} />
        <FlowLink target={{ product: 'p_scheme' }} look="button" className="ml-2" />
      </>,
    )
    expect(action('p_card')).toHaveClass('link')
    expect(action('p_card')).not.toHaveClass('btn')
    expect(action('p_scheme')).toHaveClass('btn', 'ml-2')
    expect(action('p_scheme')).not.toHaveClass('link')
    expect(action('p_scheme')).toHaveTextContent(/^Open in Flows$/)
    session.stop()
  })

  const nodes: [what: string, target: FlowLinkTarget, name: string, node: FlowNodeRef][] = [
    ['a vendor node', { node: { kind: 'vendor', id: 'v_scheme' } }, 'v_scheme (vendor)', { kind: 'vendor', id: 'v_scheme' }],
    ['a product node', { node: { kind: 'product', id: 'p_scheme' } }, 'p_scheme (product)', { kind: 'product', id: 'p_scheme' }],
    ['a Pop node', { node: { kind: 'pop', id: 'pop_a' } }, 'pop_a (Pop)', { kind: 'pop', id: 'pop_a' }],
    ['the MAL node', { node: { kind: 'mal', id: 'MAL_X' } }, 'MAL_X (MAL)', { kind: 'mal', id: 'MAL_X' }],
    ['a party id that is a vendor', { party: 'v_issuer' }, 'v_issuer', { kind: 'vendor', id: 'v_issuer' }],
    ['a party id that is a Pop', { party: 'pop_b' }, 'pop_b', { kind: 'pop', id: 'pop_b' }],
    ['a party id that is MAL', { party: 'MAL_X' }, 'MAL_X', { kind: 'mal', id: 'MAL_X' }],
    ['a product id', { product: 'p_scheme' }, 'p_scheme', { kind: 'product', id: 'p_scheme' }],
    // A product id that is a Pop is that Pop; one that is the MAL id is MAL.
    ['a product id that is also a Pop id', { product: 'pop_b' }, 'pop_b', { kind: 'pop', id: 'pop_b' }],
    ['a product id that is also the MAL id', { product: 'MAL_X' }, 'MAL_X', { kind: 'mal', id: 'MAL_X' }],
    // A vendor may carry the id of a product: the product field is the product.
    ['a product id that is also a vendor id', { product: 'p_card' }, 'p_card', { kind: 'product', id: 'p_card' }],
    ['a party id that is also a product id', { party: 'p_card' }, 'p_card', { kind: 'vendor', id: 'p_card' }],
    // A holder: a Pop first, then a product, then a vendor or MAL.
    ['a holder that is a Pop, also a vendor id', { any: 'pop_a' }, 'pop_a', { kind: 'pop', id: 'pop_a' }],
    ['a holder that is a product, also a vendor id', { any: 'p_card' }, 'p_card', { kind: 'product', id: 'p_card' }],
    ['any id that is only a vendor', { any: 'v_scheme' }, 'v_scheme', { kind: 'vendor', id: 'v_scheme' }],
  ]
  const cases = nodes.flatMap((node) => (['click', 'Enter', 'Space'] as const).map((how) => [...node, how] as const))

  it.each(cases)('opens Flows on %s (%s)', async (_what, target, name, node, how) => {
    const user = userEvent.setup()
    const server = createServer({ snapshot: sharedIds() })
    const { session } = await connect(server)
    session.setSection('accounts')
    const before = ui(session)
    inSession(session, <FlowLink target={target} />)
    if (how === 'click') await user.click(action(name))
    else {
      await user.tab()
      expect(action(name)).toHaveFocus()
      await user.keyboard(how === 'Enter' ? '{Enter}' : ' ')
    }
    // Switches to Flows, sets the focus to that node, and asks for a fit.
    expect(ui(session).section).toBe('flows')
    expect(flowsOf(session).focus).toEqual(node)
    expect(flowsOf(session).fitPending).toBe(true)
    expect(session.getState().linkNotice).toBeNull()
    // Nothing else of the page state moved, and nothing was sent.
    expect(ui(session).scope).toEqual(before.scope)
    expect(ui(session).subtab).toEqual(before.subtab)
    expect(ui(session).selected).toEqual(before.selected)
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    // Keyboard focus is asked for Flows, once.
    expect(session.consumeFocus('flows')).toBe(true)
    expect(session.consumeFocus('flows')).toBe(false)
    session.stop()
  })

  it('uses the default hop count until the operator changes it in Flows, and keeps the one they set', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    inSession(
      session,
      <>
        <FlowLink target={{ product: 'p_card' }} />
        <FlowLink target={{ node: { kind: 'pop', id: 'pop_a' } }} />
      </>,
    )
    await user.click(action('p_card'))
    expect(flowsOf(session).hops).toBe(HOPS_DEFAULT)
    expect(HOPS_DEFAULT).toBe(1)

    session.setFlowHops(4)
    session.setSection('world')
    await user.click(action('pop_a (Pop)'))
    expect(ui(session).section).toBe('flows')
    expect(flowsOf(session).focus).toEqual({ kind: 'pop', id: 'pop_a' })
    expect(flowsOf(session).hops).toBe(4)
    session.stop()
  })

  it('fits the view again when the node is already the focus, and when Flows is already open', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    inSession(session, <FlowLink target={{ product: 'p_card' }} />)
    await user.click(action('p_card'))
    // The canvas answered the fit; the operator then panned.
    session.setFlowView({ x: 40, y: -12, zoom: 1.5 })
    expect(flowsOf(session).fitPending).toBe(false)
    session.setSection('books')

    await user.click(action('p_card'))
    expect(ui(session).section).toBe('flows')
    expect(flowsOf(session).focus).toEqual({ kind: 'product', id: 'p_card' })
    expect(flowsOf(session).fitPending).toBe(true)
    session.stop()
  })

  const misses: [what: string, target: FlowLinkTarget, said: string][] = [
    ['a party id', { party: 'not_in_the_world' }, 'not_in_the_world is not in the snapshot: no party has that id.'],
    ['a product id', { product: 'not_in_the_world' }, 'not_in_the_world is not in the snapshot: no product has that id.'],
    ['a holder id', { any: 'not_in_the_world' }, 'not_in_the_world is not in the snapshot: no party or product has that id.'],
    [
      'a node',
      { node: { kind: 'product', id: 'not_in_the_world' } },
      'not_in_the_world is not in the snapshot: no party or product has that id.',
    ],
    // A product field does not resolve a vendor: the snapshot lists no such product.
    ['a product id that is only a vendor id', { product: 'v_issuer' }, 'v_issuer is not in the snapshot: no product has that id.'],
    ['a party id that is only a product id', { party: 'p_card' }, 'p_card is not in the snapshot: no party has that id.'],
  ]

  it.each(misses)('%s the snapshot does not carry leaves the operator where they are and says so', async (_what, target, said) => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('books')
    session.setFlowFocus({ kind: 'vendor', id: 'v_scheme' })
    session.setFlowView({ x: 3, y: 4, zoom: 1 })
    const before = ui(session)
    const flows = flowsOf(session)
    inSession(session, <FlowLink target={target} />)
    const button = screen.getByRole('button')
    await user.click(button)
    await settle()
    expect(ui(session)).toEqual(before)
    // The focus, the view and the pending fit of Flows are untouched.
    expect(flowsOf(session)).toEqual(flows)
    expect(session.getState().linkNotice).toBe(said)
    // The reason is a line of the Logs list too.
    expect(session.getState().logs.logs.some((line) => line.event === null && line.text === said)).toBe(true)
    // No keyboard focus is asked for Flows: the operator did not move.
    expect(session.consumeFocus('flows')).toBe(false)
    // The action keeps focus, and Enter says the same again.
    expect(button).toHaveFocus()
    session.dismissLinkNotice()
    await user.keyboard('{Enter}')
    expect(ui(session)).toEqual(before)
    expect(session.getState().linkNotice).toBe(said)
    session.stop()
  })

  it('says so with no snapshot at all', async () => {
    const user = userEvent.setup()
    const server = createServer()
    server.down = new Error('unreachable')
    // Not started: the session has read no snapshot.
    const session = newSession(server)
    expect(session.getState().snapshot).toBeNull()
    inSession(session, <FlowLink target={{ product: 'p_card' }} />)
    await user.click(action('p_card'))
    expect(ui(session).section).toBe('world')
    expect(flowsOf(session).focus).toBeNull()
    expect(session.getState().linkNotice).toBe('p_card is not in the snapshot: no product has that id.')
    session.stop()
  })

  it('shows the notice between the section tabs and the section, as the session wrote it, and a resolved action clears it', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    render(<App session={session} />)
    await user.click(screen.getByRole('tab', { name: /Accounts$/ }))
    // The harness world keeps a container of a product no vendor lists.
    const snapshot = makeSnapshot()
    snapshot.containers = [...(snapshot.containers ?? []), { product_id: 'p_gone', container_ref: 'vault', path: '[Vault][p_gone]', currency: 'USD', current_balance: 1 }]
    MockEventSource.last.emit({ event: 'state_snapshot', data: snapshot, seq: 1 })
    await settle()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Product' }), 'All')
    await settle()

    await user.click(action('p_gone'))
    const notice = screen.getByRole('status', { name: 'Link notice' })
    expect(within(notice).getByTestId('link-notice')).toHaveTextContent(/^p_gone is not in the snapshot: no product has that id\.$/)
    expect(within(notice).getByTestId('link-notice').textContent).toBe(session.getState().linkNotice)
    // In the page: after the section tabs, before the section content.
    const after = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    expect(after(screen.getByRole('tablist', { name: 'Sections' }), notice)).toBe(true)
    expect(after(notice, screen.getByRole('main', { name: 'Section content' }))).toBe(true)
    expect(screen.getByRole('tab', { name: /Accounts$/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tab', { name: /Flows$/ })).toHaveAttribute('aria-selected', 'false')

    // An action that resolves opens Flows and the notice leaves.
    await user.click(screen.getAllByRole('button', { name: 'Open in Flows: p_scheme' })[0])
    await settle()
    expect(ui(session).section).toBe('flows')
    expect(flowsOf(session).focus).toEqual({ kind: 'product', id: 'p_scheme' })
    expect(screen.getByRole('tab', { name: /Flows$/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('status', { name: 'Link notice' })).toBeNull()
    session.stop()
  })

  it('arrives in the diagram: the named node is drawn as the focus and takes the keyboard', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    render(<App session={session} />)
    await user.click(screen.getByRole('tab', { name: 'Agents' }))
    await settle()
    // The selected vendor of World / Agents, whichever the snapshot lists first.
    const offered = screen.getByRole('button', { name: /^Open in Flows: .+ \(vendor\)$/ })
    const id = /^Open in Flows: (.+) \(vendor\)$/.exec(offered.getAttribute('aria-label') ?? '')?.[1] ?? ''
    expect(Object.keys(session.getState().snapshot?.vendors ?? {})).toContain(id)
    offered.focus()
    await user.keyboard('{Enter}')
    await settle()

    expect(screen.getByRole('tab', { name: /Flows$/ })).toHaveAttribute('aria-selected', 'true')
    // One node of the diagram is the focus: the vendor the action named. The
    // keyboard is on it, not left behind on a button that is gone.
    const diagram = screen.getByRole('region', { name: 'Neighborhood diagram' })
    const focus = within(diagram).getAllByRole('button', { pressed: true })
    expect(focus).toHaveLength(1)
    expect(focus[0].getAttribute('aria-label')).toContain(id)
    expect(focus[0].getAttribute('aria-label')).toMatch(/^Vendor /i)
    expect(focus[0]).toHaveFocus()
    expect(offered).not.toBeInTheDocument()
    session.stop()
  })

  it('stops at the action: a row that is itself a link does not also fire, by click, Enter or Space', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('accounts')
    const onRow = vi.fn()
    inSession(
      session,
      <ul>
        <li data-testid="row" onClick={onRow}>
          <span data-testid="plain">plain text of the row</span> <FlowLink target={{ product: 'p_gone' }} />{' '}
          <FlowLink target={{ product: 'p_card' }} suffix="p_card" />
        </li>
      </ul>,
    )
    // An id the snapshot lacks: the operator stays, and the row still does not fire.
    await user.click(action('p_gone'))
    action('p_gone').focus()
    await user.keyboard('{Enter}')
    await user.keyboard(' ')
    expect(onRow).not.toHaveBeenCalled()
    expect(ui(session).section).toBe('accounts')
    // The rest of the row still does.
    await user.click(screen.getByTestId('plain'))
    expect(onRow).toHaveBeenCalledTimes(1)
    // One that resolves navigates and the row does not fire either.
    await user.click(action('p_card'))
    expect(ui(session).section).toBe('flows')
    expect(onRow).toHaveBeenCalledTimes(1)
    session.stop()
  })

  it('works while no stream is live: the action is navigation, not a command', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connect(server)
    session.exit()
    await settle()
    inSession(session, <FlowLink target={{ product: 'p_card' }} />)
    expect(action('p_card')).toBeEnabled()
    expect(action('p_card')).not.toHaveAttribute('aria-disabled')
    await user.click(action('p_card'))
    expect(ui(session).section).toBe('flows')
    expect(flowsOf(session).focus).toEqual({ kind: 'product', id: 'p_card' })
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    session.stop()
  })

  it('with nothing to open stays in place, blocked: aria-disabled, focusable, and a press does nothing', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('pipeline')
    const onRow = vi.fn()
    const view = inSession(
      session,
      <div onClick={onRow}>
        <span id="why">No line selected.</span>
        <FlowLink target={null} describedBy="why" />
      </div>,
    )
    const button = action()
    expect(button).toHaveTextContent(/^Open in Flows$/)
    // Never the native attribute: the label stays readable and focus is kept.
    expect(button).toHaveAttribute('aria-disabled', 'true')
    expect(button).not.toBeDisabled()
    expect(button).toHaveAccessibleDescription('No line selected.')
    const before = ui(session)
    await user.tab()
    expect(button).toHaveFocus()
    await user.keyboard('{Enter}')
    await user.keyboard(' ')
    await user.click(button)
    expect(ui(session)).toEqual(before)
    expect(flowsOf(session).focus).toBeNull()
    expect(session.getState().linkNotice).toBeNull()
    expect(onRow).not.toHaveBeenCalled()

    // The same button takes a target when the place has one: focus is kept.
    view.rerender(
      <SessionContext.Provider value={session}>
        <div onClick={onRow}>
          <span id="why">Product of the selected line: p_card</span>
          <FlowLink target={{ product: 'p_card' }} />
        </div>
      </SessionContext.Provider>,
    )
    expect(action('p_card')).toBe(button)
    expect(button).toHaveFocus()
    expect(button).not.toHaveAttribute('aria-disabled')
    expect(button).not.toHaveAttribute('aria-describedby')
    await user.keyboard('{Enter}')
    expect(ui(session).section).toBe('flows')
    expect(flowsOf(session).focus).toEqual({ kind: 'product', id: 'p_card' })
    session.stop()
  })
})
