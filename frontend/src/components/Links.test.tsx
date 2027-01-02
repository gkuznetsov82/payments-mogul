// Handoff 94 criterion 10 for the shared link and detail-pane components
// (spec 60 §In-app links; §Selected-row detail): a link is a button whose
// text is the literal id; Enter activates it; a detail pane links its party,
// product and invoice ids and reads the same with and without links.
// Handoff 103 criterion 8 (spec 60 §Open in Flows): beside each party id and
// product id the pane links, `Open in Flows` is a second action; the link
// stays as it is. Ids are fixture data of an invented world.

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import App from '../App'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, settle } from '../test/harness'
import type { FlowNodeRef, Payload } from '../types'
import { DetailPane } from './DetailPane'
import { IdLink } from './IdLink'

function inSession(session: Session, node: ReactNode) {
  return render(<SessionContext.Provider value={session}>{node}</SessionContext.Provider>)
}

const ui = (session: Session) => session.getState().ui
const pane = () => screen.getByTestId('detail-pane')
/** The `Open in Flows` actions of the pane (handoff 103), in order. */
const flows = () => [...pane().querySelectorAll<HTMLElement>('button[data-flow-link]')]
/** The in-app links of the pane: every button that is not such an action. */
const links = () =>
  within(pane())
    .queryAllByRole('button')
    .filter((el) => !el.hasAttribute('data-flow-link'))
/** The text of the pane with the `Open in Flows` actions taken out. */
function payloadText(): string {
  const copy = pane().cloneNode(true) as HTMLElement
  for (const action of copy.querySelectorAll('[data-flow-action]')) action.remove()
  return copy.textContent ?? ''
}
/** The field a pane line names: `  key: value …`. */
const fieldOf = (el: Element) => /^\n {2}([a-z_]+): /.exec(el.closest('[data-flow-action]')?.parentElement?.textContent ?? '')?.[1]

describe('IdLink (spec 60 §In-app links)', () => {
  beforeEach(() => MockEventSource.reset())

  it('is a button whose text is the literal id', async () => {
    const { session } = await connect(createServer())
    const hostile = '[A][<b>x</b>]<img src=x onerror=alert(1)>'
    const { container } = inSession(session, <IdLink id={hostile} kind="party" />)
    const link = screen.getByRole('button', { name: hostile })
    expect(link.tagName).toBe('BUTTON')
    expect(link).toHaveAttribute('type', 'button')
    expect(link).toHaveClass('link')
    expect(link.textContent).toBe(hostile)
    // One text node: the id is never markup, and nothing is nested in the link.
    expect(link.children).toHaveLength(0)
    expect(container.querySelector('a, b, img')).toBeNull()
    session.stop()
  })

  it('shows a line label in place of the id when it is given one', async () => {
    const { session } = await connect(createServer())
    inSession(session, <IdLink id="v_issuer" kind="party">Issuer One (v_issuer)</IdLink>)
    await userEvent.setup().click(screen.getByRole('button', { name: 'Issuer One (v_issuer)' }))
    expect(ui(session).scope.worldAgent).toBe('v_issuer')
    session.stop()
  })

  it('is reached by Tab and activated by Enter, and by Space', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('logs')
    inSession(
      session,
      <>
        <IdLink id="v_scheme" kind="party" />
        <IdLink id="pop_a" kind="party" />
      </>,
    )
    await user.tab()
    expect(screen.getByRole('button', { name: 'v_scheme' })).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'v_scheme' } })

    await user.tab()
    expect(screen.getByRole('button', { name: 'pop_a' })).toHaveFocus()
    await user.keyboard(' ')
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })
    session.stop()
  })

  it('a party link opens a vendor or MAL on Agents and a Pop on Pops', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('pipeline')
    inSession(
      session,
      <>
        <IdLink id="v_issuer" kind="party" />
        <IdLink id="MAL_X" kind="party" />
        <IdLink id="pop_a" kind="party" />
      </>,
    )
    await user.click(screen.getByRole('button', { name: 'v_issuer' }))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'v_issuer' } })
    expect(ui(session).scope.worldProduct).toBeUndefined()

    await user.click(screen.getByRole('button', { name: 'MAL_X' }))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'MAL_X' } })

    await user.click(screen.getByRole('button', { name: 'pop_a' }))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })
    expect(session.getState().linkNotice).toBeNull()
    session.stop()
  })

  it('a product link opens Agents with the product’s vendor and the product selected', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('books')
    inSession(session, <IdLink id="p_scheme" kind="product" />)
    await user.click(screen.getByRole('button', { name: 'p_scheme' }))
    expect(ui(session)).toMatchObject({
      section: 'world',
      subtab: { world: 'agents' },
      scope: { worldAgent: 'v_scheme', worldProduct: 'p_scheme' },
    })
    session.stop()
  })

  it('an invoice link opens Obligations with that row selected', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('pipeline')
    inSession(session, <IdLink id="inv_sd_1" kind="invoice" />)
    await user.click(screen.getByRole('button', { name: 'inv_sd_1' }))
    await waitFor(() => expect(ui(session).section).toBe('obligations'))
    expect(ui(session).selected.obligation).toBe('inv_sd_1')
    session.stop()
  })

  it('a holder link resolves either way: a Pop opens Pops, an instrument opens Agents', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('accounts')
    inSession(
      session,
      <>
        <IdLink id="pop_a" kind="any" />
        <IdLink id="p_card" kind="any" />
      </>,
    )
    await user.click(screen.getByRole('button', { name: 'pop_a' }))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })
    await user.click(screen.getByRole('button', { name: 'p_card' }))
    expect(ui(session)).toMatchObject({
      section: 'world',
      subtab: { world: 'agents' },
      scope: { worldAgent: 'v_issuer', worldProduct: 'p_card' },
    })
    session.stop()
  })

  it.each(['party', 'product', 'any', 'invoice'] as const)(
    'a %s link to an id the snapshot does not carry stays where it is and says so',
    async (kind) => {
      const user = userEvent.setup()
      const { session } = await connect(createServer())
      session.setSection('books')
      const before = ui(session)
      inSession(session, <IdLink id="not_in_the_world" kind={kind} />)
      await user.click(screen.getByRole('button', { name: 'not_in_the_world' }))
      await settle()
      expect(ui(session)).toEqual(before)
      expect(session.getState().linkNotice).toContain('not_in_the_world')
      session.stop()
    },
  )

  it('works while no stream is live: a link is navigation, not a command', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.exit()
    await settle()
    inSession(session, <IdLink id="p_card" kind="product" />)
    const link = screen.getByRole('button', { name: 'p_card' })
    expect(link).toBeEnabled()
    await user.click(link)
    expect(ui(session).scope.worldProduct).toBe('p_card')
    session.stop()
  })
})

const TRANSFER: Payload = {
  tick_id: 5,
  transfer_id: 'xfer-1',
  backing_of_transfer_id: 'xfer-0',
  pipeline_profile_id: 'card_profile',
  trigger_id: 'sd_clearing',
  product_id: 'p_card',
  source_product_id: 'p_card',
  destination_product_id: 'p_scheme',
  source_agent_id: 'v_issuer',
  destination_agent_id: 'v_scheme',
  pop_id: 'pop_a',
  source_holder_id: 'pop_a',
  destination_holder_id: 'p_card',
  source_claim_ref: 'settlement_claim',
  source_container_ref: 'customer_funds',
  invoice_id: 'inv_fee_1',
  settlement_demand_id: 'sd_clearing',
  amount: { amount: '12.50', currency: 'USD' },
  source_owner: { agent_id: 'v_issuer', pop_id: null, product_id: 'p_card' },
  transfer_ids: ['xfer-1', 'xfer-1_part2'],
  status: 'executed',
}

describe('DetailPane: links (spec 60 §In-app links, Detail panes)', () => {
  beforeEach(() => MockEventSource.reset())

  it('links the party, product, holder and invoice ids, and nothing else', async () => {
    const { session } = await connect(createServer())
    inSession(session, <DetailPane label="Probe detail" title="value_transfer_event" record={TRANSFER} links />)
    // In the stable (sorted) order of the fields.
    expect(links().map((link) => [link.getAttribute('data-link-kind'), link.textContent])).toEqual([
      ['party', 'v_scheme'], // destination_agent_id
      ['any', 'p_card'], // destination_holder_id
      ['product', 'p_scheme'], // destination_product_id
      ['invoice', 'inv_fee_1'], // invoice_id
      ['party', 'pop_a'], // pop_id
      ['product', 'p_card'], // product_id
      ['party', 'v_issuer'], // source_agent_id
      ['any', 'pop_a'], // source_holder_id
      ['product', 'p_card'], // source_product_id
    ])
    session.stop()
  })

  it('reads the same with and without links, one field per line, apart from Open in Flows after a party or product id', async () => {
    const { session } = await connect(createServer())
    const sections = [{ heading: 'latest settlement', record: { invoice_id: 'inv_fee_1', creditor_agent_id: 'v_scheme', mode: 'autopay' } }]
    const plain = render(<DetailPane label="Probe detail" title="value_transfer_event" record={TRANSFER} sections={sections} />)
    const text = pane().textContent
    expect(links()).toHaveLength(0)
    expect(flows()).toHaveLength(0)
    plain.unmount()

    inSession(session, <DetailPane label="Probe detail" title="value_transfer_event" record={TRANSFER} sections={sections} links />)
    // The payload text is the same; the action adds its label to the end of
    // the line of a party, product or holder id, and to no other line.
    expect(payloadText()).toBe(text)
    const plainLines = (text ?? '').split('\n')
    const linkedLines = (pane().textContent ?? '').split('\n')
    expect(linkedLines).toHaveLength(plainLines.length)
    const changed = linkedLines.filter((line, index) => line !== plainLines[index])
    expect(changed).toEqual([
      '  destination_agent_id: v_scheme · Open in Flows',
      '  destination_holder_id: p_card · Open in Flows',
      '  destination_product_id: p_scheme · Open in Flows',
      '  pop_id: pop_a · Open in Flows',
      '  product_id: p_card · Open in Flows',
      '  source_agent_id: v_issuer · Open in Flows',
      '  source_holder_id: pop_a · Open in Flows',
      '  source_product_id: p_card · Open in Flows',
      // The further record.
      '  creditor_agent_id: v_scheme · Open in Flows',
    ])
    const lines = plainLines
    expect(lines[0]).toBe('value_transfer_event')
    expect(lines).toContain('  destination_agent_id: v_scheme')
    expect(lines).toContain('  invoice_id: inv_fee_1')
    expect(lines).toContain('  source_owner: {"agent_id": "v_issuer", "pop_id": null, "product_id": "p_card"}')
    expect(lines).toContain('  transfer_ids: ["xfer-1", "xfer-1_part2"]')
    expect(lines).toContain('latest settlement')
    // The further record is linked too.
    expect(links().slice(-2).map((link) => link.textContent)).toEqual(['v_scheme', 'inv_fee_1'])
    session.stop()
  })

  it('never links a nested value, a null, an empty text or a value that is not text', async () => {
    const { session } = await connect(createServer())
    const record: Payload = {
      agent_id: null,
      vendor_id: '',
      pop_id: { pop_id: 'pop_a' },
      product_id: ['p_card'],
      invoice_id: 42,
      debtor_agent_id: undefined,
      source_product_id: false,
    }
    inSession(session, <DetailPane label="Probe detail" title="some_event" record={record} links />)
    expect(links()).toHaveLength(0)
    expect(flows()).toHaveLength(0)
    expect((pane().textContent ?? '').split('\n')).toEqual([
      'some_event',
      '  agent_id: null',
      '  debtor_agent_id: null',
      '  invoice_id: 42',
      '  pop_id: {"pop_id": "pop_a"}',
      '  product_id: ["p_card"]',
      '  source_product_id: false',
      '  vendor_id: ',
    ])
    session.stop()
  })

  it('has no link without the links prop, in the title, or with no row selected', async () => {
    const { session } = await connect(createServer())
    const first = inSession(session, <DetailPane label="Probe detail" title="v_issuer" record={{ agent_id: 'v_issuer' }} />)
    expect(links()).toHaveLength(0)
    expect(flows()).toHaveLength(0)
    first.unmount()

    const second = inSession(session, <DetailPane label="Probe detail" title="v_issuer" record={{ note: 'v_issuer' }} links />)
    expect(links()).toHaveLength(0)
    expect(flows()).toHaveLength(0)
    second.unmount()

    inSession(session, <DetailPane label="Probe detail" title={null} record={{ agent_id: 'v_issuer' }} links />)
    expect(links()).toHaveLength(0)
    expect(flows()).toHaveLength(0)
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    session.stop()
  })

  it('renders a linked id literally', async () => {
    const { session } = await connect(createServer())
    const hostile = '[A][<b>x</b>]<img src=x onerror=alert(1)>'
    const { container } = inSession(session, <DetailPane label="Probe detail" title="some_event" record={{ agent_id: hostile }} links />)
    expect(links()[0].textContent).toBe(hostile)
    expect(pane()).toHaveTextContent(`agent_id: ${hostile}`)
    expect(container.querySelector('b, img, a')).toBeNull()
    session.stop()
  })

  it('puts its links in the tab order after the pane, and Enter follows one', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('accounts')
    inSession(
      session,
      <DetailPane label="Probe detail" title="value_transfer_event" record={{ source_agent_id: 'v_scheme', pop_id: 'pop_a' }} links />,
    )
    await user.tab()
    expect(pane()).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: 'pop_a' })).toHaveFocus()
    // Each id is followed by its `Open in Flows`.
    await user.tab()
    expect(screen.getByRole('button', { name: 'Open in Flows: pop_a' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: 'v_scheme' })).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'v_scheme' } })
    session.stop()
  })
})

describe('DetailPane: Open in Flows (spec 60 §Open in Flows, handoff 103 criterion 8)', () => {
  beforeEach(() => MockEventSource.reset())

  const flowsOf = (session: Session) => session.getState().flows

  it('follows each party, product and holder id the pane links, and no invoice id', async () => {
    const { session } = await connect(createServer())
    inSession(session, <DetailPane label="Probe detail" title="value_transfer_event" record={TRANSFER} links />)
    // In the stable (sorted) order of the fields: the id the action opens.
    expect(flows().map((action) => [fieldOf(action), action.getAttribute('aria-label')])).toEqual([
      ['destination_agent_id', 'Open in Flows: v_scheme'],
      ['destination_holder_id', 'Open in Flows: p_card'],
      ['destination_product_id', 'Open in Flows: p_scheme'],
      ['pop_id', 'Open in Flows: pop_a'],
      ['product_id', 'Open in Flows: p_card'],
      ['source_agent_id', 'Open in Flows: v_issuer'],
      ['source_holder_id', 'Open in Flows: pop_a'],
      ['source_product_id', 'Open in Flows: p_card'],
    ])
    expect(pane()).toHaveTextContent('invoice_id: inv_fee_1')
    expect((pane().textContent ?? '').split('\n')).toContain('  invoice_id: inv_fee_1')
    for (const action of flows()) {
      // A button that reads `Open in Flows`, right after the link of its id,
      // which stays a link of its kind.
      expect(action.tagName).toBe('BUTTON')
      expect(action).toHaveAttribute('type', 'button')
      expect(action).toHaveClass('link')
      expect(action.textContent).toBe('Open in Flows')
      expect(action).not.toHaveAttribute('data-link-kind')
      const idLink = action.closest('[data-flow-action]')!.previousElementSibling as HTMLElement
      expect(idLink.tagName).toBe('BUTTON')
      expect(idLink).toHaveAttribute('data-link-kind')
      expect(action.getAttribute('aria-label')).toBe(`Open in Flows: ${idLink.textContent}`)
      // No control inside another.
      expect(action.closest('button:not([data-flow-link])')).toBeNull()
      expect(idLink.querySelector('button')).toBeNull()
    }
    // One link and one action per such field; the invoice has the link alone.
    expect(links()).toHaveLength(9)
    expect(flows()).toHaveLength(8)
    session.stop()
  })

  it('follows the ids of a further record too', async () => {
    const { session } = await connect(createServer())
    const sections = [
      { heading: 'latest settlement', record: { invoice_id: 'inv_fee_1', creditor_agent_id: 'v_scheme', mode: 'autopay' } },
      { heading: 'nothing yet', record: null },
    ]
    inSession(session, <DetailPane label="Probe detail" title="inv_fee_1" record={{ debtor_agent_id: 'v_issuer' }} sections={sections} links />)
    expect(flows().map((action) => [fieldOf(action), action.getAttribute('aria-label')])).toEqual([
      ['debtor_agent_id', 'Open in Flows: v_issuer'],
      ['creditor_agent_id', 'Open in Flows: v_scheme'],
    ])
    session.stop()
  })

  const opens: [field: string, id: string, node: { kind: string; id: string }][] = [
    // A party id: a vendor, MAL or a Pop.
    ['creditor_agent_id', 'v_scheme', { kind: 'vendor', id: 'v_scheme' }],
    ['debtor_agent_id', 'pop_a', { kind: 'pop', id: 'pop_a' }],
    ['counterparty_id', 'MAL_X', { kind: 'mal', id: 'MAL_X' }],
    ['mal_id', 'MAL_X', { kind: 'mal', id: 'MAL_X' }],
    ['source_vendor_id', 'v_issuer', { kind: 'vendor', id: 'v_issuer' }],
    // A product id; one that is a Pop or MAL is that party.
    ['product_id', 'p_scheme', { kind: 'product', id: 'p_scheme' }],
    ['destination_product_id', 'pop_a', { kind: 'pop', id: 'pop_a' }],
    ['beneficiary_product_id', 'MAL_X', { kind: 'mal', id: 'MAL_X' }],
    // A holder id resolves either way: a Pop first, then a product.
    ['holder_id', 'pop_a', { kind: 'pop', id: 'pop_a' }],
    ['source_holder_id', 'p_card', { kind: 'product', id: 'p_card' }],
  ]
  const cases = opens.flatMap((open) => (['click', 'keyboard'] as const).map((how) => [...open, how] as const))

  it.each(cases)('the action beside %s: %s opens Flows on that node (%s)', async (field, id, node, how) => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('pipeline')
    inSession(session, <DetailPane label="Probe detail" title="some_event" record={{ [field]: id, note: 'plain' }} links />)
    const action = screen.getByRole('button', { name: `Open in Flows: ${id}` })
    if (how === 'click') await user.click(action)
    else {
      // Tab: the pane, the id link, then the action; Enter activates it.
      await user.tab()
      await user.tab()
      expect(screen.getByRole('button', { name: id })).toHaveFocus()
      await user.tab()
      expect(action).toHaveFocus()
      await user.keyboard('{Enter}')
    }
    expect(ui(session).section).toBe('flows')
    expect(flowsOf(session).focus).toEqual(node)
    expect(flowsOf(session).fitPending).toBe(true)
    expect(session.getState().linkNotice).toBeNull()
    // The World selection is not touched: the link beside the action does that.
    expect(ui(session).scope.worldAgent).toBeUndefined()
    expect(ui(session).scope.worldPop).toBeUndefined()
    session.stop()
  })

  it('a vendor and a product that carry one id: the party field opens the vendor, the product field the product', async () => {
    const user = userEvent.setup()
    const snapshot = makeSnapshot()
    snapshot.vendors!.p_card = { vendor_id: 'p_card', vendor_label: 'Twin', operational: true, products: {} }
    const { session } = await connect(createServer({ snapshot }))
    inSession(
      session,
      <DetailPane label="Probe detail" title="some_event" record={{ agent_id: 'p_card', product_id: 'p_card', holder_id: 'p_card' }} links />,
    )
    const [party, holder, product] = flows()
    expect([party, holder, product].map(fieldOf)).toEqual(['agent_id', 'holder_id', 'product_id'])
    await user.click(party)
    expect(flowsOf(session).focus).toEqual({ kind: 'vendor', id: 'p_card' })
    await user.click(product)
    expect(flowsOf(session).focus).toEqual({ kind: 'product', id: 'p_card' })
    await user.click(party)
    // A holder is a Pop, or else a product: the instrument, not the vendor.
    await user.click(holder)
    expect(flowsOf(session).focus).toEqual({ kind: 'product', id: 'p_card' })
    session.stop()
  })

  it.each([
    ['agent_id', 'not_in_the_world: no party has that id'],
    ['product_id', 'not_in_the_world: no product has that id'],
    ['holder_id', 'not_in_the_world: no party or product has that id'],
  ] as const)('an id of %s the snapshot does not carry stays where it is and says so', async (field, said) => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('books')
    const before = ui(session)
    inSession(session, <DetailPane label="Probe detail" title="some_event" record={{ [field]: 'not_in_the_world' }} links />)
    await user.click(screen.getByRole('button', { name: 'Open in Flows: not_in_the_world' }))
    await settle()
    expect(ui(session)).toEqual(before)
    expect(flowsOf(session).focus).toBeNull()
    // `<id> is not in the snapshot: no … has that id.`
    const [id, why] = said.split(': ')
    expect(session.getState().linkNotice).toBe(`${id} is not in the snapshot: ${why}.`)
    session.stop()
  })

  it('leaves the link of the id as it was: it opens the World view, not Flows', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('accounts')
    inSession(session, <DetailPane label="Probe detail" title="some_event" record={{ product_id: 'p_scheme', pop_id: 'pop_a' }} links />)
    await user.click(screen.getByRole('button', { name: 'p_scheme' }))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'v_scheme', worldProduct: 'p_scheme' } })
    await user.click(screen.getByRole('button', { name: 'pop_a' }))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })
    expect(flowsOf(session).focus).toBeNull()
    session.stop()
  })

  it('names a hostile id literally and renders no markup', async () => {
    const { session } = await connect(createServer())
    const hostile = '[A][<b>x</b>]<img src=x onerror=alert(1)>'
    const { container } = inSession(session, <DetailPane label="Probe detail" title="some_event" record={{ product_id: hostile }} links />)
    expect(flows()[0].getAttribute('aria-label')).toBe(`Open in Flows: ${hostile}`)
    expect(flows()[0].textContent).toBe('Open in Flows')
    expect(container.querySelector('b, img, a')).toBeNull()
    session.stop()
  })

  it('works while no stream is live: the action is navigation, not a command', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connect(server)
    session.exit()
    await settle()
    inSession(session, <DetailPane label="Probe detail" title="some_event" record={{ product_id: 'p_card' }} links />)
    const action = screen.getByRole('button', { name: 'Open in Flows: p_card' })
    expect(action).toBeEnabled()
    await user.click(action)
    expect(ui(session).section).toBe('flows')
    expect(flowsOf(session).focus).toEqual({ kind: 'product', id: 'p_card' })
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    session.stop()
  })
})

describe('Open in Flows in the detail pane of every list section that links its ids (handoff 103 criterion 8)', () => {
  beforeEach(() => MockEventSource.reset())

  // Pipeline, Books / Movements and Accounts / Movements are tested with
  // their sections. Obligations and Messages use the same pane; Logs links
  // nothing and so offers no action.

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
    expect(ui(session).section).toBe('flows')
    expect(session.getState().flows.focus).toEqual(node)
    expect(screen.getByRole('tab', { name: /Flows$/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('status', { name: 'Link notice' })).toBeNull()
  }

  const rowWith = (list: HTMLElement, fragment: string) => {
    const row = within(list)
      .getAllByRole('option')
      .find((option) => (option.textContent ?? '').includes(fragment))
    if (!row) throw new Error(`no row contains "${fragment}"`)
    return row
  }

  it.each(['click', 'keyboard'] as const)('Obligations: the product and the parties of the selected obligation (%s)', async (how) => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    render(<App session={session} />)
    await user.keyboard('5')
    // Obligations lists the rows of one agent: the creditor of the fee.
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Agent' }), 'v_scheme')
    await waitFor(() => rowWith(screen.getByRole('listbox', { name: 'Obligations' }), 'inv_fee_1'))
    await user.click(rowWith(screen.getByRole('listbox', { name: 'Obligations' }), 'inv_fee_1'))
    const detail = () => screen.getByRole('region', { name: 'Obligations detail' })
    const open = async (id: string) => {
      const action = within(detail()).getByRole('button', { name: `Open in Flows: ${id}` })
      if (how === 'click') await user.click(action)
      else {
        // The action is the tab stop after the link of its id.
        within(detail()).getAllByRole('button', { name: id })[0].focus()
        await user.tab()
        expect(action).toHaveFocus()
        await user.keyboard('{Enter}')
      }
      await settle()
    }
    // The invoice id has its link and no such action.
    expect(within(detail()).getByRole('button', { name: 'inv_fee_1' })).toHaveAttribute('data-link-kind', 'invoice')
    expect(within(detail()).queryByRole('button', { name: 'Open in Flows: inv_fee_1' })).toBeNull()
    const selected = ui(session).selected.obligation

    const arrivals = watchFlows(session)
    await open('p_scheme')
    expectOnFlows(session, arrivals, { kind: 'product', id: 'p_scheme' })
    // The obligation is still the selected one on return.
    await user.keyboard('5')
    expect(ui(session).selected.obligation).toBe(selected)
    arrivals.length = 0
    await open('v_issuer')
    expectOnFlows(session, arrivals, { kind: 'vendor', id: 'v_issuer' })
    session.stop()
  })

  it('Messages: the agent and the product of the selected message; an agent the snapshot lacks stays and says so', async () => {
    const user = userEvent.setup()
    const { session, es } = await connect(createServer())
    render(<App session={session} />)
    const message = (seq: number, id: string, agent: string) =>
      es.emit({
        event: 'operator_message_event',
        seq,
        data: { tick_id: 5, message_id: id, severity: 'warning', message_type: 'note', agent_id: agent, product_id: 'p_card' },
      })
    message(1, 'm_here', 'pop_a')
    message(2, 'm_gone', 'v_gone')
    await user.keyboard('6')
    const list = await screen.findByRole('listbox', { name: 'Messages' })
    const detail = () => screen.getByRole('region', { name: 'Messages detail' })
    await waitFor(() => expect(within(list).getAllByRole('option')).toHaveLength(2))

    await user.click(rowWith(list, 'm_gone'))
    const before = ui(session)
    const arrivals = watchFlows(session)
    await user.click(within(detail()).getByRole('button', { name: 'Open in Flows: v_gone' }))
    expect(arrivals).toEqual([])
    expect(ui(session)).toEqual(before)
    expect(screen.getByRole('status', { name: 'Link notice' })).toHaveTextContent('v_gone is not in the snapshot: no party has that id.')

    await user.click(rowWith(list, 'm_here'))
    await user.click(within(detail()).getByRole('button', { name: 'Open in Flows: pop_a' }))
    await settle()
    expectOnFlows(session, arrivals, { kind: 'pop', id: 'pop_a' })
    await user.keyboard('6')
    arrivals.length = 0
    await user.click(within(screen.getByRole('region', { name: 'Messages detail' })).getByRole('button', { name: 'Open in Flows: p_card' }))
    await settle()
    expectOnFlows(session, arrivals, { kind: 'product', id: 'p_card' })
    session.stop()
  })

  it('Logs: the pane links nothing, so it offers no action', async () => {
    const user = userEvent.setup()
    const { session, es } = await connect(createServer())
    render(<App session={session} />)
    es.emit({
      event: 'action_outcome',
      seq: 1,
      data: { tick_id: 5, action_type: 'Transact', intent_kind: 'Spend', pop_id: 'pop_a', vendor_id: 'v_scheme', product_id: 'p_scheme' },
    })
    await user.keyboard('7')
    const list = await screen.findByRole('listbox', { name: 'Log lines' })
    await user.click(await waitFor(() => rowWith(list, 'pop_a')))
    const detail = screen.getByRole('region', { name: 'Logs detail' })
    expect(detail).toHaveTextContent('product_id: p_scheme')
    expect(within(detail).queryAllByRole('button')).toHaveLength(0)
    expect(document.querySelector('[data-flow-link]')).toBeNull()
    session.stop()
  })
})
