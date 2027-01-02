// Handoff 93 criterion 11 (with 14–18 where the Obligations section carries
// them) and handoff 94 criteria 4, 7 and 10 (spec 60 §Web client filters and
// World layout, Obligations; §In-app links, Detail panes). The ids below are
// fixture data of an invented world.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, rec, settle } from '../test/harness'
import type { Call, MockServer } from '../test/harness'
import type { HistoryRecord, Obligation, Payload, Snapshot } from '../types'
import { Obligations } from './Obligations'

const money = (amount: string, currency = 'USD') => ({ amount, currency })

function ob(id: string, creditor: string, debtor: string, extra: Payload = {}): Obligation {
  return {
    tick_id: 5,
    invoice_id: id,
    invoice_category: 'fee',
    settlement_demand_id: null,
    accrual_date: '2030-03-05',
    invoice_issue_date: '2030-03-06',
    payment_due_date: '2030-03-09',
    creditor_agent_id: creditor,
    debtor_agent_id: debtor,
    amount: money('10.00'),
    status: 'invoiced',
    payable: true,
    settlement_status: 'pending',
    on_hold: false,
    last_resolution: null,
    ...extra,
  }
}

/** Rows that tell the four party rules apart: one where creditor and debtor
 *  are the same agent, two owed by a Pop (one of them to `MAL`), one held,
 *  one non-payable. */
function obligations(): Obligation[] {
  return [
    ob('inv_fee_1', 'v_scheme', 'v_issuer', { amount: money('42.10') }),
    ob('inv_sd_1', 'v_scheme', 'v_issuer', {
      invoice_category: 'settlement_demand',
      settlement_demand_id: 'sd_clearing',
      invoice_issue_date: '2030-03-05',
      payment_due_date: '2030-03-05',
      amount: money('1234.50'),
      on_hold: true,
      last_resolution: {
        tick_id: 5,
        invoice_id: 'inv_sd_1',
        settled_amount: money('0.00'),
        residual_amount: money('1234.50'),
        mode: 'autopay_skipped_hold',
        final_status: 'failed',
      },
    }),
    ob('inv_self', 'v_issuer', 'v_issuer', { invoice_issue_date: '2030-03-04' }),
    ob('inv_load', 'v_scheme', 'pop_a', { invoice_category: 'settlement_demand', settlement_demand_id: 'sd_load' }),
    ob('inv_mal', 'MAL_X', 'pop_a', { invoice_category: 'settlement_demand', settlement_demand_id: 'sd_absorb' }),
    ob('inv_adv', 'v_issuer', 'v_scheme', {
      invoice_issue_date: '2030-03-07',
      payable: false,
      settlement_status: 'netted_internal',
    }),
  ]
}

function fixture(overrides: Partial<Snapshot> = {}): Snapshot {
  return makeSnapshot({ obligations: obligations(), ...overrides })
}

/** Let the store notify and React render. */
async function flush(): Promise<void> {
  await act(async () => {
    await settle()
  })
}

function show(session: Session) {
  return render(
    <SessionContext.Provider value={session}>
      <Obligations />
    </SessionContext.Provider>,
  )
}

async function mount(snapshot: Snapshot = fixture()) {
  const server = createServer({ snapshot })
  const { session, es } = await connect(server)
  const view = show(session)
  return { server, session, es, view }
}

const list = () => screen.getByRole('listbox', { name: 'Obligations' })
const rows = () => within(list()).queryAllByRole('option')
const rowIds = () => rows().map((row) => (row.textContent ?? '').split(' · ')[0])
const row = (id: string) => {
  const found = rows().find((el) => (el.textContent ?? '').split(' · ')[0] === id)
  if (!found) throw new Error(`no row ${id}`)
  return found
}
const selector = (name: string) => screen.getByRole<HTMLSelectElement>('combobox', { name })
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
const pane = () => screen.getByRole('region', { name: 'Obligations detail' })
/** Handoff 103 (spec 60 §Open in Flows): a party id or a product id of a
 *  detail pane is followed by a second action, `Open in Flows`. */
const isFlowLink = (el: Element) => el.hasAttribute('data-flow-link')

async function choose(name: string, value: string): Promise<void> {
  fireEvent.change(selector(name), { target: { value } })
  await flush()
}

async function clickRow(id: string): Promise<void> {
  fireEvent.click(row(id))
  await flush()
}

const ACTION_BUTTONS = ['Pay now', 'Hold', 'Release hold']
const hint = () => screen.getByTestId('obligation-action-hint')
const actionCalls = (server: { calls: { path: string }[] }) => server.calls.filter((c) => c.path.startsWith('/actions/'))

/** Manual reconnect on the mocked server: the attempt reads the snapshot and
 *  opens a new stream, which the test accepts. */
async function reconnect(session: Session): Promise<void> {
  session.reconnect()
  await flush()
  MockEventSource.last.open()
  await flush()
}

/** A message that names one open invoice, as the stream delivers it. */
function messageFor(invoiceId: string, seq: number) {
  return {
    event: 'operator_message_event',
    data: { tick_id: 5, message_id: `msg_${seq}`, severity: 'warning', message_type: 'payment_overdue', invoice_id: invoiceId },
    seq,
  }
}

describe('Obligations section', () => {
  beforeEach(() => MockEventSource.reset())

  it('builds the agent selector from the snapshot: vendors, MAL, Pops, default the first', async () => {
    const { session } = await mount()
    const agent = selector('Agent')
    expect(Array.from(agent.options).map((o) => o.value)).toEqual(['v_issuer', 'v_scheme', 'MAL_X', 'pop_a'])
    expect(agent.value).toBe('v_issuer')
    expect(selector('Role').value).toBe('creditor')
    expect(selector('Queue').value).toBe('issued')
    // The two switches hold the contract's own tokens and nothing else.
    expect(Array.from(selector('Role').options).map((o) => o.value)).toEqual(['creditor', 'debtor'])
    expect(Array.from(selector('Queue').options).map((o) => o.value)).toEqual(['issued', 'received'])
    session.stop()
  })

  it('applies the four party rules for the selected agent', async () => {
    const { session } = await mount()
    // creditor + issued: creditor is the agent, the self-owed row included.
    expect(rowIds()).toEqual(['inv_self', 'inv_adv'])
    // creditor + received: creditor is the agent and the debtor is not.
    await choose('Queue', 'received')
    expect(rowIds()).toEqual(['inv_adv'])
    // debtor + received: debtor is the agent, the self-owed row included.
    await choose('Role', 'debtor')
    expect(rowIds()).toEqual(['inv_self', 'inv_sd_1', 'inv_fee_1'])
    // debtor + issued: debtor is the agent and the creditor is not.
    await choose('Queue', 'issued')
    expect(rowIds()).toEqual(['inv_sd_1', 'inv_fee_1'])
    session.stop()
  })

  it('scopes by a Pop and by MAL, and sorts by issue date then invoice id', async () => {
    const { session } = await mount()
    await choose('Agent', 'pop_a')
    expect(rows()).toHaveLength(0)
    expect(list()).toHaveTextContent('(no obligations matching current filters)')
    await choose('Role', 'debtor')
    expect(rowIds()).toEqual(['inv_load', 'inv_mal'])
    await choose('Agent', 'MAL_X')
    expect(rows()).toHaveLength(0)
    await choose('Role', 'creditor')
    expect(rowIds()).toEqual(['inv_mal'])
    await choose('Agent', 'v_scheme')
    expect(rowIds()).toEqual(['inv_sd_1', 'inv_fee_1', 'inv_load'])
    session.stop()
  })

  it('breaks an issue-date tie by invoice id, whatever the snapshot order', async () => {
    const { session } = await mount(
      fixture({
        obligations: [
          ob('inv_c', 'v_issuer', 'v_scheme'),
          ob('inv_a', 'v_issuer', 'v_scheme'),
          ob('inv_b', 'v_issuer', 'v_scheme', { invoice_issue_date: '2030-03-01' }),
        ],
      }),
    )
    expect(rowIds()).toEqual(['inv_b', 'inv_a', 'inv_c'])
    session.stop()
  })

  it('takes the list from the snapshot only: stream events do not add or close a row', async () => {
    const { session, es } = await mount()
    await choose('Role', 'debtor')
    expect(rowIds()).toEqual(['inv_sd_1', 'inv_fee_1'])
    es.emit({
      event: 'invoice_transaction_event',
      data: { ...ob('inv_new', 'v_scheme', 'v_issuer'), tick_id: 6 },
      seq: 1,
    })
    es.emit({
      event: 'settlement_resolution_event',
      data: {
        tick_id: 6,
        invoice_id: 'inv_fee_1',
        mode: 'manual',
        settled_amount: money('42.10'),
        residual_amount: money('0.00'),
        final_status: 'paid',
      },
      seq: 2,
    })
    await flush()
    // The session applied both events (their lines exist) ...
    expect(session.getState().logs.pipeline.map((e) => e.event)).toEqual(['invoice_transaction_event'])
    expect(session.getState().logs.books.map((e) => e.event)).toEqual(['settlement_resolution_event'])
    // ... and the list is still the snapshot's.
    expect(rowIds()).toEqual(['inv_sd_1', 'inv_fee_1'])
    expect(row('inv_fee_1').textContent).toContain(' · pending')
    expect(screen.getByTestId('obligations-note')).toHaveTextContent('2 of 6')
    // The next snapshot is what changes it.
    es.emit({
      event: 'state_snapshot',
      data: fixture({
        tick_id: 6,
        last_event_seq: 2,
        obligations: [
          ...obligations().filter((o) => o.invoice_id !== 'inv_fee_1'),
          ob('inv_new', 'v_scheme', 'v_issuer'),
        ],
      }),
      seq: 3,
    })
    await flush()
    expect(rowIds()).toEqual(['inv_sd_1', 'inv_new'])
    session.stop()
  })

  it('shows category, amount with currency, dates and status, and marks held and non-payable rows', async () => {
    const { session } = await mount()
    await choose('Agent', 'v_scheme')
    expect(row('inv_fee_1').textContent).toBe(
      'inv_fee_1 · open · fee · 42.10 USD · accrual=2030-03-05 issue=2030-03-06 due=2030-03-09 · pending',
    )
    expect(row('inv_fee_1')).toHaveClass('tone-warning')
    // The status of a row with a resolution is that resolution's final status.
    expect(row('inv_sd_1').textContent).toBe(
      'inv_sd_1 · open · settlement_demand · 1,234.50 USD · accrual=2030-03-05 issue=2030-03-05 due=2030-03-05 · failed (held)',
    )
    expect(row('inv_sd_1')).toHaveClass('tone-alert')
    expect(row('inv_fee_1').textContent).not.toContain('(held)')
    await choose('Agent', 'v_issuer')
    expect(row('inv_adv').textContent).toContain('netted_internal (non-payable)')
    expect(screen.getByTestId('obligations-note')).toHaveTextContent('Open obligations from the snapshot: 2 of 6')
    session.stop()
  })

  it('renders amounts at amount_scale_dp', async () => {
    const base = makeSnapshot()
    const { session } = await mount(fixture({ config: { ...base.config, amount_scale_dp: 3 } }))
    await choose('Agent', 'v_scheme')
    expect(row('inv_fee_1').textContent).toContain('42.100 USD')
    session.stop()
  })

  it('takes the currency of a bare-number amount from the row', async () => {
    const { session } = await mount(
      fixture({ obligations: [ob('inv_n', 'v_issuer', 'v_scheme', { amount: 1500, currency: 'EUR' })] }),
    )
    expect(row('inv_n').textContent).toContain(' · 1,500.00 EUR · ')
    session.stop()
  })

  it('says so when the snapshot carries no obligations[]', async () => {
    const { session } = await mount(fixture({ obligations: undefined }))
    expect(session.getState().snapshot).not.toBeNull()
    expect(session.getState().snapshot).not.toHaveProperty('obligations')
    expect(rows()).toHaveLength(0)
    expect(list()).toHaveTextContent('(the snapshot carries no obligations[])')
    expect(screen.getByTestId('obligations-note')).toHaveTextContent('0 of 0')
    for (const name of ['Pay now', 'Hold', 'Release hold']) expect(button(name)).toBeDisabled()
    session.stop()
  })

  it('omits fields the snapshot does not carry and shows payload text literally', async () => {
    const bare: Obligation = { invoice_id: 'inv_<b>[x]</b>', creditor_agent_id: 'v_issuer', debtor_agent_id: 'v_scheme' }
    const { session, view } = await mount(fixture({ obligations: [bare] }))
    expect(rows()).toHaveLength(1)
    expect(rows()[0].textContent).toBe('inv_<b>[x]</b> · open · pending')
    expect(view.container.querySelector('b')).toBeNull()
    fireEvent.click(rows()[0])
    await flush()
    expect(pane()).toHaveTextContent('invoice_id: inv_<b>[x]</b>')
    // No `last_resolution` key on the row: the pane adds no such heading.
    expect(pane()).not.toHaveTextContent('last_resolution')
    expect(button('Pay now')).toBeEnabled()
    session.stop()
  })

  it('disables the three actions while no row is selected', async () => {
    const { server, session } = await mount()
    for (const name of ['Pay now', 'Hold', 'Release hold']) expect(button(name)).toBeDisabled()
    expect(pane()).toHaveTextContent('(no row selected)')
    fireEvent.click(button('Pay now'))
    await flush()
    expect(server.calls.filter((c) => c.path.startsWith('/actions/'))).toHaveLength(0)
    session.stop()
  })

  it('posts each action to its endpoint with entity_type and entity_id', async () => {
    const { server, session } = await mount()
    await choose('Role', 'debtor')
    await clickRow('inv_fee_1')
    expect(row('inv_fee_1')).toHaveAttribute('aria-selected', 'true')
    const actions: [string, string][] = [
      ['Pay now', '/actions/pay_now'],
      ['Hold', '/actions/hold'],
      ['Release hold', '/actions/release_hold'],
    ]
    for (const [name, path] of actions) {
      expect(button(name)).toBeEnabled()
      fireEvent.click(button(name))
      await flush()
      const calls = server.callsTo('POST', path)
      expect(calls).toHaveLength(1)
      expect(calls[0].body).toEqual({ entity_type: 'invoice', entity_id: 'inv_fee_1' })
    }
    expect(server.calls.filter((c) => c.path.startsWith('/actions/'))).toHaveLength(3)
    session.stop()
  })

  it('reads the snapshot again after an action and shows the changed on_hold', async () => {
    const { server, session } = await mount()
    await choose('Role', 'debtor')
    await clickRow('inv_fee_1')
    expect(row('inv_fee_1').textContent).not.toContain('(held)')
    const reads = server.callsTo('GET', '/snapshot').length
    server.handlers['POST /actions/hold'] = (call) => {
      server.snapshot = fixture({
        obligations: obligations().map((o) => (o.invoice_id === call.body?.entity_id ? { ...o, on_hold: true } : o)),
      })
      return { body: { ok: true, accepted: true, action: 'hold', ...call.body } }
    }
    fireEvent.click(button('Hold'))
    await flush()
    expect(server.callsTo('GET', '/snapshot').length).toBeGreaterThan(reads)
    await waitFor(() => expect(row('inv_fee_1').textContent).toContain('(held)'))
    // The row stayed selected and the pane follows the new snapshot.
    expect(row('inv_fee_1')).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('on_hold: true')
    session.stop()
  })

  it('exposes no payment action for a non-payable advisement', async () => {
    const { server, session } = await mount()
    await clickRow('inv_adv')
    for (const name of ['Pay now', 'Hold', 'Release hold']) {
      expect(screen.queryByRole('button', { name })).toBeNull()
    }
    expect(screen.getByTestId('obligation-no-action')).toHaveTextContent('non-payable advisement')
    // The pane still shows the record.
    expect(pane()).toHaveTextContent('payable: false')
    // Another row brings the buttons back.
    await clickRow('inv_self')
    expect(button('Pay now')).toBeEnabled()
    expect(server.calls.filter((c) => c.path.startsWith('/actions/'))).toHaveLength(0)
    session.stop()
  })

  it('shows every invoice field and the latest settlement in the detail pane', async () => {
    const { session } = await mount()
    await choose('Role', 'debtor')
    await clickRow('inv_sd_1')
    const text = pane().textContent ?? ''
    expect(text.startsWith('inv_sd_1')).toBe(true)
    for (const line of [
      'invoice_id: inv_sd_1',
      'invoice_category: settlement_demand',
      'settlement_demand_id: sd_clearing',
      'creditor_agent_id: v_scheme',
      'debtor_agent_id: v_issuer',
      'amount: {"amount": "1234.50", "currency": "USD"}',
      'payment_due_date: 2030-03-05',
      'on_hold: true',
      'payable: true',
    ]) {
      expect(text).toContain(line)
    }
    // The settlement is its own headed block, not a field of the invoice.
    expect(text).not.toContain('last_resolution:')
    const [, settlement] = text.split('last_resolution')
    expect(settlement).toContain('final_status: failed')
    expect(settlement).toContain('mode: autopay_skipped_hold')
    expect(settlement).toContain('residual_amount: {"amount": "1234.50", "currency": "USD"}')
    // The pane does not replace the buttons.
    expect(button('Release hold')).toBeEnabled()

    await clickRow('inv_fee_1')
    const [, none] = (pane().textContent ?? '').split('last_resolution')
    expect(none.trim()).toBe('(none)')
    session.stop()
  })

  it('treats a selection outside the scoped list as no selection', async () => {
    const { session } = await mount()
    await clickRow('inv_self')
    expect(button('Pay now')).toBeEnabled()
    await choose('Agent', 'v_scheme')
    expect(rows().every((el) => el.getAttribute('aria-selected') === 'false')).toBe(true)
    expect(button('Pay now')).toBeDisabled()
    expect(pane()).toHaveTextContent('(no row selected)')
    session.stop()
  })

  it('clears the selection when the selected obligation leaves obligations[]', async () => {
    const { session, es } = await mount()
    await choose('Role', 'debtor')
    await clickRow('inv_fee_1')
    expect(pane()).toHaveTextContent('invoice_id: inv_fee_1')
    es.emit({
      event: 'state_snapshot',
      data: fixture({ tick_id: 6, obligations: obligations().filter((o) => o.invoice_id !== 'inv_fee_1') }),
      seq: 1,
    })
    await flush()
    expect(rowIds()).toEqual(['inv_sd_1'])
    expect(session.getState().ui.selected.obligation).toBeNull()
    expect(pane()).toHaveTextContent('(no row selected)')
    for (const name of ['Pay now', 'Hold', 'Release hold']) expect(button(name)).toBeDisabled()
    session.stop()
  })

  it('keeps a paid row without an action', async () => {
    const paid = ob('inv_paid', 'v_issuer', 'v_scheme', {
      last_resolution: { invoice_id: 'inv_paid', final_status: 'paid' },
    })
    const { session } = await mount(fixture({ obligations: [paid] }))
    expect(row('inv_paid')).toHaveClass('tone-ok')
    await clickRow('inv_paid')
    expect(button('Pay now')).toBeDisabled()
    session.stop()
  })

  it('moves the agent selector to its default when its value leaves the snapshot', async () => {
    const { session, es } = await mount()
    await choose('Agent', 'pop_a')
    expect(selector('Agent').value).toBe('pop_a')
    es.emit({ event: 'state_snapshot', data: fixture({ tick_id: 6, pops: {} }), seq: 1 })
    await flush()
    expect(Array.from(selector('Agent').options).map((o) => o.value)).toEqual(['v_issuer', 'v_scheme', 'MAL_X'])
    expect(selector('Agent').value).toBe('v_issuer')
    expect(rowIds()).toEqual(['inv_self', 'inv_adv'])
    session.stop()
  })

  it('keeps scope and selection in the session store across leaving the section', async () => {
    const { session, view } = await mount()
    await choose('Agent', 'v_scheme')
    await clickRow('inv_load')
    expect(session.getState().ui.scope.obligationsAgent).toBe('v_scheme')
    expect(session.getState().ui.selected.obligation).toBe('inv_load')
    view.unmount()
    show(session)
    expect(selector('Agent').value).toBe('v_scheme')
    expect(row('inv_load')).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('invoice_id: inv_load')
    session.stop()
  })

  it('shows a row another section selected through the store (drill-through)', async () => {
    const { session } = await mount()
    act(() => {
      session.setScope('obligationsAgent', 'v_scheme')
      session.select('obligation', 'inv_sd_1')
    })
    await flush()
    expect(row('inv_sd_1')).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('invoice_id: inv_sd_1')
    session.stop()
  })

  it('opens on the correlated obligation after a message drill-through', async () => {
    const { session, es } = await mount()
    await choose('Agent', 'pop_a')
    await choose('Role', 'debtor')
    await choose('Queue', 'received')
    es.emit({
      event: 'operator_message_event',
      data: {
        tick_id: 5,
        message_id: 'msg_1',
        severity: 'warning',
        message_type: 'autopay_skipped_hold',
        agent_id: 'v_issuer',
        invoice_id: 'inv_sd_1',
      },
      seq: 1,
    })
    await flush()
    const [entry] = session.getState().messages
    let opened = false
    await act(async () => {
      opened = await session.drillToObligation(entry.id)
    })
    await flush()
    expect(opened).toBe(true)
    // The scope moved to where the row is listed, and the row is selected.
    expect(selector('Agent').value).toBe('v_scheme')
    expect(selector('Role').value).toBe('creditor')
    expect(selector('Queue').value).toBe('issued')
    expect(row('inv_sd_1')).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('invoice_id: inv_sd_1')
    expect(button('Release hold')).toBeEnabled()
    session.stop()
  })

  it('disables the three actions while no stream is live and sends nothing, until Reconnect', async () => {
    // Spec 60 §Web client, Shell; spec 12 §Web client (handoff 93 review
    // follow-up 1): obligation actions are disabled after Exit.
    const { server, session } = await mount()
    await choose('Role', 'debtor')
    await clickRow('inv_fee_1')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeEnabled()
    expect(hint()).toHaveTextContent('Actions apply to inv_fee_1.')

    act(() => session.exit())
    await flush()
    expect(session.getState().conn).toBe('exited')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeDisabled()
    // The reason is on the page, beside the buttons.
    expect(hint()).toHaveTextContent('No live stream: actions are disabled. Reconnect first.')
    const user = userEvent.setup()
    for (const name of ACTION_BUTTONS) {
      fireEvent.click(button(name))
      await user.click(button(name))
    }
    await flush()
    expect(actionCalls(server)).toHaveLength(0)
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)

    // The selection and the detail pane are the operator's own view: unaffected.
    expect(session.getState().ui.selected.obligation).toBe('inv_fee_1')
    expect(row('inv_fee_1')).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('invoice_id: inv_fee_1')
    expect(rowIds()).toEqual(['inv_sd_1', 'inv_fee_1'])
    // Scope selectors and the list stay usable without a stream.
    for (const name of ['Agent', 'Role', 'Queue']) expect(selector(name)).toBeEnabled()
    await clickRow('inv_sd_1')
    expect(pane()).toHaveTextContent('invoice_id: inv_sd_1')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeDisabled()
    await clickRow('inv_fee_1')

    await reconnect(session)
    expect(session.getState().conn).toBe('live')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeEnabled()
    expect(hint()).toHaveTextContent('Actions apply to inv_fee_1.')
    expect(row('inv_fee_1')).toHaveAttribute('aria-selected', 'true')
    fireEvent.click(button('Hold'))
    await flush()
    expect(actionCalls(server)).toHaveLength(1)
    expect(server.callsTo('POST', '/actions/hold')[0].body).toEqual({ entity_type: 'invoice', entity_id: 'inv_fee_1' })
    session.stop()
  })

  it('disables the actions between retries and while a reconnect attempt is running', async () => {
    const { server, session, es } = await mount()
    await clickRow('inv_self')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeEnabled()

    // The stream is lost: the client waits for its next automatic attempt.
    act(() => es.fail())
    await flush()
    expect(session.getState().conn).toBe('waiting')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeDisabled()
    expect(hint()).toHaveTextContent('No live stream')

    // The attempt has read the snapshot but its stream is not open yet.
    act(() => session.reconnect())
    await flush()
    expect(session.getState().conn).toBe('connecting')
    for (const name of ACTION_BUTTONS) {
      expect(button(name)).toBeDisabled()
      fireEvent.click(button(name))
    }
    await flush()
    expect(actionCalls(server)).toHaveLength(0)
    expect(row('inv_self')).toHaveAttribute('aria-selected', 'true')

    act(() => MockEventSource.last.open())
    await flush()
    expect(session.getState().conn).toBe('live')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeEnabled()
    session.stop()
  })

  it('keeps the non-payable notice of the selected row while no stream is live', async () => {
    const { session } = await mount()
    await clickRow('inv_adv')
    act(() => session.exit())
    await flush()
    // A non-payable advisement has no action with or without a stream.
    for (const name of ACTION_BUTTONS) expect(screen.queryByRole('button', { name })).toBeNull()
    expect(screen.getByTestId('obligation-no-action')).toHaveTextContent('inv_adv is a non-payable advisement')
    expect(pane()).toHaveTextContent('invoice_id: inv_adv')
    session.stop()
  })

  it('takes keyboard focus on its list when it opens after a drill-through, once', async () => {
    // Spec 60 §Web client, Sections: a successful drill-through moves keyboard
    // focus to the Obligations list. The section is rendered here as the shell
    // renders it: after the drill-through switched to it.
    const { session, es, view } = await mount()
    view.unmount()
    es.emit(messageFor('inv_sd_1', 1))
    await settle()
    const [entry] = session.getState().messages
    expect(await session.drillToObligation(entry.id)).toBe(true)

    const shown = show(session)
    await flush()
    expect(row('inv_sd_1')).toHaveAttribute('aria-selected', 'true')
    expect(list()).toHaveFocus()
    // The keyboard goes on from the selected row.
    const user = userEvent.setup()
    await user.keyboard('{ArrowDown}')
    await flush()
    expect(session.getState().ui.selected.obligation).toBe('inv_fee_1')
    expect(row('inv_fee_1')).toHaveAttribute('aria-selected', 'true')
    expect(list()).toHaveFocus()

    // Leaving and returning does not take focus again: the request was used.
    shown.unmount()
    expect(document.body).toHaveFocus()
    show(session)
    await flush()
    expect(list()).not.toHaveFocus()
    expect(document.body).toHaveFocus()
    expect(session.consumeFocus('obligations')).toBe(false)
    session.stop()
  })

  it('takes the drill-through focus under StrictMode, where effects run twice', async () => {
    // frontend/src/main.tsx renders the app in StrictMode: in development the
    // effect that takes the request runs, is cleaned up and runs again.
    const { session, es, view } = await mount()
    view.unmount()
    es.emit(messageFor('inv_fee_1', 1))
    await settle()
    const [entry] = session.getState().messages
    expect(await session.drillToObligation(entry.id)).toBe(true)

    render(
      <StrictMode>
        <SessionContext.Provider value={session}>
          <Obligations />
        </SessionContext.Provider>
      </StrictMode>,
    )
    await flush()
    expect(row('inv_fee_1')).toHaveAttribute('aria-selected', 'true')
    expect(list()).toHaveFocus()
    // Later renders of the same visit leave focus where the operator puts it.
    selector('Role').focus()
    await choose('Role', 'debtor')
    expect(selector('Role')).toHaveFocus()
    session.stop()
  })

  it('does not take focus when it is shown without a drill-through', async () => {
    const { session, es } = await mount()
    await flush()
    expect(list()).not.toHaveFocus()
    expect(document.body).toHaveFocus()

    // A selection made in the list, by another section's store write or by a
    // snapshot is not a drill-through.
    act(() => session.select('obligation', 'inv_self'))
    await flush()
    expect(row('inv_self')).toHaveAttribute('aria-selected', 'true')
    expect(list()).not.toHaveFocus()

    // A drill-through that finds no obligation, open or closed, asks for no
    // focus either.
    es.emit(messageFor('inv_already_paid', 1))
    await settle()
    const [entry] = session.getState().messages
    let opened = true
    await act(async () => {
      opened = await session.drillToObligation(entry.id)
    })
    await flush()
    expect(opened).toBe(false)
    expect(list()).not.toHaveFocus()
    expect(session.consumeFocus('obligations')).toBe(false)
    session.stop()
  })

  it('takes the drill-through focus when the target is the row already selected', async () => {
    // The selection does not change, so nothing but the request itself says
    // that a drill-through happened. A request left pending would move focus
    // at some later, unrelated visit.
    const { session, es } = await mount()
    await choose('Agent', 'v_scheme')
    await clickRow('inv_sd_1')
    selector('Queue').focus()
    expect(selector('Queue')).toHaveFocus()
    es.emit(messageFor('inv_sd_1', 1))
    await flush()
    const [entry] = session.getState().messages
    await act(async () => {
      await session.drillToObligation(entry.id)
    })
    await flush()
    expect(session.getState().ui.selected.obligation).toBe('inv_sd_1')
    expect(list()).toHaveFocus()
    expect(session.consumeFocus('obligations')).toBe(false)
    session.stop()
  })

  it('takes the drill-through focus on the list even when the scope shows no row', async () => {
    // An obligation that names no creditor cannot move the agent selector to
    // it, so the scoped list may not show the row. The list is still there.
    const orphan = ob('inv_orphan', 'v_scheme', 'v_issuer')
    delete orphan.creditor_agent_id
    const { session, es, view } = await mount(fixture({ obligations: [orphan] }))
    view.unmount()
    es.emit(messageFor('inv_orphan', 1))
    await settle()
    const [entry] = session.getState().messages
    expect(await session.drillToObligation(entry.id)).toBe(true)
    show(session)
    await flush()
    expect(rows()).toHaveLength(0)
    expect(list()).toHaveTextContent('(no obligations matching current filters)')
    expect(list()).toHaveFocus()
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeDisabled()
    session.stop()
  })

  it('returns the selectors to their defaults and clears the selection on a world reset', async () => {
    const { session, es } = await mount()
    await choose('Agent', 'v_scheme')
    await choose('Role', 'debtor')
    await choose('Queue', 'received')
    await clickRow('inv_adv')
    expect(session.getState().ui.selected.obligation).toBe('inv_adv')
    expect(screen.queryByRole('button', { name: 'Pay now' })).toBeNull()
    // The new world carries the same rows, so only the reset can clear them.
    es.emit({
      event: 'world_restarted',
      data: { world_generation: 1, tick_id: 0, snapshot: fixture({ world_generation: 1, tick_id: 0 }) },
      seq: 1,
    })
    await flush()
    expect(session.getState().ui.scope).toEqual({})
    expect(session.getState().ui.selected.obligation).toBeNull()
    expect(selector('Agent').value).toBe('v_issuer')
    expect(selector('Role').value).toBe('creditor')
    expect(selector('Queue').value).toBe('issued')
    expect(rowIds()).toEqual(['inv_self', 'inv_adv'])
    expect(rows().every((el) => el.getAttribute('aria-selected') === 'false')).toBe(true)
    expect(pane()).toHaveTextContent('(no row selected)')
    for (const name of ['Pay now', 'Hold', 'Release hold']) expect(button(name)).toBeDisabled()
    session.stop()
  })

  it('is operable by keyboard: selectors, list and action buttons', async () => {
    const user = userEvent.setup()
    const { server, session } = await mount()
    await user.tab()
    expect(selector('Agent')).toHaveFocus()
    await user.tab()
    expect(selector('Role')).toHaveFocus()
    await user.tab()
    expect(selector('Queue')).toHaveFocus()
    await user.tab()
    expect(selector('Status')).toHaveFocus()
    // The filter bar: its selectors, the tick bounds and the text box.
    for (const name of ['Category', 'Hold', 'Due']) {
      await user.tab()
      expect(selector(name)).toHaveFocus()
    }
    for (const name of ['Tick from', 'Tick to']) {
      await user.tab()
      expect(screen.getByRole('spinbutton', { name })).toHaveFocus()
    }
    await user.tab()
    expect(screen.getByRole('searchbox', { name: 'Text' })).toHaveFocus()
    // Clear filters (nothing to clear) and the action buttons (nothing
    // selected) are disabled and skipped: the list is next.
    await user.tab()
    expect(list()).toHaveFocus()
    await user.keyboard('{ArrowDown}')
    await flush()
    expect(rows()[0]).toHaveAttribute('aria-selected', 'true')
    expect(session.getState().ui.selected.obligation).toBe('inv_self')
    await user.keyboard('{End}')
    await flush()
    expect(session.getState().ui.selected.obligation).toBe('inv_adv')
    await user.keyboard('{ArrowUp}')
    await flush()
    expect(session.getState().ui.selected.obligation).toBe('inv_self')
    expect(pane()).toHaveTextContent('invoice_id: inv_self')
    // With a row selected the buttons are in the tab order, before the list.
    await user.tab({ shift: true })
    expect(button('Release hold')).toHaveFocus()
    await user.keyboard('{Enter}')
    await flush()
    expect(server.callsTo('POST', '/actions/release_hold').map((c) => c.body)).toEqual([
      { entity_type: 'invoice', entity_id: 'inv_self' },
    ])
    session.stop()
  })

  it('renders before the first snapshot with nothing to act on', () => {
    const session = newSession(createServer())
    show(session)
    expect(list()).toHaveTextContent('(no snapshot yet)')
    expect(selector('Agent')).toBeDisabled()
    expect(selector('Agent').options).toHaveLength(0)
    for (const name of ['Pay now', 'Hold', 'Release hold']) expect(button(name)).toBeDisabled()
    expect(pane()).toHaveTextContent('(no row selected)')
    session.stop()
  })
})

// ---------------------------------------------------------------- handoff 94

const CLOSED_READ_EVENTS = ['invoice_transaction_event', 'settlement_resolution_event']

/** The closed-obligation read: both event names, nothing else names it. */
function isClosedRead(call: Call): boolean {
  return call.method === 'GET' && call.path === '/history/events' && call.query.getAll('event').join() === CLOSED_READ_EVENTS.join()
}
const closedReads = (server: MockServer) => server.calls.filter(isClosedRead)

/** An invoice as `invoice_transaction_event` carries it: no snapshot-only field. */
function invoice(seq: number, tick: number, id: string, creditor: string, debtor: string, extra: Payload = {}): HistoryRecord {
  return rec(seq, tick, 'invoice_transaction_event', {
    product_id: 'p_scheme',
    invoice_id: id,
    invoice_category: 'fee',
    fee_id: 'fee_scheme',
    settlement_demand_id: null,
    accrual_date: '2030-03-05',
    invoice_issue_date: '2030-03-05',
    payment_due_date: '2030-03-09',
    creditor_agent_id: creditor,
    debtor_agent_id: debtor,
    amount: money('10.00'),
    status: 'invoiced',
    payable: true,
    ...extra,
  })
}

function resolution(seq: number, tick: number, id: string, finalStatus: string, extra: Payload = {}): HistoryRecord {
  return rec(seq, tick, 'settlement_resolution_event', { invoice_id: id, mode: 'autopay', final_status: finalStatus, ...extra })
}

/**
 * Retained history of the invented world. It holds: an invoice paid by a
 * later resolution; a non-payable invoice; a paid resolution whose invoice
 * event is not retained; a paid resolution for an invoice that is still in
 * `obligations[]`; an invoice issued twice and resolved twice; closed rows
 * that tell the party rules apart; an invoice that is neither open nor
 * closed; and the invoice event of an obligation that is still open.
 */
function history(): HistoryRecord[] {
  return [
    // `on_hold` here is hostile data: a closed row is never held.
    invoice(1, 2, 'inv_c_paid', 'v_issuer', 'v_scheme', {
      fee_id: 'fee_card',
      invoice_issue_date: '2030-03-02',
      payment_due_date: '2030-03-04',
      amount: money('5.00'),
      on_hold: true,
    }),
    resolution(2, 2, 'inv_c_paid', 'failed'),
    resolution(3, 3, 'inv_c_paid', 'paid', { mode: 'manual', settled_amount: money('5.00') }),
    invoice(4, 3, 'inv_c_np', 'v_issuer', 'v_scheme', {
      invoice_category: 'settlement_demand',
      fee_id: null,
      settlement_demand_id: 'sd_np',
      invoice_issue_date: '2030-03-03',
      payment_due_date: null,
      payable: false,
    }),
    resolution(5, 3, 'inv_ghost', 'paid'),
    invoice(6, 4, 'inv_self', 'v_issuer', 'v_issuer', { invoice_issue_date: '2030-03-04' }),
    resolution(7, 4, 'inv_self', 'paid'),
    invoice(8, 4, 'inv_c_twice', 'v_issuer', 'v_scheme', { invoice_issue_date: '2030-03-04', payment_due_date: '2030-03-08', amount: money('5.00') }),
    resolution(9, 4, 'inv_c_twice', 'failed'),
    invoice(10, 5, 'inv_c_twice', 'v_issuer', 'v_scheme', { invoice_issue_date: '2030-03-04', payment_due_date: '2030-03-08', amount: money('7.00') }),
    resolution(11, 5, 'inv_c_twice', 'paid', { mode: 'manual' }),
    invoice(12, 5, 'inv_c_other', 'v_scheme', 'v_issuer', {
      invoice_category: 'settlement_demand',
      fee_id: null,
      settlement_demand_id: 'sd_clearing',
    }),
    resolution(13, 5, 'inv_c_other', 'paid'),
    invoice(14, 5, 'inv_c_self', 'v_issuer', 'v_issuer'),
    resolution(15, 5, 'inv_c_self', 'paid'),
    invoice(16, 5, 'inv_unpaid', 'v_issuer', 'v_scheme'),
    resolution(17, 5, 'inv_unpaid', 'failed'),
    invoice(18, 5, 'inv_fee_1', 'v_scheme', 'v_issuer', { invoice_issue_date: '2030-03-06', amount: money('42.10') }),
  ]
}
const HISTORY_LAST_SEQ = 18

/** The open rows of this block: `inv_self` is held, overdue and of tick 4. */
function openRows(): Obligation[] {
  return obligations().map((o) =>
    o.invoice_id === 'inv_self' ? { ...o, tick_id: 4, on_hold: true, payment_due_date: '2030-03-05', fee_id: 'fee_self' } : o,
  )
}

function fixture94(overrides: Partial<Snapshot> = {}): Snapshot {
  return fixture({ last_event_seq: HISTORY_LAST_SEQ, obligations: openRows(), ...overrides })
}

async function mount94(init: { snapshot?: Snapshot; records?: HistoryRecord[]; before?: (server: MockServer) => void } = {}) {
  const server = createServer({ snapshot: init.snapshot ?? fixture94(), records: init.records ?? history() })
  init.before?.(server)
  const { session, es } = await connect(server)
  const view = show(session)
  await flush()
  return { server, session, es, view }
}

/** Every closed-obligation read fails; any other history query finds nothing. */
function failClosedReads(server: MockServer): void {
  server.handlers['GET /history/events'] = (call) =>
    isClosedRead(call)
      ? { status: 503, body: { detail: { rejection_reason: 'history_unavailable' } } }
      : { body: { world_generation: 0, retained_from_tick: null, retained_to_tick: null, events: [], next_after_seq: null } }
}

const filterGroup = () => screen.getByRole('group', { name: 'Obligations filters' })
const tickBox = (name: string) => screen.getByRole<HTMLInputElement>('spinbutton', { name })
const textBox = () => screen.getByRole<HTMLInputElement>('searchbox', { name: 'Text' })
const closedNote = () => screen.getByTestId('obligations-closed-note')
const closedError = () => screen.getByTestId('obligations-closed-error')

async function type(el: HTMLElement, value: string): Promise<void> {
  fireEvent.change(el, { target: { value } })
  await flush()
}

async function clearFilters(): Promise<void> {
  fireEvent.click(button('Clear filters'))
  await flush()
}

const OPEN_IDS = ['inv_self', 'inv_adv']
const CLOSED_IDS = ['inv_c_paid', 'inv_c_np', 'inv_c_twice', 'inv_c_self']
const ALL_IDS = ['inv_c_paid', 'inv_c_np', 'inv_c_twice', 'inv_self', 'inv_c_self', 'inv_adv']

describe('Obligations section: status switch, filters and links (handoff 94)', () => {
  beforeEach(() => MockEventSource.reset())

  it('opens on Open and lists obligations[] only, whatever history holds', async () => {
    const { server, session } = await mount94()
    expect(selector('Status').value).toBe('open')
    expect(Array.from(selector('Status').options).map((o) => [o.value, o.textContent])).toEqual([
      ['open', 'Open'],
      ['closed', 'Closed'],
      ['all', 'All'],
    ])
    expect(session.getState().ui.scope.obligationsStatus).toBeUndefined()
    // The connect read found the closed obligations; Open does not list them.
    expect(closedReads(server)).toHaveLength(1)
    expect(session.getState().closed.status).toBe('ok')
    expect(rowIds()).toEqual(OPEN_IDS)
    for (const el of rows()) expect((el.textContent ?? '').split(' · ')[1]).toBe('open')
    expect(screen.getByTestId('obligations-note')).toHaveTextContent(
      'Open obligations from the snapshot: 2 of 6 shown. Closed obligations are not listed.',
    )
    expect(screen.queryByTestId('obligations-closed-note')).toBeNull()
    expect(screen.queryByTestId('obligations-closed-error')).toBeNull()
    session.stop()
  })

  it('lists under Closed the rows reconstructed from retained history', async () => {
    const { session } = await mount94()
    await choose('Status', 'closed')
    await waitFor(() => expect(rowIds()).toEqual(CLOSED_IDS))
    expect(session.getState().ui.scope.obligationsStatus).toBe('closed')
    for (const el of rows()) expect((el.textContent ?? '').split(' · ')[1]).toBe('closed')

    // An invoice paid by a later resolution. Its status is that resolution's.
    expect(row('inv_c_paid').textContent).toBe(
      'inv_c_paid · closed · fee · 5.00 USD · accrual=2030-03-05 issue=2030-03-02 due=2030-03-04 · paid',
    )
    expect(row('inv_c_paid')).toHaveClass('tone-ok')
    // A non-payable invoice is closed from its issue; it states no settlement.
    expect(row('inv_c_np').textContent).toBe(
      'inv_c_np · closed · settlement_demand · 10.00 USD · accrual=2030-03-05 issue=2030-03-03 (non-payable)',
    )
    // The latest invoice payload wins.
    expect(row('inv_c_twice').textContent).toContain(' · 7.00 USD · ')
    expect(row('inv_c_twice').textContent).not.toContain('5.00 USD')

    // Not a row: a paid resolution with no retained invoice event, an invoice
    // that is still in obligations[], and one that is neither paid nor open.
    for (const scope of [
      ['v_issuer', 'creditor'],
      ['v_issuer', 'debtor'],
      ['v_scheme', 'creditor'],
      ['v_scheme', 'debtor'],
    ]) {
      await choose('Agent', scope[0])
      await choose('Role', scope[1])
      for (const id of ['inv_ghost', 'inv_self', 'inv_unpaid', 'inv_fee_1']) expect(rowIds()).not.toContain(id)
    }
    expect(screen.getByTestId('obligations-note')).toHaveTextContent('Open obligations are not listed.')
    session.stop()
  })

  it('lists both under All, with a status column that tells them apart', async () => {
    const { session } = await mount94()
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(ALL_IDS))
    const column = Object.fromEntries(rows().map((el) => (el.textContent ?? '').split(' · ').slice(0, 2)))
    expect(column).toEqual({
      inv_c_paid: 'closed',
      inv_c_np: 'closed',
      inv_c_twice: 'closed',
      inv_self: 'open',
      inv_c_self: 'closed',
      inv_adv: 'open',
    })
    // An invoice that is still in obligations[] stays open, though history
    // holds a paid resolution for it.
    expect(row('inv_self').textContent).toContain(' · pending (held)')
    expect(screen.getByTestId('obligations-note')).toHaveTextContent(
      'Open obligations from the snapshot: 2 of 6 shown. Closed obligations from retained history: 4 of 5 shown.',
    )
    session.stop()
  })

  it('applies the four party rules to closed rows as to open ones', async () => {
    const { session } = await mount94()
    await choose('Status', 'closed')
    // creditor + issued: the self-owed row included.
    await waitFor(() => expect(rowIds()).toEqual(['inv_c_paid', 'inv_c_np', 'inv_c_twice', 'inv_c_self']))
    await choose('Queue', 'received')
    expect(rowIds()).toEqual(['inv_c_paid', 'inv_c_np', 'inv_c_twice'])
    await choose('Role', 'debtor')
    expect(rowIds()).toEqual(['inv_c_other', 'inv_c_self'])
    await choose('Queue', 'issued')
    expect(rowIds()).toEqual(['inv_c_other'])
    await choose('Agent', 'v_scheme')
    expect(rowIds()).toEqual(['inv_c_paid', 'inv_c_np', 'inv_c_twice'])
    await choose('Role', 'creditor')
    expect(rowIds()).toEqual(['inv_c_other'])
    // Under All the same rule scopes both kinds.
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(['inv_c_other', 'inv_sd_1', 'inv_fee_1', 'inv_load']))
    session.stop()
  })

  it('filters by category', async () => {
    const { session } = await mount94()
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(ALL_IDS))
    expect(Array.from(selector('Category').options).map((o) => o.textContent)).toEqual(['All', 'fee', 'settlement_demand'])
    await choose('Category', 'fee')
    expect(rowIds()).toEqual(['inv_c_paid', 'inv_c_twice', 'inv_self', 'inv_c_self', 'inv_adv'])
    await choose('Category', 'settlement_demand')
    expect(rowIds()).toEqual(['inv_c_np'])
    expect(session.getState().ui.scope['f:obligations:category']).toBe('settlement_demand')
    session.stop()
  })

  it('filters by hold: a closed row is never held', async () => {
    const { session } = await mount94()
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(ALL_IDS))
    expect(Array.from(selector('Hold').options).map((o) => o.textContent)).toEqual(['All', 'held', 'not held'])
    await choose('Hold', 'held')
    expect(rowIds()).toEqual(['inv_self'])
    await choose('Hold', 'not_held')
    expect(rowIds()).toEqual(ALL_IDS.filter((id) => id !== 'inv_self'))
    // The retained invoice payload said `on_hold: true`; the closed row does not.
    expect(row('inv_c_paid').textContent).not.toContain('(held)')
    await clickRow('inv_c_paid')
    expect(pane()).toHaveTextContent('on_hold: false')
    await choose('Status', 'closed')
    await choose('Hold', 'held')
    await waitFor(() => expect(rows()).toHaveLength(0))
    expect(list()).toHaveTextContent('(no obligations matching current filters)')
    session.stop()
  })

  it('filters by due: overdue is a due date before the snapshot date, no due date is not overdue', async () => {
    const { session } = await mount94()
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(ALL_IDS))
    expect(session.getState().snapshot?.simulation_date).toBe('2030-03-06')
    expect(Array.from(selector('Due').options).map((o) => o.textContent)).toEqual(['All', 'overdue', 'not overdue'])
    await choose('Due', 'overdue')
    // Due 2030-03-04 (closed) and 2030-03-05 (open).
    expect(rowIds()).toEqual(['inv_c_paid', 'inv_self'])
    await choose('Due', 'not_overdue')
    // `inv_c_np` carries no due date.
    expect(rowIds()).toEqual(['inv_c_np', 'inv_c_twice', 'inv_c_self', 'inv_adv'])
    session.stop()
  })

  it('treats a due date equal to the snapshot date as not overdue', async () => {
    const { session } = await mount94({
      snapshot: fixture94({
        obligations: [
          ob('inv_today', 'v_issuer', 'v_scheme', { payment_due_date: '2030-03-06' }),
          ob('inv_yesterday', 'v_issuer', 'v_scheme', { payment_due_date: '2030-03-05' }),
        ],
      }),
    })
    await choose('Due', 'overdue')
    expect(rowIds()).toEqual(['inv_yesterday'])
    await choose('Due', 'not_overdue')
    expect(rowIds()).toEqual(['inv_today'])
    session.stop()
  })

  it('filters by an inclusive tick range on the invoice tick_id', async () => {
    const { session } = await mount94()
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(ALL_IDS))
    await type(tickBox('Tick from'), '3')
    await type(tickBox('Tick to'), '4')
    expect(rowIds()).toEqual(['inv_c_np', 'inv_self'])
    await type(tickBox('Tick to'), '')
    await type(tickBox('Tick from'), '5')
    // `inv_c_twice` is filed under the tick of its latest invoice event.
    expect(rowIds()).toEqual(['inv_c_twice', 'inv_c_self', 'inv_adv'])
    await type(tickBox('Tick from'), '')
    await type(tickBox('Tick to'), '2')
    expect(rowIds()).toEqual(['inv_c_paid'])
    expect(session.getState().ui.scope['f:obligations:tickTo']).toBe('2')
    session.stop()
  })

  it('hides a row with no tick_id while a tick bound is set', async () => {
    const bare: Obligation = { invoice_id: 'inv_bare', creditor_agent_id: 'v_issuer', debtor_agent_id: 'v_scheme' }
    const { session } = await mount94({ snapshot: fixture94({ obligations: [bare, ob('inv_t5', 'v_issuer', 'v_scheme')] }) })
    expect(rowIds()).toEqual(['inv_bare', 'inv_t5'])
    await type(tickBox('Tick from'), '0')
    expect(rowIds()).toEqual(['inv_t5'])
    await type(tickBox('Tick from'), '')
    expect(rowIds()).toEqual(['inv_bare', 'inv_t5'])
    session.stop()
  })

  it('filters by text on the visible line and on invoice, fee and settlement demand ids', async () => {
    const { session } = await mount94()
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(ALL_IDS))
    // Fee id: not on the line. The match ignores case.
    await type(textBox(), 'FEE_CARD')
    expect(rowIds()).toEqual(['inv_c_paid'])
    await type(textBox(), 'fee_self')
    expect(rowIds()).toEqual(['inv_self'])
    // Settlement demand id.
    await type(textBox(), 'sd_np')
    expect(rowIds()).toEqual(['inv_c_np'])
    // Invoice id.
    await type(textBox(), 'c_twi')
    expect(rowIds()).toEqual(['inv_c_twice'])
    // The visible line.
    await type(textBox(), '7.00 usd')
    expect(rowIds()).toEqual(['inv_c_twice'])
    await type(textBox(), 'no such text')
    expect(rows()).toHaveLength(0)
    await type(textBox(), '')
    expect(rowIds()).toEqual(ALL_IDS)
    session.stop()
  })

  it('Clear filters resets the further filters and leaves Status, Agent, Role and Queue', async () => {
    const { session } = await mount94()
    expect(button('Clear filters')).toBeDisabled()
    await choose('Agent', 'v_scheme')
    await choose('Role', 'debtor')
    await choose('Queue', 'received')
    await choose('Status', 'all')
    // The four switches are not filters of the bar: nothing to clear yet.
    expect(button('Clear filters')).toBeDisabled()
    await waitFor(() => expect(rowIds()).toEqual(['inv_c_paid', 'inv_c_np', 'inv_c_twice', 'inv_adv']))

    await choose('Category', 'fee')
    await choose('Hold', 'not_held')
    await choose('Due', 'not_overdue')
    await type(tickBox('Tick from'), '5')
    await type(tickBox('Tick to'), '5')
    await type(textBox(), 'inv_c')
    expect(rowIds()).toEqual(['inv_c_twice'])
    expect(screen.getByTestId('obligations-note')).toHaveTextContent('Filters hide rows; no total is affected.')
    expect(button('Clear filters')).toBeEnabled()

    await clearFilters()
    expect(rowIds()).toEqual(['inv_c_paid', 'inv_c_np', 'inv_c_twice', 'inv_adv'])
    for (const name of ['Category', 'Hold', 'Due']) expect(selector(name).selectedOptions[0].textContent).toBe('All')
    expect(tickBox('Tick from').value).toBe('')
    expect(tickBox('Tick to').value).toBe('')
    expect(textBox().value).toBe('')
    expect(selector('Status').value).toBe('all')
    expect(selector('Agent').value).toBe('v_scheme')
    expect(selector('Role').value).toBe('debtor')
    expect(selector('Queue').value).toBe('received')
    expect(session.getState().ui.scope).toEqual({
      obligationsAgent: 'v_scheme',
      obligationsRole: 'debtor',
      obligationsQueue: 'received',
      obligationsStatus: 'all',
    })
    expect(button('Clear filters')).toBeDisabled()
    session.stop()
  })

  it('makes no request and changes no snapshot total when a filter changes', async () => {
    // Criterion 7.
    const { server, session } = await mount94()
    const calls = server.calls.length
    const before = session.getState()
    await choose('Category', 'fee')
    await choose('Hold', 'held')
    await choose('Due', 'overdue')
    await type(tickBox('Tick from'), '1')
    await type(tickBox('Tick to'), '9')
    await type(textBox(), 'inv')
    expect(rowIds()).toEqual(['inv_self'])
    // The total of the note is the snapshot's, not the filtered count.
    expect(screen.getByTestId('obligations-note')).toHaveTextContent('Open obligations from the snapshot: 1 of 6 shown.')
    await clearFilters()
    expect(rowIds()).toEqual(OPEN_IDS)
    expect(server.calls).toHaveLength(calls)
    const after = session.getState()
    expect(after.snapshot).toBe(before.snapshot)
    expect(after.closed).toBe(before.closed)
    expect(after.snapshot?.obligations).toHaveLength(6)
    expect(after.snapshot?.ledgers).toEqual(makeSnapshot().ledgers)
    expect(after.snapshot?.containers).toEqual(makeSnapshot().containers)
    session.stop()
  })

  it('shows a selection the filters hide as no selection, and returns it when they are cleared', async () => {
    const { server, session } = await mount94()
    await clickRow('inv_self')
    expect(button('Release hold')).toBeEnabled()
    await choose('Category', 'settlement_demand')
    expect(rows()).toHaveLength(0)
    expect(pane()).toHaveTextContent('(no row selected)')
    for (const name of ACTION_BUTTONS) {
      expect(button(name)).toBeDisabled()
      fireEvent.click(button(name))
    }
    await flush()
    expect(actionCalls(server)).toHaveLength(0)
    expect(hint()).toHaveTextContent('Select an obligation to enable the actions.')
    // The stored selection is untouched.
    expect(session.getState().ui.selected.obligation).toBe('inv_self')
    await clearFilters()
    expect(row('inv_self')).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('invoice_id: inv_self')
    expect(button('Release hold')).toBeEnabled()
    // The status switch hides it the same way.
    await choose('Status', 'closed')
    await waitFor(() => expect(rowIds()).toEqual(CLOSED_IDS))
    expect(pane()).toHaveTextContent('(no row selected)')
    expect(session.getState().ui.selected.obligation).toBe('inv_self')
    await choose('Status', 'all')
    await waitFor(() => expect(row('inv_self')).toHaveAttribute('aria-selected', 'true'))
    session.stop()
  })

  it('keeps the three actions disabled on a closed row, says why, and sends nothing', async () => {
    const { server, session } = await mount94()
    await choose('Status', 'closed')
    await waitFor(() => expect(rowIds()).toEqual(CLOSED_IDS))
    const user = userEvent.setup()
    // A paid one, and a non-payable one: closed rows keep the buttons, disabled.
    for (const id of ['inv_c_paid', 'inv_c_np']) {
      await clickRow(id)
      expect(row(id)).toHaveAttribute('aria-selected', 'true')
      expect(session.getState().conn).toBe('live')
      for (const name of ACTION_BUTTONS) {
        expect(button(name)).toBeDisabled()
        fireEvent.click(button(name))
        await user.click(button(name))
      }
      expect(hint()).toHaveTextContent(`${id} is closed: a closed obligation has no payment action.`)
      expect(screen.queryByTestId('obligation-no-action')).toBeNull()
    }
    await flush()
    expect(actionCalls(server)).toHaveLength(0)
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    // The reason stays the row's own when the stream goes as well.
    act(() => session.exit())
    await flush()
    expect(hint()).toHaveTextContent('inv_c_np is closed')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeDisabled()
    session.stop()
  })

  it('enables the actions again on an open row under All', async () => {
    const { server, session } = await mount94()
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(ALL_IDS))
    await clickRow('inv_c_self')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeDisabled()
    await clickRow('inv_self')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeEnabled()
    expect(hint()).toHaveTextContent('Actions apply to inv_self.')
    fireEvent.click(button('Release hold'))
    await flush()
    expect(server.callsTo('POST', '/actions/release_hold').map((c) => c.body)).toEqual([
      { entity_type: 'invoice', entity_id: 'inv_self' },
    ])
    session.stop()
  })

  it('shows the invoice fields and the latest resolution of a closed row in the detail pane', async () => {
    const { session } = await mount94()
    await choose('Status', 'closed')
    await waitFor(() => expect(rowIds()).toEqual(CLOSED_IDS))
    await clickRow('inv_c_twice')
    const text = pane().textContent ?? ''
    expect(text.startsWith('inv_c_twice')).toBe(true)
    expect(text).toContain('closed obligation, as retained history holds it')
    const [fields, settlement] = text.split('last_resolution')
    for (const line of [
      'invoice_id: inv_c_twice',
      'invoice_category: fee',
      'fee_id: fee_scheme',
      'creditor_agent_id: v_issuer',
      'debtor_agent_id: v_scheme',
      // The latest invoice payload.
      'amount: {"amount": "7.00", "currency": "USD"}',
      'payment_due_date: 2030-03-08',
      'tick_id: 5',
      'payable: true',
      'on_hold: false',
    ]) {
      expect(fields).toContain(line)
    }
    expect(fields).not.toContain('"5.00"')
    // The latest resolution, not the failed attempt before it.
    expect(settlement).toContain('final_status: paid')
    expect(settlement).toContain('mode: manual')
    expect(settlement).not.toContain('mode: autopay')
    expect(settlement).not.toContain('failed')

    // History has no resolution for the non-payable invoice.
    await clickRow('inv_c_np')
    const [npFields, none] = (pane().textContent ?? '').split('last_resolution')
    expect(npFields).toContain('payable: false')
    expect(npFields).toContain('settlement_demand_id: sd_np')
    expect(none.trim()).toBe('(none)')

    // An open row says nothing about history.
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(ALL_IDS))
    await clickRow('inv_self')
    expect(pane()).not.toHaveTextContent('closed obligation')
    session.stop()
  })

  it('states the retained-from tick under Closed and under All', async () => {
    const { server, session } = await mount94()
    await choose('Status', 'closed')
    await waitFor(() => expect(rowIds()).toEqual(CLOSED_IDS))
    expect(closedNote()).toHaveTextContent(
      'Closed obligations are read from retained history, which starts at tick 2. ' +
        'A closed obligation is shown while its invoice event is retained; ' +
        'one invoiced before that tick is not shown, even if it closed later.',
    )
    // The server has pruned: the next read says so.
    server.retainedFrom = 4
    await choose('Status', 'all')
    await waitFor(() => expect(closedNote()).toHaveTextContent('which starts at tick 4.'))
    expect(closedNote()).not.toHaveTextContent('Reading closed obligations')
    await choose('Status', 'open')
    expect(screen.queryByTestId('obligations-closed-note')).toBeNull()
    session.stop()
  })

  it('states the invoice-event rule: an obligation invoiced before retention and closed after it has no row', async () => {
    // OBL-2. Retention starts at tick 4. `inv_early` was invoiced before that
    // (its invoice event is gone) and paid at tick 5, inside retention: the
    // rule is the invoice event, not the tick of the close.
    const { server, session } = await mount94({
      snapshot: fixture94({ last_event_seq: 3, obligations: [ob('inv_open', 'v_issuer', 'v_scheme')] }),
      records: [
        invoice(1, 4, 'inv_kept', 'v_issuer', 'v_scheme', { invoice_issue_date: '2030-03-04' }),
        resolution(2, 5, 'inv_kept', 'paid'),
        resolution(3, 5, 'inv_early', 'paid'),
      ],
      before: (s) => {
        s.retainedFrom = 4
      },
    })
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(['inv_kept', 'inv_open']))
    // The paid resolution was served at tick 5, after the retained-from tick;
    // it makes no row under any party scope.
    expect(server.records.filter((r) => r.data.invoice_id === 'inv_early').map((r) => [r.event, r.tick_id])).toEqual([
      ['settlement_resolution_event', 5],
    ])
    expect(session.getState().closed.status).toBe('ok')
    expect(session.getState().closed.retainedFromTick).toBe(4)
    for (const [agent, role] of [
      ['v_issuer', 'creditor'],
      ['v_issuer', 'debtor'],
      ['v_scheme', 'creditor'],
      ['v_scheme', 'debtor'],
    ]) {
      await choose('Agent', agent)
      await choose('Role', role)
      expect(rowIds()).not.toContain('inv_early')
    }
    expect(list()).not.toHaveTextContent('inv_early')
    // The note names the tick and the rule that was applied.
    const note = closedNote().textContent ?? ''
    expect(note).toContain('which starts at tick 4.')
    expect(note).toContain('A closed obligation is shown while its invoice event is retained')
    expect(note).toContain('one invoiced before that tick is not shown, even if it closed later.')
    // The retired sentence named the tick of the close, which is not the rule.
    expect(note).not.toContain('closed before that')
    session.stop()
  })

  it('gives the list and the detail pane grid tracks with real minimums, so neither runs under the other', async () => {
    // LAY-1. jsdom has no layout: this pins the classes. The track minimums
    // are those of the list (`min-h-32` = 8rem) and the pane (`min-h-24` =
    // 6rem); the same grid as LogSection and Messages.
    const { session } = await mount94()
    const grid = list().parentElement as HTMLElement
    expect(Array.from(grid.children)).toEqual([list(), pane()])
    expect(grid).toHaveClass('grid', 'grid-rows-[minmax(8rem,3fr)_minmax(6rem,2fr)]')
    expect(grid.className).not.toContain('minmax(0,')
    expect(list()).toHaveClass('min-h-32', 'overflow-auto')
    expect(pane()).toHaveClass('min-h-24', 'overflow-auto')
    session.stop()
  })

  it('says so when retained history holds nothing', async () => {
    const { session } = await mount94({ records: [], snapshot: fixture94({ last_event_seq: 0 }) })
    await choose('Status', 'closed')
    await waitFor(() => expect(closedNote()).toHaveTextContent('which holds no event yet.'))
    expect(rows()).toHaveLength(0)
    expect(screen.getByTestId('obligations-note')).toHaveTextContent('Closed obligations from retained history: 0 of 0 shown.')
    session.stop()
  })

  it('reads the closed obligations when Closed or All is selected, and not for Open', async () => {
    const { server, session } = await mount94()
    expect(closedReads(server)).toHaveLength(1)
    const others = () => server.calls.length - closedReads(server).length
    const base = others()

    await choose('Status', 'closed')
    await waitFor(() => expect(session.getState().closed.status).toBe('ok'))
    expect(closedReads(server)).toHaveLength(2)
    const read = closedReads(server)[1]
    // Both event names, no product filter, no client-window tick limit.
    expect(read.query.getAll('event')).toEqual(CLOSED_READ_EVENTS)
    expect(read.query.has('product_id')).toBe(false)
    expect(read.query.get('from_tick')).toBe('0')
    expect(read.query.has('to_tick')).toBe(false)
    expect(read.query.has('after_seq')).toBe(false)

    await choose('Status', 'all')
    await waitFor(() => expect(closedReads(server)).toHaveLength(3))
    await flush()
    await choose('Status', 'open')
    await flush()
    expect(closedReads(server)).toHaveLength(3)
    // The switch causes that read and nothing else.
    expect(others()).toBe(base)
    session.stop()
  })

  it('follows next_after_seq until the read is complete', async () => {
    // 2000 records fill one page of the read: the closing ones are on the next.
    const filler = Array.from({ length: 2000 }, (_, i) => invoice(i + 1, 1, `inv_fill_${i + 1}`, 'v_issuer', 'v_scheme'))
    const { server, session } = await mount94({
      records: [...filler, invoice(2001, 4, 'inv_late', 'v_issuer', 'v_scheme'), resolution(2002, 4, 'inv_late', 'paid')],
      snapshot: fixture94({ last_event_seq: 2002 }),
    })
    const pages = closedReads(server)
    expect(pages).toHaveLength(2)
    expect(pages[0].query.has('after_seq')).toBe(false)
    expect(pages[1].query.get('after_seq')).toBe('2000')
    expect(pages[1].query.getAll('event')).toEqual(CLOSED_READ_EVENTS)
    expect(pages[1].query.get('from_tick')).toBe('0')

    await choose('Status', 'closed')
    await waitFor(() => expect(closedReads(server)).toHaveLength(4))
    // Only the invoice that was paid is closed; the unpaid ones make no row.
    await waitFor(() => expect(rowIds()).toEqual(['inv_late']))
    expect(closedNote()).toHaveTextContent('which starts at tick 1.')
    expect(screen.getByTestId('obligations-note')).toHaveTextContent('Closed obligations from retained history: 1 of 1 shown.')
    session.stop()
  })

  it('leaves the open rows visible and says so when the closed read fails', async () => {
    const { session } = await mount94({ before: failClosedReads })
    // The read of the connect failed. Open rows come from the snapshot all the same.
    expect(session.getState().closed.status).toBe('failed')
    expect(rowIds()).toEqual(OPEN_IDS)
    expect(closedError()).toHaveTextContent(
      'Closed obligations could not be read: GET /history/events returned HTTP 503 (history_unavailable). ' +
        'Open obligations still come from the snapshot.',
    )
    // The failure is logged.
    expect(session.getState().logs.logs.some((e) => e.text.includes('closed obligations could not be read'))).toBe(true)

    await choose('Status', 'all')
    await flush()
    expect(rowIds()).toEqual(OPEN_IDS)
    expect(closedError()).toHaveTextContent('Closed obligations could not be read')
    await clickRow('inv_self')
    expect(button('Release hold')).toBeEnabled()

    await choose('Status', 'closed')
    await flush()
    expect(rows()).toHaveLength(0)
    expect(closedError()).toHaveTextContent('Closed obligations could not be read')
    session.stop()
  })

  it('keeps the closed rows as last read when a later read fails, and recovers on the next one', async () => {
    const { server, session } = await mount94()
    expect(screen.queryByTestId('obligations-closed-error')).toBeNull()
    failClosedReads(server)
    await choose('Status', 'all')
    await waitFor(() => expect(session.getState().closed.status).toBe('failed'))
    await flush()
    expect(rowIds()).toEqual(ALL_IDS)
    expect(closedError()).toHaveTextContent('Open obligations still come from the snapshot; closed rows are as last read.')
    expect(closedNote()).toHaveTextContent('which starts at tick 2.')

    delete server.handlers['GET /history/events']
    await choose('Status', 'closed')
    await waitFor(() => expect(session.getState().closed.status).toBe('ok'))
    await flush()
    expect(screen.queryByTestId('obligations-closed-error')).toBeNull()
    expect(rowIds()).toEqual(CLOSED_IDS)
    session.stop()
  })

  it('says that the closed obligations are being read while the read is in flight', async () => {
    const { server, session } = await mount94()
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const records = history()
    server.handlers['GET /history/events'] = async () => {
      await gate
      return { body: { world_generation: 0, retained_from_tick: 2, retained_to_tick: 5, events: records, next_after_seq: null } }
    }
    await choose('Status', 'closed')
    expect(session.getState().closed.status).toBe('loading')
    expect(closedNote()).toHaveTextContent('Reading closed obligations from retained history…')
    // What the connect read is shown meanwhile.
    expect(rowIds()).toEqual(CLOSED_IDS)
    await act(async () => {
      release()
      await settle()
    })
    await waitFor(() => expect(session.getState().closed.status).toBe('ok'))
    await flush()
    expect(closedNote()).not.toHaveTextContent('Reading closed obligations')
    session.stop()
  })

  it('shows an obligation paid while All is selected as closed after the next snapshot, not gone', async () => {
    const { server, session, es } = await mount94()
    await choose('Agent', 'v_scheme')
    await choose('Status', 'all')
    await waitFor(() => expect(rowIds()).toEqual(['inv_c_other', 'inv_sd_1', 'inv_fee_1', 'inv_load']))
    await clickRow('inv_fee_1')
    expect(row('inv_fee_1').textContent).toContain(' · open · ')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeEnabled()
    const reads = closedReads(server).length

    // Tick 6 pays it: the event, its record in history, then the snapshot.
    const paid = resolution(HISTORY_LAST_SEQ + 1, 6, 'inv_fee_1', 'paid', { mode: 'manual', settled_amount: money('42.10') })
    server.records.push(paid)
    es.emit({ event: paid.event, data: paid.data, seq: paid.seq })
    es.emit({
      event: 'state_snapshot',
      data: fixture94({
        tick_id: 6,
        last_event_seq: paid.seq,
        obligations: openRows().filter((o) => o.invoice_id !== 'inv_fee_1'),
      }),
      seq: paid.seq + 1,
    })
    await flush()
    await waitFor(() => expect(row('inv_fee_1').textContent).toContain(' · closed · '))
    expect(closedReads(server).length).toBe(reads + 1)
    expect(rowIds()).toEqual(['inv_c_other', 'inv_sd_1', 'inv_fee_1', 'inv_load'])
    expect(row('inv_fee_1').textContent).toContain(' · paid')
    // The same row is still the selected one; it no longer has an action.
    expect(session.getState().ui.selected.obligation).toBe('inv_fee_1')
    expect(row('inv_fee_1')).toHaveAttribute('aria-selected', 'true')
    for (const name of ACTION_BUTTONS) expect(button(name)).toBeDisabled()
    expect(hint()).toHaveTextContent('inv_fee_1 is closed')
    const [, settlement] = (pane().textContent ?? '').split('last_resolution')
    expect(settlement).toContain('final_status: paid')
    expect(settlement).toContain('mode: manual')
    session.stop()
  })

  it('sends no closed read without a stream, and says the rows are as last read', async () => {
    const { server, session } = await mount94()
    act(() => session.exit())
    await flush()
    const calls = server.calls.length
    await choose('Status', 'closed')
    await flush()
    expect(server.calls).toHaveLength(calls)
    expect(selector('Status').value).toBe('closed')
    // What the connect read found is listed.
    expect(rowIds()).toEqual(CLOSED_IDS)
    expect(closedNote()).toHaveTextContent(
      'No live stream: closed obligations are not read again until Reconnect. The closed rows are as last read.',
    )
    expect(closedNote()).toHaveTextContent('which starts at tick 2.')
    await choose('Status', 'all')
    await flush()
    expect(server.calls).toHaveLength(calls)
    expect(rowIds()).toEqual(ALL_IDS)

    // Reconnect reads them again.
    await reconnect(session)
    await waitFor(() => expect(closedNote()).not.toHaveTextContent('No live stream'))
    expect(closedReads(server).length).toBeGreaterThan(1)
    expect(rowIds()).toEqual(ALL_IDS)
    session.stop()
  })

  it('says that nothing was read when Closed is selected before any connect', async () => {
    const server = createServer({ snapshot: fixture94(), records: history() })
    const session = newSession(server)
    show(session)
    await choose('Status', 'closed')
    await flush()
    expect(server.calls).toHaveLength(0)
    expect(closedNote()).toHaveTextContent('No live stream: closed obligations have not been read. Reconnect to read them.')
    expect(rows()).toHaveLength(0)
    session.stop()
  })

  it('returns the status switch and the filters to their defaults on a world reset', async () => {
    const { session, es } = await mount94()
    await choose('Status', 'all')
    await choose('Category', 'fee')
    await type(textBox(), 'inv_c')
    await waitFor(() => expect(rowIds()).toEqual(['inv_c_paid', 'inv_c_twice', 'inv_c_self']))
    es.emit({
      event: 'world_restarted',
      data: { world_generation: 1, tick_id: 0, snapshot: fixture94({ world_generation: 1, tick_id: 0, last_event_seq: 0 }) },
      seq: 1,
    })
    await flush()
    expect(session.getState().ui.scope).toEqual({})
    expect(selector('Status').value).toBe('open')
    expect(selector('Category').selectedOptions[0].textContent).toBe('All')
    expect(textBox().value).toBe('')
    expect(rowIds()).toEqual(OPEN_IDS)
    // The closed rows of the old world went with it.
    expect(session.getState().closed.records).toHaveLength(0)
    expect(screen.queryByTestId('obligations-closed-note')).toBeNull()
    session.stop()
  })

  it('keeps every filter control a real, labelled, keyboard-reachable control', async () => {
    const { session } = await mount94()
    for (const name of ['Agent', 'Role', 'Queue', 'Status', 'Category', 'Hold', 'Due']) {
      expect(selector(name).tagName).toBe('SELECT')
    }
    for (const name of ['Category', 'Hold', 'Due']) expect(filterGroup()).toContainElement(selector(name))
    expect(tickBox('Tick from').tagName).toBe('INPUT')
    expect(tickBox('Tick to').tagName).toBe('INPUT')
    expect(textBox().tagName).toBe('INPUT')
    expect(button('Clear filters').tagName).toBe('BUTTON')
    // By keyboard: the status switch and a filter.
    const user = userEvent.setup()
    selector('Status').focus()
    await user.selectOptions(selector('Status'), 'all')
    await waitFor(() => expect(rowIds()).toEqual(ALL_IDS))
    textBox().focus()
    await user.keyboard('sd_np')
    await waitFor(() => expect(rowIds()).toEqual(['inv_c_np']))
    await user.tab()
    expect(button('Clear filters')).toHaveFocus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(rowIds()).toEqual(ALL_IDS))
    session.stop()
  })

  it('makes party, product and invoice ids of the detail pane in-app links', async () => {
    // Criterion 10; spec 60 §In-app links, Detail panes.
    const snapshot = fixture94({
      obligations: openRows().map((o) => (o.invoice_id === 'inv_mal' ? { ...o, product_id: 'p_scheme' } : o)),
    })
    const { server, session } = await mount94({ snapshot })
    act(() => session.setSection('obligations'))
    await choose('Agent', 'MAL_X')
    await clickRow('inv_mal')
    const link = (name: string) => within(pane()).getByRole<HTMLButtonElement>('button', { name })
    // The text of the pane is the literal record, links or not.
    expect(pane()).toHaveTextContent('creditor_agent_id: MAL_X')
    expect(pane()).toHaveTextContent('debtor_agent_id: pop_a')
    expect(pane()).toHaveTextContent('product_id: p_scheme')
    expect(pane()).toHaveTextContent('invoice_id: inv_mal')
    // A field that names no party, product or invoice is plain text.
    expect(within(pane()).queryByRole('button', { name: 'sd_absorb' })).toBeNull()
    expect(
      within(pane())
        .getAllByRole('button')
        .filter((el) => !isFlowLink(el))
        .map((el) => el.textContent),
    ).toEqual(['MAL_X', 'pop_a', 'inv_mal', 'p_scheme'])
    // Handoff 103: each party id and the product id is followed by `Open in
    // Flows`. An invoice is no node of the diagram, so it has none.
    expect(
      within(pane())
        .getAllByRole('button')
        .filter(isFlowLink)
        .map((el) => [el.textContent, el.getAttribute('aria-label')]),
    ).toEqual([
      ['Open in Flows', 'Open in Flows: MAL_X'],
      ['Open in Flows', 'Open in Flows: pop_a'],
      ['Open in Flows', 'Open in Flows: p_scheme'],
    ])
    const calls = server.calls.length

    // Open in Flows opens Flows with that node as the focus (handoff 103
    // criterion 8), keeps the hop count and asks for a fit.
    for (const [id, focus] of [
      ['MAL_X', { kind: 'mal', id: 'MAL_X' }],
      ['pop_a', { kind: 'pop', id: 'pop_a' }],
      ['p_scheme', { kind: 'product', id: 'p_scheme' }],
    ] as const) {
      act(() => {
        session.setSection('obligations')
        session.setFlowView({ x: 0, y: 0, zoom: 1 })
      })
      fireEvent.click(link(`Open in Flows: ${id}`))
      await flush()
      const st = session.getState()
      expect(st.ui.section).toBe('flows')
      expect(st.flows.focus).toEqual(focus)
      expect(st.flows.hops).toBe(1)
      expect(st.flows.fitPending).toBe(true)
      expect(st.linkNotice).toBeNull()
      // The row is still the selected one.
      expect(st.ui.selected.obligation).toBe('inv_mal')
    }
    act(() => session.setSection('obligations'))

    // A Pop id opens World / Pops on that Pop.
    fireEvent.click(link('pop_a'))
    await flush()
    let ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('pops')
    expect(ui.scope.worldPop).toBe('pop_a')
    expect(session.consumeFocus('world-pops')).toBe(true)

    // The MAL id opens World / Agents on MAL.
    act(() => session.setSection('obligations'))
    fireEvent.click(link('MAL_X'))
    await flush()
    ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('agents')
    expect(ui.scope.worldAgent).toBe('MAL_X')
    expect(ui.scope.worldProduct).toBeUndefined()

    // A product id opens World / Agents on its vendor, with the product selected.
    act(() => session.setSection('obligations'))
    fireEvent.click(link('p_scheme'))
    await flush()
    ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('agents')
    expect(ui.scope.worldAgent).toBe('v_scheme')
    expect(ui.scope.worldProduct).toBe('p_scheme')
    expect(session.consumeFocus('world-agents')).toBe(true)

    // The invoice id is the Obligations drill-through, here onto its own row.
    act(() => session.setSection('messages'))
    fireEvent.click(link('inv_mal'))
    await flush()
    ui = session.getState().ui
    expect(ui.section).toBe('obligations')
    expect(ui.selected.obligation).toBe('inv_mal')
    expect(row('inv_mal')).toHaveAttribute('aria-selected', 'true')
    expect(list()).toHaveFocus()
    // Links navigate: nothing is sent.
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it('links a vendor party to World / Agents, by keyboard', async () => {
    const { session } = await mount94()
    act(() => session.setSection('obligations'))
    await clickRow('inv_adv')
    const debtor = within(pane()).getByRole('button', { name: 'v_scheme' })
    debtor.focus()
    expect(debtor).toHaveFocus()
    await userEvent.setup().keyboard('{Enter}')
    await flush()
    const ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('agents')
    expect(ui.scope.worldAgent).toBe('v_scheme')
    session.stop()
  })

  it('stays and says so when a detail-pane id is not in the snapshot', async () => {
    const snapshot = fixture94({
      obligations: [ob('inv_gone', 'v_issuer', 'v_left', { product_id: 'p_left' })],
    })
    const { session } = await mount94({ snapshot })
    act(() => session.setSection('obligations'))
    await clickRow('inv_gone')
    fireEvent.click(within(pane()).getByRole('button', { name: 'v_left' }))
    await flush()
    expect(session.getState().ui.section).toBe('obligations')
    expect(session.getState().linkNotice).toContain('v_left is not in the snapshot')
    fireEvent.click(within(pane()).getByRole('button', { name: 'p_left' }))
    await flush()
    expect(session.getState().ui.section).toBe('obligations')
    expect(session.getState().linkNotice).toContain('p_left is not in the snapshot')
    // The row and its pane are where the operator left them.
    expect(row('inv_gone')).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('debtor_agent_id: v_left')
    session.stop()
  })

  it('links the ids of the latest resolution of a closed row as well', async () => {
    const { session } = await mount94()
    act(() => session.setSection('obligations'))
    await choose('Status', 'closed')
    await waitFor(() => expect(rowIds()).toEqual(CLOSED_IDS))
    await clickRow('inv_c_paid')
    // The invoice id appears in the invoice and in its resolution.
    expect(within(pane()).getAllByRole('button', { name: 'inv_c_paid' })).toHaveLength(2)
    fireEvent.click(within(pane()).getByRole('button', { name: 'v_scheme' }))
    await flush()
    expect(session.getState().ui.section).toBe('world')
    expect(session.getState().ui.scope.worldAgent).toBe('v_scheme')
    // Coming back, the closed row is still selected under Closed.
    act(() => session.setSection('obligations'))
    await flush()
    expect(selector('Status').value).toBe('closed')
    expect(row('inv_c_paid')).toHaveAttribute('aria-selected', 'true')
    session.stop()
  })
})
