// Handoff 93 criterion 11 (with 14–18 where the Obligations section carries
// them). The ids below are fixture data of an invented world.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, settle } from '../test/harness'
import type { Obligation, Payload, Snapshot } from '../types'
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
      'inv_fee_1 · fee · 42.10 USD · accrual=2030-03-05 issue=2030-03-06 due=2030-03-09 · pending',
    )
    expect(row('inv_fee_1')).toHaveClass('tone-warning')
    // The status of a row with a resolution is that resolution's final status.
    expect(row('inv_sd_1').textContent).toBe(
      'inv_sd_1 · settlement_demand · 1,234.50 USD · accrual=2030-03-05 issue=2030-03-05 due=2030-03-05 · failed (held)',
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
    expect(rows()[0].textContent).toBe('inv_<b>[x]</b> · pending')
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
    act(() => {
      opened = session.drillToObligation(entry.id)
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
    expect(session.drillToObligation(entry.id)).toBe(true)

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
    expect(session.drillToObligation(entry.id)).toBe(true)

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

    // A drill-through that finds no open obligation asks for no focus either.
    es.emit(messageFor('inv_already_paid', 1))
    await settle()
    const [entry] = session.getState().messages
    let opened = true
    act(() => {
      opened = session.drillToObligation(entry.id)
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
    act(() => {
      session.drillToObligation(entry.id)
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
    expect(session.drillToObligation(entry.id)).toBe(true)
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
    // The disabled action buttons are skipped: the list is next.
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
