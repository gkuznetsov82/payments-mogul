// Handoff 93 criteria 8, 13 and 14 for the Pipeline and Logs sections
// (spec 60 View B, §Web client "Windowed event names", §Selected-row detail).
// Ids are fixture data of an invented world.

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it } from 'vitest'
import App from '../App'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, rec, settle } from '../test/harness'
import type { Envelope, HistoryRecord, Payload } from '../types'
import { Logs } from './Logs'
import { Pipeline } from './Pipeline'

function renderIn(session: Session, section: 'pipeline' | 'logs') {
  return render(
    <SessionContext.Provider value={session}>{section === 'pipeline' ? <Pipeline /> : <Logs />}</SessionContext.Provider>,
  )
}

const pipelineList = () => screen.getByRole('listbox', { name: 'Pipeline events' })
const logList = () => screen.getByRole('listbox', { name: 'Log lines' })
const texts = (list: HTMLElement) =>
  within(list)
    .queryAllByRole('option')
    .map((row) => (row.textContent ?? '').replace(/^\d\d:\d\d:\d\d /, ''))
const rowWith = (list: HTMLElement, fragment: string) => {
  const row = within(list)
    .queryAllByRole('option')
    .find((option) => (option.textContent ?? '').includes(fragment))
  if (!row) throw new Error(`no row contains "${fragment}"`)
  return row
}
const pane = () => screen.getByTestId('detail-pane')
const paneLines = () => (pane().textContent ?? '').split('\n')

const ORIGINAL_INTENT: Payload = {
  tick_id: 5,
  simulation_date: '2030-03-06',
  product_id: 'p_scheme',
  pipeline_profile_id: 'channel_profile',
  intent_id: 'Spend-Authorization',
  root_intent_id: 'root-5-pop_a-0007',
  intent_stage: 'original_incoming',
  message_kind: 'authorization',
  category: 'groceries',
  presence: 'in_person',
  geography: 'domestic',
  txn_count: 31,
  amount: { amount: '1234.50', currency: 'USD' },
}

const ROUTED_INTENT: Payload = {
  tick_id: 5,
  simulation_date: '2030-03-06',
  product_id: 'p_scheme',
  pipeline_profile_id: 'channel_profile',
  intent_id: 'to_issuer',
  root_intent_id: 'root-5-pop_a-0007',
  intent_stage: 'routed_outgoing',
  message_kind: 'authorization',
  category: 'groceries',
  presence: 'in_person',
  geography: 'domestic',
  mcc: '5411',
  threeds_rate: 0.25,
  destination_role: 'issuer_processor',
  destination_product_id: 'p_card',
  txn_count: 31,
  amount: { amount: '1234.50', currency: 'USD' },
  value_date_policy: 'same_day',
  resolved_value_date: '2030-03-06',
  status: 'executed',
  reason_code: 'OK',
}

const FEE: Payload = {
  tick_id: 5,
  product_id: 'p_scheme',
  pipeline_profile_id: 'channel_profile',
  fee_id: 'fee_scheme',
  trigger_id: 'Spend-Clearing',
  beneficiary_role: 'scheme',
  beneficiary_product_id: 'p_scheme',
  fixed_component: { amount: '0.31', currency: 'USD' },
  percent_component: { amount: '12.35', currency: 'USD' },
  fee_amount: { amount: '12.66', currency: 'USD' },
  settlement_due_date: '2030-03-09',
  status: 'accrued',
}

const INVOICE: Payload = {
  tick_id: 5,
  simulation_date: '2030-03-06',
  invoice_id: 'inv_fee_1',
  invoice_category: 'fee',
  amount: { amount: '42.10', currency: 'USD' },
  payable: true,
  status: 'invoiced',
}

const DEMAND: Payload = {
  tick_id: 5,
  settlement_demand_id: 'sd_clearing',
  creditor_agent_id: 'v_scheme',
  debtor_agent_id: 'v_issuer',
  amount: { amount: '1234.50', currency: 'USD' },
}

/** One live envelope of every Logs event name of spec 60 §Web client. */
const LOG_EVENTS: [string, Payload, string][] = [
  ['tick_intake_window_opened', { tick_id: 6, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 }, 'intake_opened T6'],
  ['tick_intake_window_closed', { tick_id: 6 }, 'intake_closed T6'],
  ['tick_user_inputs_processed', { tick_id: 6, command_count: 2 }, 'inputs_processed T6 commands=2'],
  [
    'tick_committed',
    { tick_id: 6, simulation_date: '2030-03-07', onboard_accepted: 4, transact_succeeded: 31, transact_amount: 1234.5 },
    'tick_committed T6 [2030-03-07]',
  ],
  ['pause_requested', { tick_id: 6 }, 'pause_requested T6'],
  ['pause_cancelled', { tick_id: 6 }, 'pause_cancelled T6'],
  [
    'command_ack',
    { command_id: 'c0ffee00-1111-2222-3333-444455556666', accepted: true, target_tick: 7, rejection_reason: null },
    'command_ack c0ffee00... accepted=true target_tick=7',
  ],
  [
    'action_outcome',
    {
      tick_id: 6,
      action_type: 'Transact',
      intent_kind: 'Spend',
      pop_id: 'pop_a',
      vendor_id: 'v_scheme',
      product_id: 'p_scheme',
      status: 'success',
      successful_txn_count: 31,
      successful_total_amount: { amount: '1234.50', currency: 'USD' },
      reason_code: 'OK',
    },
    'Spend T6 pop=pop_a at=v_scheme/p_scheme',
  ],
  [
    'operator_message_event',
    { tick_id: 6, message_id: 'msg-1', severity: 'warning', message_type: 'insufficient_funds', agent_id: 'v_issuer', invoice_id: 'inv_fee_1' },
    'msg/warning insufficient_funds agent=v_issuer entity=inv_fee_1',
  ],
  [
    'operator_action_ack_event',
    { tick_id: 6, action: 'hold', entity_type: 'invoice', entity_id: 'inv_fee_1', accepted: false, rejection_reason: 'not_payable' },
    'action_ack hold invoice=inv_fee_1 accepted=false reason=not_payable',
  ],
  [
    'speed_changed',
    { previous_multiplier: 1, speed_multiplier: 2, effective_intake_window_ms: 450, effective_tick_wall_clock_base_ms: 500 },
    'speed_changed 1× → 2×',
  ],
]

const OTHER_SECTION_EVENTS: [string, Payload][] = [
  ['posting_entry_event', { tick_id: 5, posting_id: 'post-1' }],
  ['settlement_resolution_event', { tick_id: 5, invoice_id: 'inv_fee_1', final_status: 'paid' }],
  ['value_transfer_event', { tick_id: 5, transfer_id: 'xfer-1', status: 'executed' }],
]

function emitAll(es: MockEventSource, events: [string, Payload][], firstSeq: number): number {
  let seq = firstSeq
  for (const [event, data] of events) es.emit({ event, data, seq: seq++ } satisfies Envelope)
  return seq
}

describe('Pipeline (criteria 8, 14)', () => {
  beforeEach(() => MockEventSource.reset())

  it('lists the four pipeline events, live and filled, and nothing else', async () => {
    // Every event name of the other sections is on the stream and in history.
    const filled: HistoryRecord[] = [
      rec(1, 4, 'transaction_intent_event', { ...ORIGINAL_INTENT, tick_id: 4, root_intent_id: 'root-4-filled' }),
      rec(2, 4, 'posting_entry_event', { posting_id: 'post-0' }),
      rec(3, 4, 'value_transfer_event', { transfer_id: 'xfer-0', status: 'executed' }),
      rec(4, 4, 'action_outcome', { action_type: 'Onboard', pop_id: 'pop_a', status: 'accepted' }),
      rec(5, 4, 'tick_committed', {}),
    ]
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 5 }), records: filled })
    const { session, es } = await connect(server)
    renderIn(session, 'pipeline')

    let seq = emitAll(
      es,
      [
        ['transaction_intent_event', ORIGINAL_INTENT],
        ['fee_accrual_event', FEE],
        ['invoice_transaction_event', INVOICE],
        ['settlement_demand_event', DEMAND],
      ],
      6,
    )
    seq = emitAll(es, OTHER_SECTION_EVENTS, seq)
    seq = emitAll(
      es,
      LOG_EVENTS.map(([event, data]) => [event, data]),
      seq,
    )
    emitAll(es, [['an_event_this_client_does_not_know', { tick_id: 6 }]], seq)

    await waitFor(() => expect(texts(pipelineList())).toHaveLength(5))
    const lines = texts(pipelineList())
    expect(lines[0]).toMatch(/^intent\[original\] T4 .*root=root-4-filled/)
    expect(lines[1]).toMatch(/^intent\[original\] T5 /)
    expect(lines[2]).toMatch(/^fee T5 .*id=fee_scheme trig=Spend-Clearing/)
    expect(lines[3]).toMatch(/^invoice T5 .*id=inv_fee_1 category=fee/)
    expect(lines[4]).toMatch(/^demand T5 sd_clearing v_scheme <- v_issuer/)
    // The store agrees: no other event name is held by this list.
    expect(new Set(session.getState().logs.pipeline.map((line) => line.event))).toEqual(
      new Set(['transaction_intent_event', 'fee_accrual_event', 'invoice_transaction_event', 'settlement_demand_event']),
    )
    session.stop()
  })

  it('shows the shared root_intent_id on the original intent and on its routed derivative', async () => {
    const server = createServer()
    const { session, es } = await connect(server)
    renderIn(session, 'pipeline')
    emitAll(
      es,
      [
        ['transaction_intent_event', ORIGINAL_INTENT],
        ['transaction_intent_event', ROUTED_INTENT],
        ['transaction_intent_event', { ...ORIGINAL_INTENT, root_intent_id: 'root-5-pop_a-0008' }],
      ],
      1,
    )
    await waitFor(() => expect(texts(pipelineList())).toHaveLength(3))
    const lines = texts(pipelineList())
    expect(lines[0]).toContain('intent[original]')
    expect(lines[0]).toContain('root=root-5-pop_a-0007')
    expect(lines[1]).toContain('intent[routed/executed]')
    expect(lines[1]).toContain('root=root-5-pop_a-0007')
    expect(lines[1]).toContain('-> issuer_processor (p_card)')
    // Another root is told apart by its own id.
    expect(lines[2]).toContain('root=root-5-pop_a-0008')
    expect(lines[2]).not.toContain('root-5-pop_a-0007')
    session.stop()
  })

  it('shows need, MCC and amount with currency on a spend line', async () => {
    const server = createServer()
    const { session, es } = await connect(server)
    renderIn(session, 'pipeline')
    emitAll(es, [['transaction_intent_event', ROUTED_INTENT]], 1)
    await waitFor(() => expect(texts(pipelineList())).toHaveLength(1))
    const line = texts(pipelineList())[0]
    // Spec 60 View A, Stage 5: category, presence, geography, and the MCC.
    expect(line).toContain('need=groceries/in_person/domestic')
    expect(line).toContain('mcc=5411')
    // Criterion 17: a count as an integer, an amount with scale and currency.
    expect(line).toContain('n=31 ')
    expect(line).toContain('amt=1,234.50 USD')
    session.stop()
  })

  it('shows the full payload of the selected line, by click and by ArrowDown', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    renderIn(session, 'pipeline')
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    emitAll(
      es,
      [
        ['fee_accrual_event', FEE],
        ['settlement_demand_event', DEMAND],
      ],
      1,
    )
    await waitFor(() => expect(texts(pipelineList())).toHaveLength(2))

    await user.click(rowWith(pipelineList(), 'id=fee_scheme'))
    expect(paneLines()).toEqual([
      'fee_accrual_event',
      '  beneficiary_product_id: p_scheme',
      '  beneficiary_role: scheme',
      '  fee_amount: {"amount": "12.66", "currency": "USD"}',
      '  fee_id: fee_scheme',
      '  fixed_component: {"amount": "0.31", "currency": "USD"}',
      '  percent_component: {"amount": "12.35", "currency": "USD"}',
      '  pipeline_profile_id: channel_profile',
      '  product_id: p_scheme',
      '  settlement_due_date: 2030-03-09',
      '  status: accrued',
      '  tick_id: 5',
      '  trigger_id: Spend-Clearing',
    ])

    // The click left focus on the list: ArrowDown moves to the next line.
    expect(pipelineList()).toHaveFocus()
    await user.keyboard('{ArrowDown}')
    expect(paneLines()).toEqual([
      'settlement_demand_event',
      '  amount: {"amount": "1234.50", "currency": "USD"}',
      '  creditor_agent_id: v_scheme',
      '  debtor_agent_id: v_issuer',
      '  settlement_demand_id: sd_clearing',
      '  tick_id: 5',
    ])
    session.stop()
  })

  it('renders markup-looking ids literally', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    const { container } = renderIn(session, 'pipeline')
    const hostile = '[A][<b>x</b>]<img src=x onerror=alert(1)>'
    emitAll(es, [['transaction_intent_event', { ...ORIGINAL_INTENT, root_intent_id: hostile }]], 1)
    await waitFor(() => expect(texts(pipelineList())).toHaveLength(1))

    expect(texts(pipelineList())[0]).toContain(`root=${hostile}`)
    await user.click(within(pipelineList()).getAllByRole('option')[0])
    expect(pane()).toHaveTextContent(`root_intent_id: ${hostile}`)
    expect(container.querySelector('b, img')).toBeNull()
    session.stop()
  })

  it('asks Older for the four pipeline event names only', async () => {
    const user = userEvent.setup()
    const records: HistoryRecord[] = []
    let seq = 1
    for (let tick = 1; tick <= 9; tick++) {
      records.push(rec(seq++, tick, 'fee_accrual_event', { fee_id: `fee_t${tick}` }))
      records.push(rec(seq++, tick, 'action_outcome', { action_type: 'Onboard', pop_id: 'pop_a', status: 'accepted' }))
      records.push(rec(seq++, tick, 'tick_committed', {}))
    }
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 9, last_event_seq: seq - 1 }), records })
    const { session } = await connect(server)
    renderIn(session, 'pipeline')
    const before = server.calls.length

    await user.click(screen.getByRole('button', { name: 'Older' }))
    await waitFor(() => expect(texts(pipelineList())).toHaveLength(6))
    const fetch = server.calls[before]
    expect(fetch.path).toBe('/history/events')
    expect(fetch.query.getAll('event')).toEqual([
      'transaction_intent_event',
      'fee_accrual_event',
      'invoice_transaction_event',
      'settlement_demand_event',
    ])
    expect(texts(pipelineList()).every((line) => line.startsWith('fee T'))).toBe(true)
    session.stop()
  })
})

describe('Logs (criteria 13, 14)', () => {
  beforeEach(() => MockEventSource.reset())

  it('lists the eleven event names of spec 60, each with its payload in the detail pane', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    renderIn(session, 'logs')
    emitAll(
      es,
      LOG_EVENTS.map(([event, data]) => [event, data]),
      1,
    )
    await settle()

    expect(LOG_EVENTS).toHaveLength(11)
    for (const [event, data, fragment] of LOG_EVENTS) {
      const row = await waitFor(() => rowWith(logList(), fragment))
      await user.click(row)
      expect(paneLines()[0]).toBe(event)
      for (const key of Object.keys(data)) {
        expect(paneLines().some((line) => line.startsWith(`  ${key}: `))).toBe(true)
      }
      expect(pane()).not.toHaveTextContent('client notice')
    }
    // The store holds exactly those eleven names beside the client notices.
    const held = new Set(session.getState().logs.logs.map((line) => line.event).filter((name) => name !== null))
    expect(held).toEqual(new Set(LOG_EVENTS.map(([event]) => event)))
    session.stop()
  })

  it('writes tick_user_inputs_processed only when commands were processed', async () => {
    const server = createServer()
    const { session, es } = await connect(server)
    renderIn(session, 'logs')
    emitAll(
      es,
      [
        ['tick_user_inputs_processed', { tick_id: 6, command_count: 0 }],
        ['tick_user_inputs_processed', { tick_id: 7 }],
        ['tick_user_inputs_processed', { tick_id: 8, command_count: 3 }],
      ],
      1,
    )
    await waitFor(() => expect(texts(logList()).some((line) => line.includes('inputs_processed T8 commands=3'))).toBe(true))
    expect(texts(logList()).filter((line) => line.includes('inputs_processed'))).toHaveLength(1)
    session.stop()
  })

  it('does not list the events of Pipeline, Books or Accounts', async () => {
    const server = createServer()
    const { session, es } = await connect(server)
    renderIn(session, 'logs')
    const seq = emitAll(
      es,
      [
        ['transaction_intent_event', ORIGINAL_INTENT],
        ['fee_accrual_event', FEE],
        ['invoice_transaction_event', INVOICE],
        ['settlement_demand_event', DEMAND],
        ...OTHER_SECTION_EVENTS,
      ],
      1,
    )
    emitAll(es, [['tick_committed', { tick_id: 5 }]], seq)
    await waitFor(() => expect(texts(logList()).some((line) => line.startsWith('tick_committed T5'))).toBe(true))

    const windowed = session.getState().logs.logs.filter((line) => line.event !== null)
    expect(windowed.map((line) => line.event)).toEqual(['tick_committed'])
    for (const line of texts(logList())) {
      expect(line).not.toMatch(/^(intent\[|fee |invoice |demand |post |settle |xfer )/)
    }
    session.stop()
  })

  it('shows a filled record with the same line as a live event', async () => {
    const outcome = LOG_EVENTS.find(([event]) => event === 'action_outcome')
    if (!outcome) throw new Error('fixture has no action_outcome')
    const server = createServer({
      snapshot: makeSnapshot({ tick_id: 6, last_event_seq: 1 }),
      records: [rec(1, 6, 'action_outcome', outcome[1])],
    })
    const { session, es } = await connect(server)
    renderIn(session, 'logs')
    es.emit({ event: 'action_outcome', data: outcome[1], seq: 2 })
    await waitFor(() => expect(texts(logList()).filter((line) => line.startsWith('Spend T6'))).toHaveLength(2))
    const [filled, live] = texts(logList()).filter((line) => line.startsWith('Spend T6'))
    expect(filled).toBe(live)
    expect(live).toContain('txn=31 amt=1,234.50 USD [OK]')
    session.stop()
  })

  it('says that a client notice has no event payload', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connect(server)
    renderIn(session, 'logs')

    const notice = rowWith(logList(), 'event stream connected')
    await user.click(notice)
    expect(paneLines()).toEqual(['event stream connected', 'client notice: this line has no event payload'])
    session.stop()
  })

  it('shows the notice of a control command and of Exit the same way, in the shell', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session } = await connect(server)
    render(<App session={session} />)

    await user.click(screen.getByRole('button', { name: 'Pause' }))
    await settle()
    await user.click(screen.getByRole('button', { name: 'Exit' }))
    await user.keyboard('7')

    const list = await screen.findByRole('listbox', { name: 'Log lines' })
    await user.click(rowWith(list, 'pause: accepted=true effect=pause_immediate run_mode=paused'))
    expect(paneLines()).toEqual([
      'pause: accepted=true effect=pause_immediate run_mode=paused',
      'client notice: this line has no event payload',
    ])

    await user.click(rowWith(list, 'exit: this browser session disconnected'))
    expect(paneLines()[0]).toContain('exit: this browser session disconnected')
    expect(paneLines()[1]).toBe('client notice: this line has no event payload')
    expect(paneLines()).toHaveLength(2)
    session.stop()
  })

  it('asks Older for the eleven Logs event names only', async () => {
    const user = userEvent.setup()
    const records: HistoryRecord[] = []
    let seq = 1
    for (let tick = 1; tick <= 9; tick++) {
      records.push(rec(seq++, tick, 'fee_accrual_event', { fee_id: `fee_t${tick}` }))
      records.push(rec(seq++, tick, 'tick_committed', {}))
    }
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 9, last_event_seq: seq - 1 }), records })
    const { session } = await connect(server)
    renderIn(session, 'logs')
    const before = server.calls.length

    await user.click(screen.getByRole('button', { name: 'Older' }))
    await waitFor(() => expect(texts(logList()).some((line) => line.startsWith('tick_committed T4'))).toBe(true))
    const fetch = server.calls[before]
    expect(fetch.query.get('from_tick')).toBe('4')
    expect(fetch.query.get('to_tick')).toBe('6')
    expect(fetch.query.getAll('event')).toEqual([
      'tick_intake_window_opened',
      'tick_intake_window_closed',
      'tick_user_inputs_processed',
      'tick_committed',
      'pause_requested',
      'pause_cancelled',
      'command_ack',
      'action_outcome',
      'operator_message_event',
      'operator_action_ack_event',
      'speed_changed',
    ])
    // The fetched block sits above the window.
    expect(texts(logList()).slice(0, 3)).toEqual([
      expect.stringMatching(/^tick_committed T4 /),
      expect.stringMatching(/^tick_committed T5 /),
      expect.stringMatching(/^tick_committed T6 /),
    ])
    expect(screen.getByTestId('window-note-logs')).toHaveTextContent('Logs holds the last 3 ticks')

    await user.click(screen.getByRole('button', { name: 'Live' }))
    await waitFor(() => expect(texts(logList()).some((line) => line.startsWith('tick_committed T4'))).toBe(false))
    session.stop()
  })
})
