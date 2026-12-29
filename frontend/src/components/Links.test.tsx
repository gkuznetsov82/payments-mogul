// Handoff 94 criterion 10 for the shared link and detail-pane components
// (spec 60 §In-app links; §Selected-row detail): a link is a button whose
// text is the literal id; Enter activates it; a detail pane links its party,
// product and invoice ids and reads the same with and without links. Ids are
// fixture data of an invented world.

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, settle } from '../test/harness'
import type { Payload } from '../types'
import { DetailPane } from './DetailPane'
import { IdLink } from './IdLink'

function inSession(session: Session, node: ReactNode) {
  return render(<SessionContext.Provider value={session}>{node}</SessionContext.Provider>)
}

const ui = (session: Session) => session.getState().ui
const pane = () => screen.getByTestId('detail-pane')
const links = () => within(pane()).queryAllByRole('button')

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

  it('reads the same with and without links, one field per line', async () => {
    const { session } = await connect(createServer())
    const sections = [{ heading: 'latest settlement', record: { invoice_id: 'inv_fee_1', creditor_agent_id: 'v_scheme', mode: 'autopay' } }]
    const plain = render(<DetailPane label="Probe detail" title="value_transfer_event" record={TRANSFER} sections={sections} />)
    const text = pane().textContent
    expect(links()).toHaveLength(0)
    plain.unmount()

    inSession(session, <DetailPane label="Probe detail" title="value_transfer_event" record={TRANSFER} sections={sections} links />)
    expect(pane().textContent).toBe(text)
    const lines = (text ?? '').split('\n')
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
    first.unmount()

    const second = inSession(session, <DetailPane label="Probe detail" title="v_issuer" record={{ note: 'v_issuer' }} links />)
    expect(links()).toHaveLength(0)
    second.unmount()

    inSession(session, <DetailPane label="Probe detail" title={null} record={{ agent_id: 'v_issuer' }} links />)
    expect(links()).toHaveLength(0)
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
    await user.tab()
    expect(screen.getByRole('button', { name: 'v_scheme' })).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'v_scheme' } })
    session.stop()
  })
})
