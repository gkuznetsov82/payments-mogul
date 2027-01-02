// Handoff 93 criteria 8, 13 and 14 for the Pipeline and Logs sections
// (spec 60 View B, §Web client "Windowed event names", §Selected-row detail),
// and handoff 94 criteria 3, 6 and 10 (spec 60 §Web client filters and World
// layout: Pipeline, Logs; §In-app links, Detail panes), and handoff 103
// criterion 8 (spec 60 §Open in Flows: Pipeline, the product of the selected
// intent; detail panes, beside a party id or a product id).
// Ids are fixture data of an invented world; the default world is the one
// captured from the engine (src/test/default-world.json).

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it } from 'vitest'
import App from '../App'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { filterKey } from '../filters'
import { SCOPE_ALL } from '../scope'
import { defaultWorld } from '../test/defaultWorld'
import { MockEventSource, connect, createServer, makeSnapshot, rec, settle } from '../test/harness'
import type { MockServer } from '../test/harness'
import type { Envelope, FlowNodeRef, HistoryRecord, Payload } from '../types'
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
/** The id links of the pane, in order. `Open in Flows`, the second action
 *  beside a party, product or holder id (handoff 103), is not one of them. */
const paneIdLinks = () =>
  within(pane())
    .queryAllByRole('button')
    .filter((el) => !el.hasAttribute('data-flow-link'))
/** What follows a linked party or product id on its line of the pane. */
const FLOWS = ' · Open in Flows'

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
      `  beneficiary_product_id: p_scheme${FLOWS}`,
      '  beneficiary_role: scheme',
      '  fee_amount: {"amount": "12.66", "currency": "USD"}',
      '  fee_id: fee_scheme',
      '  fixed_component: {"amount": "0.31", "currency": "USD"}',
      '  percent_component: {"amount": "12.35", "currency": "USD"}',
      '  pipeline_profile_id: channel_profile',
      `  product_id: p_scheme${FLOWS}`,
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
      `  creditor_agent_id: v_scheme${FLOWS}`,
      `  debtor_agent_id: v_issuer${FLOWS}`,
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

// ---------------------------------------------------------------- handoff 94

const selector = (name: string) => screen.getByRole('combobox', { name }) as HTMLSelectElement
const optionsOf = (name: string) => [...selector(name).options].map((o) => o.value)
const tickFrom = () => screen.getByLabelText('Tick from') as HTMLInputElement
const tickTo = () => screen.getByLabelText('Tick to') as HTMLInputElement
const textBox = () => screen.getByLabelText('Text') as HTMLInputElement
const clearButton = () => screen.getByRole('button', { name: 'Clear filters' })

/** One pipeline world: three intents of two roots, a fee, two invoices, a demand. */
const P_ORIGINAL: Payload = {
  tick_id: 5,
  product_id: 'p_scheme',
  pipeline_profile_id: 'channel_profile',
  intent_id: 'Spend-Authorization',
  root_intent_id: 'root-5-a',
  root_kind: 'Spend',
  message_kind: 'authorization',
  intent_stage: 'original_incoming',
  pop_id: 'pop_a',
  instrument_vendor_id: 'v_issuer',
  instrument_product_id: 'p_card',
  txn_count: 31,
  amount: { amount: '1234.50', currency: 'USD' },
}
const P_ROUTED: Payload = {
  tick_id: 5,
  product_id: 'p_scheme',
  pipeline_profile_id: 'channel_profile',
  intent_id: 'to_issuer',
  root_intent_id: 'root-5-a',
  root_kind: 'Spend',
  message_kind: 'authorization',
  intent_stage: 'routed_outgoing',
  destination_role: 'issuer_processor',
  destination_vendor_id: 'v_issuer',
  destination_product_id: 'p_card',
  txn_count: 31,
  amount: { amount: '1234.50', currency: 'USD' },
  status: 'executed',
  reason_code: 'OK',
}
const P_REJECTED: Payload = {
  tick_id: 6,
  product_id: 'p_card',
  pipeline_profile_id: 'card_profile',
  intent_id: 'to_processor',
  root_intent_id: 'root-6-b',
  root_kind: 'Return',
  message_kind: 'clearing',
  intent_stage: 'routed_outgoing',
  destination_role: 'processor',
  destination_product_id: 'p_proc',
  txn_count: 2,
  amount: { amount: '20.00', currency: 'USD' },
  status: 'rejected',
  reason_code: 'INSUFFICIENT_BALANCE',
}
const P_FEE: Payload = {
  tick_id: 6,
  product_id: 'p_scheme',
  pipeline_profile_id: 'channel_profile',
  fee_id: 'fee_scheme',
  trigger_id: 'Spend-Clearing',
  beneficiary_agent_id: 'v_scheme',
  beneficiary_product_id: 'p_scheme',
  payer_agent_id: 'v_issuer',
  fee_amount: { amount: '12.66', currency: 'USD' },
  status: 'accrued',
}
const P_INVOICE_FEE: Payload = {
  tick_id: 6,
  product_id: 'p_scheme',
  invoice_id: 'inv_fee_1',
  invoice_category: 'fee',
  fee_id: 'fee_scheme',
  creditor_agent_id: 'v_scheme',
  debtor_agent_id: 'v_issuer',
  amount: { amount: '42.10', currency: 'USD' },
  payable: true,
  status: 'invoiced',
}
const P_INVOICE_SD: Payload = {
  tick_id: 7,
  product_id: 'p_scheme',
  invoice_id: 'inv_sd_1',
  invoice_category: 'settlement_demand',
  settlement_demand_id: 'sd_clearing',
  creditor_agent_id: 'v_scheme',
  debtor_agent_id: 'pop_a',
  amount: { amount: '1234.50', currency: 'USD' },
  payable: true,
  status: 'invoiced',
}
const P_DEMAND: Payload = {
  tick_id: 7,
  settlement_demand_id: 'sd_clearing',
  creditor_agent_id: 'v_scheme',
  debtor_agent_id: 'v_issuer',
  amount: { amount: '1234.50', currency: 'USD' },
}
const PIPELINE_WORLD: [string, Payload][] = [
  ['transaction_intent_event', P_ORIGINAL],
  ['transaction_intent_event', P_ROUTED],
  ['transaction_intent_event', P_REJECTED],
  ['fee_accrual_event', P_FEE],
  ['invoice_transaction_event', P_INVOICE_FEE],
  ['invoice_transaction_event', P_INVOICE_SD],
  ['settlement_demand_event', P_DEMAND],
]
/** Short names of the seven lines, in stream order. */
const NAMES = ['original', 'routed', 'rejected', 'fee', 'invoice_fee', 'invoice_sd', 'demand']

/** Which of the seven lines are shown, by short name. */
function shownNames(): string[] {
  const marks: [string, RegExp][] = [
    ['original', /^intent\[original\]/],
    ['routed', /^intent\[routed\/executed\]/],
    ['rejected', /^intent\[routed\/rejected\]/],
    ['fee', /^fee T/],
    ['invoice_fee', /^invoice .*id=inv_fee_1/],
    ['invoice_sd', /^invoice .*id=inv_sd_1/],
    ['demand', /^demand T/],
  ]
  return texts(pipelineList()).map((line) => marks.find(([, mark]) => mark.test(line))?.[0] ?? `? ${line}`)
}

async function pipelineWorld(events: [string, Payload][] = PIPELINE_WORLD) {
  const server = createServer()
  const { session, es } = await connect(server)
  renderIn(session, 'pipeline')
  emitAll(es, events, 1)
  await waitFor(() => expect(texts(pipelineList())).toHaveLength(events.length))
  return { server, session, es }
}

describe('Pipeline filters (handoff 94 criterion 3)', () => {
  beforeEach(() => MockEventSource.reset())

  it('shows every held line while every filter is All', async () => {
    const { session } = await pipelineWorld()
    expect(shownNames()).toEqual(NAMES)
    for (const name of ['Product', 'Counterparty', 'Kind', 'Root kind', 'Message kind', 'Category', 'Status', 'Root intent']) {
      expect(selector(name).value).toBe(SCOPE_ALL)
    }
    expect(clearButton()).toBeDisabled()
    expect(screen.queryByTestId('filter-note-pipeline')).not.toBeInTheDocument()
    session.stop()
  })

  it('product: one product_id or destination_product_id', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    // The snapshot's products and the ones only a held line names.
    expect(optionsOf('Product')).toEqual([SCOPE_ALL, 'p_card', 'p_proc', 'p_scheme'])

    await user.selectOptions(selector('Product'), 'p_card')
    // Routed to p_card, and sent from p_card.
    expect(shownNames()).toEqual(['routed', 'rejected'])
    await user.selectOptions(selector('Product'), 'p_proc')
    expect(shownNames()).toEqual(['rejected'])
    await user.selectOptions(selector('Product'), 'p_scheme')
    // The demand names no product: it is hidden.
    expect(shownNames()).toEqual(['original', 'routed', 'fee', 'invoice_fee', 'invoice_sd'])
    session.stop()
  })

  it('counterparty: each of the eight fields the spec names', async () => {
    const user = userEvent.setup()
    const FIELDS = [
      'creditor_agent_id',
      'debtor_agent_id',
      'beneficiary_agent_id',
      'payer_agent_id',
      'destination_vendor_id',
      'instrument_vendor_id',
      'instrument_product_id',
      'pop_id',
    ]
    // One line per field, told apart by its fee id, and one that names no party.
    const events: [string, Payload][] = [
      ...FIELDS.map((field, i): [string, Payload] => ['fee_accrual_event', { tick_id: 5, fee_id: `fee_${i}`, [field]: `cp_${field}` }]),
      ['fee_accrual_event', { tick_id: 5, fee_id: 'fee_none', product_id: 'cp_pop_id', source_agent_id: 'cp_pop_id' }],
    ]
    const { session } = await pipelineWorld(events)
    expect(optionsOf('Counterparty')).toEqual([SCOPE_ALL, ...FIELDS.map((field) => `cp_${field}`).sort()])

    for (const [i, field] of FIELDS.entries()) {
      await user.selectOptions(selector('Counterparty'), `cp_${field}`)
      const lines = texts(pipelineList())
      expect(lines, field).toHaveLength(1)
      expect(lines[0], field).toContain(`id=fee_${i} `)
    }
    await user.selectOptions(selector('Counterparty'), SCOPE_ALL)
    expect(texts(pipelineList())).toHaveLength(9)
    session.stop()
  })

  it('counterparty: one id matches whichever field carries it', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    expect(optionsOf('Counterparty')).toEqual([SCOPE_ALL, 'p_card', 'pop_a', 'v_issuer', 'v_scheme'])
    await user.selectOptions(selector('Counterparty'), 'v_issuer')
    // instrument vendor, destination vendor, payer, debtor, debtor.
    expect(shownNames()).toEqual(['original', 'routed', 'fee', 'invoice_fee', 'demand'])
    await user.selectOptions(selector('Counterparty'), 'pop_a')
    expect(shownNames()).toEqual(['original', 'invoice_sd'])
    await user.selectOptions(selector('Counterparty'), 'p_card')
    expect(shownNames()).toEqual(['original'])
    session.stop()
  })

  it('kind: the four event names', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    expect(optionsOf('Kind')).toEqual([
      SCOPE_ALL,
      'transaction_intent_event',
      'fee_accrual_event',
      'invoice_transaction_event',
      'settlement_demand_event',
    ])
    await user.selectOptions(selector('Kind'), 'transaction_intent_event')
    expect(shownNames()).toEqual(['original', 'routed', 'rejected'])
    await user.selectOptions(selector('Kind'), 'fee_accrual_event')
    expect(shownNames()).toEqual(['fee'])
    await user.selectOptions(selector('Kind'), 'invoice_transaction_event')
    expect(shownNames()).toEqual(['invoice_fee', 'invoice_sd'])
    await user.selectOptions(selector('Kind'), 'settlement_demand_event')
    expect(shownNames()).toEqual(['demand'])
    session.stop()
  })

  it('root kind and message kind: the values held intents carry', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    expect(optionsOf('Root kind')).toEqual([SCOPE_ALL, 'Return', 'Spend'])
    expect(optionsOf('Message kind')).toEqual([SCOPE_ALL, 'authorization', 'clearing'])

    await user.selectOptions(selector('Root kind'), 'Spend')
    expect(shownNames()).toEqual(['original', 'routed'])
    await user.selectOptions(selector('Root kind'), 'Return')
    expect(shownNames()).toEqual(['rejected'])
    await user.selectOptions(selector('Root kind'), SCOPE_ALL)

    await user.selectOptions(selector('Message kind'), 'authorization')
    expect(shownNames()).toEqual(['original', 'routed'])
    await user.selectOptions(selector('Message kind'), 'clearing')
    expect(shownNames()).toEqual(['rejected'])
    session.stop()
  })

  it('category: fee and settlement_demand, and an intent is hidden whenever it is not All', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    expect(optionsOf('Category')).toEqual([SCOPE_ALL, 'fee', 'settlement_demand'])

    await user.selectOptions(selector('Category'), 'fee')
    // The fee accrual and the invoice whose invoice_category is fee.
    expect(shownNames()).toEqual(['fee', 'invoice_fee'])
    await user.selectOptions(selector('Category'), 'settlement_demand')
    // The invoice of that category and the settlement demand event.
    expect(shownNames()).toEqual(['invoice_sd', 'demand'])
    await user.selectOptions(selector('Category'), SCOPE_ALL)
    expect(shownNames()).toEqual(NAMES)
    session.stop()
  })

  it('category: a demand whose invoice_category is fee is a fee line too', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld([
      ...PIPELINE_WORLD,
      ['settlement_demand_event', { ...P_DEMAND, settlement_demand_id: 'sd_fee_like', invoice_category: 'fee' }],
    ])
    await user.selectOptions(selector('Category'), 'fee')
    expect(texts(pipelineList()).map((line) => line.split(' ').slice(0, 3).join(' '))).toEqual([
      'fee T6 prof=channel_profile',
      'invoice T6 date=None',
      'demand T7 sd_fee_like',
    ])
    await user.selectOptions(selector('Category'), 'settlement_demand')
    expect(texts(pipelineList()).filter((line) => line.startsWith('demand T7'))).toHaveLength(2)
    session.stop()
  })

  it('status: one status a held line carries', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    expect(optionsOf('Status')).toEqual([SCOPE_ALL, 'accrued', 'executed', 'invoiced', 'rejected'])
    await user.selectOptions(selector('Status'), 'rejected')
    expect(shownNames()).toEqual(['rejected'])
    await user.selectOptions(selector('Status'), 'invoiced')
    expect(shownNames()).toEqual(['invoice_fee', 'invoice_sd'])
    await user.selectOptions(selector('Status'), 'accrued')
    expect(shownNames()).toEqual(['fee'])
    // The original intent and the demand carry no status: hidden under any.
    await user.selectOptions(selector('Status'), 'executed')
    expect(shownNames()).toEqual(['routed'])
    session.stop()
  })

  it('root intent: the original intent and its routed derivatives', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    expect(optionsOf('Root intent')).toEqual([SCOPE_ALL, 'root-5-a', 'root-6-b'])
    await user.selectOptions(selector('Root intent'), 'root-5-a')
    expect(shownNames()).toEqual(['original', 'routed'])
    await user.selectOptions(selector('Root intent'), 'root-6-b')
    expect(shownNames()).toEqual(['rejected'])
    session.stop()
  })

  it('tick range: inclusive, either bound alone, and emptied again', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    await user.type(tickFrom(), '6')
    expect(shownNames()).toEqual(['rejected', 'fee', 'invoice_fee', 'invoice_sd', 'demand'])
    await user.type(tickTo(), '6')
    expect(shownNames()).toEqual(['rejected', 'fee', 'invoice_fee'])
    await user.clear(tickFrom())
    expect(shownNames()).toEqual(['original', 'routed', 'rejected', 'fee', 'invoice_fee'])
    await user.clear(tickTo())
    await user.type(tickTo(), '4')
    expect(shownNames()).toEqual([])
    await user.clear(tickTo())
    expect(shownNames()).toEqual(NAMES)
    session.stop()
  })

  it('text: the visible line, whatever the letter case', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    // `[[` types one `[`.
    await user.type(textBox(), 'INTENT[[ROUTED')
    expect(textBox().value).toBe('INTENT[ROUTED')
    expect(shownNames()).toEqual(['routed', 'rejected'])
    await user.clear(textBox())
    await user.type(textBox(), 'amt=1,234.50 usd')
    expect(shownNames()).toEqual(['original', 'routed', 'invoice_sd', 'demand'])
    await user.clear(textBox())
    await user.type(textBox(), 'no line says this')
    expect(shownNames()).toEqual([])
    expect(pipelineList()).toHaveTextContent('(no held line matches the filters)')
    session.stop()
  })

  it('text: intent id, root intent id, fee id, invoice id, settlement demand id, trigger id and reason code', async () => {
    const user = userEvent.setup()
    const FIELDS = ['intent_id', 'root_intent_id', 'fee_id', 'invoice_id', 'trigger_id', 'reason_code']
    // A demand line shows none of these fields, and an invoice line does not
    // show its settlement demand id: each is found through the payload alone.
    const events: [string, Payload][] = [
      ...FIELDS.map((field, i): [string, Payload] => [
        'settlement_demand_event',
        { tick_id: 5, settlement_demand_id: `sd_${i}`, creditor_agent_id: 'v_scheme', debtor_agent_id: 'v_issuer', [field]: `Needle-${field}` },
      ]),
      ['invoice_transaction_event', { tick_id: 5, invoice_id: 'inv_9', invoice_category: 'fee', settlement_demand_id: 'Needle-settlement_demand_id' }],
      // Not a field the spec names: never found.
      ['settlement_demand_event', { tick_id: 5, settlement_demand_id: 'sd_other', pipeline_profile_id: 'Needle-pipeline_profile_id' }],
    ]
    const { session } = await pipelineWorld(events)
    for (const line of texts(pipelineList())) {
      if (line.startsWith('demand')) expect(line).not.toContain('Needle')
      else expect(line).not.toContain('Needle-settlement_demand_id')
    }

    for (const [i, field] of FIELDS.entries()) {
      await user.clear(textBox())
      await user.type(textBox(), `needle-${field}`)
      const lines = texts(pipelineList())
      expect(lines, field).toHaveLength(1)
      expect(lines[0], field).toContain(`demand T5 sd_${i} `)
    }
    await user.clear(textBox())
    await user.type(textBox(), 'NEEDLE-SETTLEMENT_DEMAND_ID')
    expect(texts(pipelineList())).toEqual([expect.stringContaining('id=inv_9')])

    await user.clear(textBox())
    await user.type(textBox(), 'needle-pipeline_profile_id')
    expect(texts(pipelineList())).toEqual([])
    // Every named field at once: the seven lines that carry a needle.
    await user.clear(textBox())
    await user.type(textBox(), 'needle-')
    expect(texts(pipelineList())).toHaveLength(7)
    session.stop()
  })

  it('combines the filters, and Clear filters restores the full held list', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    await user.selectOptions(selector('Product'), 'p_scheme')
    await user.selectOptions(selector('Counterparty'), 'v_issuer')
    expect(shownNames()).toEqual(['original', 'routed', 'fee', 'invoice_fee'])
    await user.selectOptions(selector('Kind'), 'transaction_intent_event')
    expect(shownNames()).toEqual(['original', 'routed'])
    await user.selectOptions(selector('Status'), 'executed')
    expect(shownNames()).toEqual(['routed'])
    await user.type(tickFrom(), '5')
    await user.type(tickTo(), '5')
    await user.type(textBox(), 'to_issuer')
    expect(shownNames()).toEqual(['routed'])
    expect(screen.getByTestId('filter-note-pipeline')).toHaveTextContent('Filters show 1 of 7 held lines. Totals are not affected.')
    // One more filter that the line fails hides it.
    await user.selectOptions(selector('Category'), 'fee')
    expect(shownNames()).toEqual([])

    await user.click(clearButton())
    expect(shownNames()).toEqual(NAMES)
    for (const name of ['Product', 'Counterparty', 'Kind', 'Root kind', 'Message kind', 'Category', 'Status', 'Root intent']) {
      expect(selector(name).value).toBe(SCOPE_ALL)
    }
    expect(tickFrom().value).toBe('')
    expect(tickTo().value).toBe('')
    expect(textBox().value).toBe('')
    expect(clearButton()).toBeDisabled()
    // The session held all seven lines throughout.
    expect(session.getState().logs.pipeline).toHaveLength(7)
    session.stop()
  })

  it('issues no request on a filter change, and leaves the snapshot alone', async () => {
    const user = userEvent.setup()
    const { session, server } = await pipelineWorld()
    await settle()
    const before = server.calls.length
    const snapshot = session.getState().snapshot

    await user.selectOptions(selector('Product'), 'p_card')
    await user.selectOptions(selector('Counterparty'), 'v_issuer')
    await user.selectOptions(selector('Kind'), 'transaction_intent_event')
    await user.selectOptions(selector('Root kind'), 'Spend')
    await user.selectOptions(selector('Message kind'), 'authorization')
    await user.selectOptions(selector('Category'), 'fee')
    await user.selectOptions(selector('Status'), 'executed')
    await user.selectOptions(selector('Root intent'), 'root-5-a')
    await user.type(tickFrom(), '5')
    await user.type(tickTo(), '7')
    await user.type(textBox(), 'intent')
    await user.click(clearButton())
    await settle()
    expect(server.calls).toHaveLength(before)
    expect(session.getState().snapshot).toBe(snapshot)
    session.stop()
  })

  it('shows no selection while a filter hides the selected line, and returns it with the line', async () => {
    const user = userEvent.setup()
    const { session } = await pipelineWorld()
    await user.click(rowWith(pipelineList(), 'id=fee_scheme trig='))
    expect(paneLines()[0]).toBe('fee_accrual_event')
    const selected = session.getState().ui.selected.pipeline

    await user.selectOptions(selector('Kind'), 'transaction_intent_event')
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    expect(within(pipelineList()).getAllByRole('option').some((row) => row.getAttribute('aria-selected') === 'true')).toBe(false)
    expect(session.getState().ui.selected.pipeline).toBe(selected)

    await user.selectOptions(selector('Kind'), 'fee_accrual_event')
    expect(paneLines()[0]).toBe('fee_accrual_event')
    expect(within(pipelineList()).getByRole('option')).toHaveAttribute('aria-selected', 'true')
    await user.click(clearButton())
    expect(paneLines()).toContain('  fee_id: fee_scheme')
    session.stop()
  })

  it('keeps the filters while the operator is in another section, in the shell', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    render(<App session={session} />)
    emitAll(es, PIPELINE_WORLD, 1)
    await user.keyboard('2')
    await waitFor(() => expect(texts(pipelineList())).toHaveLength(7))
    await user.selectOptions(selector('Kind'), 'fee_accrual_event')
    await user.type(textBox(), 'fee_scheme')
    expect(shownNames()).toEqual(['fee'])

    // A digit typed in the text box or with a selector focused is text, not a section key.
    await user.type(textBox(), '7')
    expect(textBox().value).toBe('fee_scheme7')
    expect(session.getState().ui.section).toBe('pipeline')
    await user.type(textBox(), '{Backspace}')
    selector('Kind').focus()
    await user.keyboard('3')
    expect(session.getState().ui.section).toBe('pipeline')

    selector('Kind').blur()
    await user.keyboard('7')
    await screen.findByRole('listbox', { name: 'Log lines' })
    // Logs has its own filters: nothing of Pipeline's shows there.
    expect(textBox().value).toBe('')
    await user.keyboard('2')
    await screen.findByRole('listbox', { name: 'Pipeline events' })
    expect(selector('Kind').value).toBe('fee_accrual_event')
    expect(textBox().value).toBe('fee_scheme')
    expect(shownNames()).toEqual(['fee'])
    session.stop()
  })

  // Spec 60 §In-app links: a link "sets every other filter of the destination
  // view to All, and moves focus to the destination list or pane".
  it('a product jump lands here with product set, every other filter All and keyboard focus on the list', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    render(<App session={session} />)
    emitAll(es, PIPELINE_WORLD, 1)
    await user.keyboard('2')
    await waitFor(() => expect(texts(pipelineList())).toHaveLength(7))
    await user.selectOptions(selector('Kind'), 'fee_accrual_event')
    await user.type(tickFrom(), '6')
    await user.type(textBox(), 'fee_scheme')
    expect(shownNames()).toEqual(['fee'])
    textBox().blur()
    await user.keyboard('1')
    await waitFor(() => expect(screen.queryByRole('listbox', { name: 'Pipeline events' })).not.toBeInTheDocument())

    session.openPipelineForProduct('p_card')
    const list = await screen.findByRole('listbox', { name: 'Pipeline events' })
    await waitFor(() => expect(list).toHaveFocus())
    expect(selector('Product').value).toBe('p_card')
    expect(selector('Kind').value).toBe(SCOPE_ALL)
    expect(tickFrom().value).toBe('')
    expect(textBox().value).toBe('')
    expect(shownNames()).toEqual(['routed', 'rejected'])

    // The request is spent: opening Pipeline by its key later takes no focus.
    await user.keyboard('7')
    await screen.findByRole('listbox', { name: 'Log lines' })
    await user.keyboard('2')
    expect(await screen.findByRole('listbox', { name: 'Pipeline events' })).not.toHaveFocus()
    expect(selector('Product').value).toBe('p_card')
    session.stop()
  })
})

describe('Logs filters (handoff 94 criterion 6)', () => {
  beforeEach(() => MockEventSource.reset())

  const logWorld = async () => {
    const server = createServer()
    const { session, es } = await connect(server)
    renderIn(session, 'logs')
    emitAll(
      es,
      LOG_EVENTS.map(([event, data]) => [event, data]),
      1,
    )
    await waitFor(() => expect(session.getState().logs.logs.filter((line) => line.event !== null)).toHaveLength(11))
    await settle()
    return { server, session, es }
  }
  const shownEvents = (session: Session) => {
    const lines = texts(logList())
    return session
      .getState()
      .logs.logs.filter((line) => lines.includes(line.text))
      .map((line) => line.event)
  }

  it('offers All, the eleven event names of the Logs window and client notice', async () => {
    const { session } = await logWorld()
    expect(optionsOf('Event')).toEqual([SCOPE_ALL, ...LOG_EVENTS.map(([event]) => event), 'client notice'])
    expect(selector('Event').value).toBe(SCOPE_ALL)
    // The only filters of Logs: event, the tick range and the text box.
    expect(within(screen.getByRole('group', { name: 'Logs filters' })).getAllByRole('combobox')).toHaveLength(1)
    session.stop()
  })

  it('event: each held event name shows the lines of that event alone', async () => {
    const user = userEvent.setup()
    const { session } = await logWorld()
    for (const [event, , fragment] of LOG_EVENTS) {
      await user.selectOptions(selector('Event'), event)
      const lines = texts(logList())
      expect(lines, event).toHaveLength(1)
      expect(lines[0], event).toContain(fragment)
      expect(shownEvents(session), event).toEqual([event])
    }
    session.stop()
  })

  it('event: client notice shows the lines that have no stream payload', async () => {
    const user = userEvent.setup()
    const { session } = await logWorld()
    const notices = session.getState().logs.logs.filter((line) => line.event === null)
    expect(notices.length).toBeGreaterThan(0)

    await user.selectOptions(selector('Event'), 'client notice')
    expect(texts(logList())).toEqual(notices.map((line) => line.text))
    expect(texts(logList()).some((line) => line.includes('event stream connected'))).toBe(true)
    await user.click(within(logList()).getAllByRole('option')[0])
    expect(paneLines()[1]).toBe('client notice: this line has no event payload')

    await user.selectOptions(selector('Event'), SCOPE_ALL)
    expect(texts(logList())).toHaveLength(notices.length + 11)
    session.stop()
  })

  it('event: a held lifecycle event outside the window list is offered and filtered too', async () => {
    const user = userEvent.setup()
    const { session, es } = await logWorld()
    es.emit({ event: 'an_event_this_client_does_not_know', data: { tick_id: 6 }, seq: 50 })
    await waitFor(() => expect(optionsOf('Event')).toContain('an_event_this_client_does_not_know'))
    await user.selectOptions(selector('Event'), 'an_event_this_client_does_not_know')
    expect(texts(logList())).toEqual(['an_event_this_client_does_not_know'])
    session.stop()
  })

  it('tick range: the lines of those ticks; a line with no tick_id is hidden once a bound is set', async () => {
    const user = userEvent.setup()
    const { session, es } = await logWorld()
    es.emit({ event: 'tick_committed', data: { tick_id: 7, simulation_date: '2030-03-08' }, seq: 60 })
    es.emit({ event: 'pause_requested', data: { tick_id: 8 }, seq: 61 })
    await waitFor(() => expect(texts(logList()).some((line) => line.startsWith('pause_requested T8'))).toBe(true))
    const withTick = (from: number, to: number) =>
      session
        .getState()
        .logs.logs.filter((line) => typeof line.data?.tick_id === 'number' && line.data.tick_id >= from && line.data.tick_id <= to)
        .map((line) => line.text)

    await user.type(tickFrom(), '7')
    expect(texts(logList())).toEqual(withTick(7, 99))
    expect(texts(logList())).toHaveLength(2)
    await user.type(tickTo(), '7')
    expect(texts(logList())).toEqual([expect.stringMatching(/^tick_committed T7 /)])

    await user.clear(tickFrom())
    await user.clear(tickTo())
    await user.type(tickTo(), '6')
    expect(texts(logList())).toEqual(withTick(0, 6))
    // The nine lines of tick 6: a client notice, command_ack and
    // speed_changed carry no tick_id, so a bound hides them.
    expect(texts(logList())).toHaveLength(9)
    for (const hidden of ['event stream connected', 'command_ack', 'speed_changed']) {
      expect(texts(logList()).some((line) => line.includes(hidden)), hidden).toBe(false)
    }

    await user.selectOptions(selector('Event'), 'client notice')
    expect(texts(logList())).toEqual([])
    await user.clear(tickTo())
    expect(texts(logList()).length).toBeGreaterThan(0)
    session.stop()
  })

  it('text: the visible line and the payload ids', async () => {
    const user = userEvent.setup()
    const { session } = await logWorld()
    // The visible line, case-insensitive.
    await user.type(textBox(), 'INPUTS_PROCESSED t6')
    expect(texts(logList())).toEqual([expect.stringContaining('inputs_processed T6 commands=2')])
    // A client notice is found by its line.
    await user.clear(textBox())
    await user.type(textBox(), 'stream connected')
    expect(texts(logList())).toEqual([expect.stringContaining('event stream connected')])

    // A payload id the line does not show in full: the command id is cut to
    // eight characters in the line.
    await user.clear(textBox())
    await user.type(textBox(), '3333-444455556666')
    expect(texts(logList())).toEqual([expect.stringContaining('command_ack c0ffee00...')])
    // `message_id` is not in the message line.
    await user.clear(textBox())
    await user.type(textBox(), 'MSG-1')
    expect(texts(logList())).toEqual([expect.stringContaining('msg/warning insufficient_funds')])
    // An id shared by several lines finds each of them.
    await user.clear(textBox())
    await user.type(textBox(), 'inv_fee_1')
    expect(texts(logList())).toEqual([
      expect.stringContaining('msg/warning insufficient_funds'),
      expect.stringContaining('action_ack hold invoice=inv_fee_1'),
    ])
    session.stop()
  })

  it('text: a payload field that is neither in the line nor an id is not searched', async () => {
    const user = userEvent.setup()
    const { session, es } = await logWorld()
    es.emit({
      event: 'operator_message_event',
      data: { tick_id: 6, message_id: 'msg-2', severity: 'info', message_type: 'note', agent_id: 'v_scheme', body: 'a body the line omits' },
      seq: 70,
    })
    await waitFor(() => expect(texts(logList()).some((line) => line.includes('msg/info note'))).toBe(true))
    await user.type(textBox(), 'body the line omits')
    expect(texts(logList())).toEqual([])
    await user.clear(textBox())
    await user.type(textBox(), 'msg-2')
    expect(texts(logList())).toEqual([expect.stringContaining('msg/info note')])
    session.stop()
  })

  it('combines event, tick range and text; Clear filters restores the full held list without a request', async () => {
    const user = userEvent.setup()
    const { session, server } = await logWorld()
    const all = texts(logList())
    const before = server.calls.length

    await user.selectOptions(selector('Event'), 'action_outcome')
    await user.type(tickFrom(), '6')
    await user.type(tickTo(), '6')
    await user.type(textBox(), 'pop_a')
    expect(texts(logList())).toEqual([expect.stringContaining('Spend T6 pop=pop_a')])
    expect(screen.getByTestId('filter-note-logs')).toHaveTextContent(`Filters show 1 of ${all.length} held lines.`)
    await user.type(textBox(), 'x')
    expect(texts(logList())).toEqual([])
    expect(logList()).toHaveTextContent('(no held line matches the filters)')

    await user.click(clearButton())
    expect(texts(logList())).toEqual(all)
    expect(selector('Event').value).toBe(SCOPE_ALL)
    expect(session.getState().ui.scope[filterKey('logs', 'event')]).toBeUndefined()
    await settle()
    expect(server.calls).toHaveLength(before)
    session.stop()
  })
})

describe('detail-pane links of the windowed lists (handoff 94 criterion 10)', () => {
  beforeEach(() => MockEventSource.reset())

  const POSTING: Payload = {
    tick_id: 5,
    posting_id: 'post-1',
    product_id: 'p_card',
    source_ledger_ref: 'fee_payable',
    destination_ledger_ref: 'cash',
  }
  const SETTLEMENT: Payload = {
    tick_id: 5,
    invoice_id: 'inv_fee_1',
    invoice_category: 'fee',
    creditor_agent_id: 'v_scheme',
    debtor_agent_id: 'v_issuer',
    final_status: 'failed',
  }
  const TRANSFER: Payload = {
    tick_id: 5,
    transfer_id: 'xfer-1',
    product_id: 'p_card',
    source_agent_id: 'v_issuer',
    destination_agent_id: 'MAL_X',
    source_holder_id: 'pop_a',
    destination_holder_id: 'p_card',
    pop_id: 'pop_a',
    status: 'executed',
  }
  /** An invoice that was paid and left `obligations[]`: closed, and retained. */
  const CLOSED: HistoryRecord[] = [
    rec(1, 3, 'invoice_transaction_event', {
      invoice_id: 'inv_old',
      invoice_category: 'fee',
      creditor_agent_id: 'v_scheme',
      debtor_agent_id: 'v_issuer',
      payable: true,
      status: 'invoiced',
    }),
    rec(2, 4, 'settlement_resolution_event', { invoice_id: 'inv_old', invoice_category: 'fee', final_status: 'paid' }),
  ]

  async function shell(server: MockServer = createServer()) {
    const { session, es } = await connect(server)
    render(<App session={session} />)
    return { server, session, es, user: userEvent.setup() }
  }
  const ui = (session: Session) => session.getState().ui
  const selectedSection = () =>
    within(screen.getByRole('tablist', { name: 'Sections' }))
      .getAllByRole('tab')
      .filter((tab) => tab.getAttribute('aria-selected') === 'true')
      .map((tab) => tab.textContent)
  const paneLink = (name: string) => within(pane()).getAllByRole('button', { name })[0]
  const linkNotice = () => screen.queryByRole('status', { name: 'Link notice' })

  /** Open Pipeline with the seven lines and select the one containing `fragment`. */
  async function pipelineLine(fragment: string, server?: MockServer) {
    const ctx = await shell(server)
    emitAll(ctx.es, PIPELINE_WORLD, 100)
    await ctx.user.keyboard('2')
    await waitFor(() => expect(texts(pipelineList())).toHaveLength(7))
    await ctx.user.click(rowWith(pipelineList(), fragment))
    return ctx
  }

  it('Pipeline: the pane links its party, product and invoice ids, and only those', async () => {
    const { session } = await pipelineLine('id=inv_fee_1')
    expect(paneIdLinks().map((link) => link.textContent)).toEqual([
      'v_scheme', // creditor_agent_id
      'v_issuer', // debtor_agent_id
      'inv_fee_1', // invoice_id
      'p_scheme', // product_id
    ])
    // One field per line, the id as its text; a party or product id is
    // followed by `Open in Flows`, an invoice id is not (handoff 103).
    expect(paneLines()).toEqual([
      'invoice_transaction_event',
      '  amount: {"amount": "42.10", "currency": "USD"}',
      `  creditor_agent_id: v_scheme${FLOWS}`,
      `  debtor_agent_id: v_issuer${FLOWS}`,
      '  fee_id: fee_scheme',
      '  invoice_category: fee',
      '  invoice_id: inv_fee_1',
      '  payable: true',
      `  product_id: p_scheme${FLOWS}`,
      '  status: invoiced',
      '  tick_id: 6',
    ])
    session.stop()
  })

  it('Pipeline: a party id opens World / Agents with that vendor selected', async () => {
    const { session, user } = await pipelineLine('id=inv_fee_1')
    await user.click(paneLink('v_issuer'))
    await waitFor(() => expect(selectedSection()).toEqual(['1 World']))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'v_issuer' } })
    expect(ui(session).scope.worldProduct).toBeUndefined()
    expect(screen.getByRole('tab', { name: 'Agents' })).toHaveAttribute('aria-selected', 'true')
    expect(linkNotice()).not.toBeInTheDocument()
    session.stop()
  })

  it('Pipeline: a Pop id opens World / Pops with that Pop selected', async () => {
    const { session, user } = await pipelineLine('intent[original]')
    await user.click(paneLink('pop_a'))
    await waitFor(() => expect(selectedSection()).toEqual(['1 World']))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })
    expect(screen.getByRole('tab', { name: 'Pops' })).toHaveAttribute('aria-selected', 'true')
    session.stop()
  })

  it('Pipeline: a product id opens World / Agents with its vendor and that product selected', async () => {
    const { session, user } = await pipelineLine('intent[original]')
    // `instrument_product_id` of the intent.
    await user.click(paneLink('p_card'))
    await waitFor(() => expect(selectedSection()).toEqual(['1 World']))
    expect(ui(session)).toMatchObject({
      section: 'world',
      subtab: { world: 'agents' },
      scope: { worldAgent: 'v_issuer', worldProduct: 'p_card' },
    })
    session.stop()
  })

  it('Pipeline: an invoice id opens Obligations with that open row selected, by Enter', async () => {
    const { session, user } = await pipelineLine('id=inv_fee_1')
    paneLink('inv_fee_1').focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(selectedSection()).toEqual(['5 Obligations']))
    expect(ui(session).selected.obligation).toBe('inv_fee_1')
    expect(ui(session).scope.obligationsStatus).toBeUndefined()
    session.stop()
  })

  it('Pipeline: an invoice id opens a closed obligation that history retains', async () => {
    const server = createServer({ snapshot: makeSnapshot({ last_event_seq: 2 }), records: CLOSED })
    const { session, es, user } = await shell(server)
    // The window (ticks 3..5) was filled with the invoice line of tick 3.
    es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 6 }, seq: 3 })
    await user.keyboard('2')
    await user.click(await waitFor(() => rowWith(pipelineList(), 'id=inv_old')))
    await user.click(paneLink('inv_old'))
    await waitFor(() => expect(selectedSection()).toEqual(['5 Obligations']))
    expect(ui(session).selected.obligation).toBe('inv_old')
    // Obligations switched to Closed, as far as needed to show the row.
    expect(ui(session).scope.obligationsStatus).toBe('closed')
    expect(linkNotice()).not.toBeInTheDocument()
    session.stop()
  })

  it('Books / Movements: the party and invoice ids of a settlement and the product id of a posting are links', async () => {
    const { session, es, user } = await shell()
    emitAll(
      es,
      [
        ['posting_entry_event', POSTING],
        ['settlement_resolution_event', SETTLEMENT],
      ],
      1,
    )
    await user.keyboard('3')
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    const list = await screen.findByRole('listbox', { name: 'Books movements' })
    await waitFor(() => expect(within(list).getAllByRole('option')).toHaveLength(2))

    await user.click(rowWith(list, 'id=post-1'))
    expect(paneIdLinks().map((link) => link.textContent)).toEqual(['p_card'])
    await user.click(paneLink('p_card'))
    await waitFor(() => expect(selectedSection()).toEqual(['1 World']))
    expect(ui(session).scope).toMatchObject({ worldAgent: 'v_issuer', worldProduct: 'p_card' })

    await user.keyboard('3')
    await user.click(rowWith(await screen.findByRole('listbox', { name: 'Books movements' }), 'inv=inv_fee_1'))
    expect(paneIdLinks().map((link) => link.textContent)).toEqual(['v_scheme', 'v_issuer', 'inv_fee_1'])
    await user.click(paneLink('v_scheme'))
    await waitFor(() => expect(selectedSection()).toEqual(['1 World']))
    expect(ui(session)).toMatchObject({ subtab: { world: 'agents' }, scope: { worldAgent: 'v_scheme' } })
    // The party link cleared the product the earlier link had selected.
    expect(ui(session).scope.worldProduct).toBeUndefined()

    await user.keyboard('3')
    await user.click(paneLink('inv_fee_1'))
    await waitFor(() => expect(selectedSection()).toEqual(['5 Obligations']))
    expect(ui(session).selected.obligation).toBe('inv_fee_1')
    session.stop()
  })

  it('Accounts / Movements: a holder that is a Pop opens Pops, one that is an instrument opens Agents, MAL opens Agents', async () => {
    const { session, es, user } = await shell()
    emitAll(es, [['value_transfer_event', TRANSFER]], 1)
    await user.keyboard('4')
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    const list = await screen.findByRole('listbox', { name: 'Accounts movements' })
    await user.click(await waitFor(() => rowWith(list, 'id=xfer-1')))
    const kinds = paneIdLinks().map((link) => `${link.getAttribute('data-link-kind')}:${link.textContent}`)
    expect(kinds).toEqual([
      'party:MAL_X', // destination_agent_id
      'any:p_card', // destination_holder_id
      'party:pop_a', // pop_id
      'product:p_card', // product_id
      'party:v_issuer', // source_agent_id
      'any:pop_a', // source_holder_id
    ])

    // source_holder_id: a Pop.
    await user.click(within(pane()).getAllByRole('button', { name: 'pop_a' })[1])
    await waitFor(() => expect(selectedSection()).toEqual(['1 World']))
    expect(ui(session)).toMatchObject({ subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })

    // destination_holder_id: an instrument product.
    await user.keyboard('4')
    await user.click(within(pane()).getAllByRole('button', { name: 'p_card' })[0])
    await waitFor(() => expect(selectedSection()).toEqual(['1 World']))
    expect(ui(session)).toMatchObject({ subtab: { world: 'agents' }, scope: { worldAgent: 'v_issuer', worldProduct: 'p_card' } })

    // destination_agent_id: MAL.
    await user.keyboard('4')
    await user.click(paneLink('MAL_X'))
    await waitFor(() => expect(selectedSection()).toEqual(['1 World']))
    expect(ui(session)).toMatchObject({ subtab: { world: 'agents' }, scope: { worldAgent: 'MAL_X' } })
    session.stop()
  })

  it('an id the snapshot does not carry stays on the view and says so; Dismiss removes the notice', async () => {
    const { session, es, user } = await shell()
    emitAll(
      es,
      [
        ['fee_accrual_event', { tick_id: 5, fee_id: 'fee_x', product_id: 'p_gone', beneficiary_agent_id: 'v_gone', invoice_id: 'inv_gone' }],
      ],
      1,
    )
    await user.keyboard('2')
    await user.click(await waitFor(() => rowWith(pipelineList(), 'id=fee_x')))
    const before = ui(session)

    for (const id of ['v_gone', 'p_gone', 'inv_gone']) {
      await user.click(paneLink(id))
      const notice = await screen.findByRole('status', { name: 'Link notice' })
      await waitFor(() => expect(notice).toHaveTextContent(id))
      // Still on Pipeline, with the same line selected and its pane.
      expect(selectedSection()).toEqual(['2 Pipeline'])
      expect(ui(session)).toEqual(before)
      expect(paneLines()[0]).toBe('fee_accrual_event')
      // The reason is in the Logs list too.
      expect(session.getState().logs.logs.some((line) => line.event === null && line.text.includes(id))).toBe(true)
    }
    expect(screen.getByRole('status', { name: 'Link notice' })).toHaveTextContent(/not in the snapshot|No obligation matches/)

    await user.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(linkNotice()).not.toBeInTheDocument()
    expect(session.getState().linkNotice).toBeNull()
    expect(selectedSection()).toEqual(['2 Pipeline'])
    session.stop()
  })

  it('the notice leaves on the next link that navigates', async () => {
    const { session, es, user } = await shell()
    emitAll(es, [['fee_accrual_event', { tick_id: 5, fee_id: 'fee_x', product_id: 'p_gone', beneficiary_agent_id: 'v_scheme' }]], 1)
    await user.keyboard('2')
    await user.click(await waitFor(() => rowWith(pipelineList(), 'id=fee_x')))
    await user.click(paneLink('p_gone'))
    expect(await screen.findByRole('status', { name: 'Link notice' })).toHaveTextContent('p_gone')

    await user.click(paneLink('v_scheme'))
    await waitFor(() => expect(selectedSection()).toEqual(['1 World']))
    expect(linkNotice()).not.toBeInTheDocument()
    session.stop()
  })

  it('Logs: the detail pane has no links', async () => {
    const { session, es, user } = await shell()
    emitAll(
      es,
      LOG_EVENTS.map(([event, data]) => [event, data]),
      1,
    )
    await user.keyboard('7')
    const list = await screen.findByRole('listbox', { name: 'Log lines' })
    // A line whose payload names a Pop, a vendor and a product.
    await user.click(await waitFor(() => rowWith(list, 'Spend T6 pop=pop_a')))
    expect(paneLines()).toContain('  pop_id: pop_a')
    expect(paneLines()).toContain('  product_id: p_scheme')
    expect(within(pane()).queryAllByRole('button')).toHaveLength(0)
    // And one that names an invoice.
    await user.click(rowWith(list, 'msg/warning insufficient_funds'))
    expect(paneLines()).toContain('  invoice_id: inv_fee_1')
    expect(within(pane()).queryAllByRole('button')).toHaveLength(0)
    session.stop()
  })
})

// ---- Open in Flows (handoff 103 criterion 8; spec 60 §Open in Flows):
// Pipeline offers the action for the product of the selected line, above the
// detail pane; the pane offers it beside each party and product id.

describe('Pipeline: Open in Flows (handoff 103 criterion 8)', () => {
  beforeEach(() => MockEventSource.reset())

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
    expect(session.getState().ui.section).toBe('flows')
    expect(session.getState().flows.focus).toEqual(node)
    expect(screen.getByRole('tab', { name: /Flows$/ })).toHaveAttribute('aria-selected', 'true')
    expect(session.getState().linkNotice).toBeNull()
    expect(screen.queryByTestId('link-notice')).not.toBeInTheDocument()
  }

  /** The group above the detail pane that names the product of the selected line. */
  const selectedLine = () => screen.getByRole('group', { name: 'Pipeline selected line' })
  const selectedNote = () => screen.getByTestId('flow-product-pipeline')
  /** Its one button: `Open in Flows` for that product. */
  const lineAction = () => within(selectedLine()).getByRole('button')

  async function shell(server: MockServer = createServer(), events: [string, Payload][] = PIPELINE_WORLD) {
    const { session, es } = await connect(server)
    render(<App session={session} />)
    const user = userEvent.setup()
    emitAll(es, events, 100)
    await user.keyboard('2')
    await waitFor(() => expect(texts(pipelineList())).toHaveLength(events.length))
    return { server, session, es, user }
  }

  it('offers the product of the selected line above the detail pane, and is blocked while there is none', async () => {
    const { session, user } = await shell()
    // No line selected: the action is there, blocked, and says why.
    expect(selectedNote()).toHaveTextContent(/^No line selected\.$/)
    expect(lineAction()).toHaveTextContent(/^Open in Flows$/)
    expect(lineAction()).toHaveAccessibleName('Open in Flows')
    expect(lineAction()).toHaveAttribute('aria-disabled', 'true')
    expect(lineAction()).not.toBeDisabled()
    expect(lineAction()).toHaveAccessibleDescription('No line selected.')
    // Between the list and the pane, in the page and for Tab.
    const order = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    expect(order(pipelineList(), selectedLine())).toBe(true)
    expect(order(selectedLine(), pane())).toBe(true)
    expect(pane().contains(selectedLine())).toBe(false)

    // An intent: the product the line names.
    await user.click(rowWith(pipelineList(), 'intent[original]'))
    expect(selectedNote()).toHaveTextContent(/^Product of the selected line: p_scheme$/)
    expect(lineAction()).toHaveAccessibleName('Open in Flows: p_scheme')
    expect(lineAction()).not.toHaveAttribute('aria-disabled')
    expect(lineAction()).not.toHaveAttribute('aria-describedby')

    // Another line: the action follows the selection. It is the same button.
    const action = lineAction()
    await user.click(rowWith(pipelineList(), 'intent[routed/rejected]'))
    expect(selectedNote()).toHaveTextContent(/^Product of the selected line: p_card$/)
    expect(lineAction()).toBe(action)
    expect(action).toHaveAccessibleName('Open in Flows: p_card')

    // A line that names no product: blocked again, with the reason.
    await user.click(rowWith(pipelineList(), 'demand T'))
    expect(selectedNote()).toHaveTextContent(/^The selected line names no product\.$/)
    expect(lineAction()).toBe(action)
    expect(action).toHaveAttribute('aria-disabled', 'true')
    expect(action).toHaveAccessibleDescription('The selected line names no product.')
    session.stop()
  })

  it.each(['click', 'keyboard'] as const)('opens Flows on the product of the selected intent (%s)', async (how) => {
    const { server, session, user } = await shell()
    session.setFilter('pipeline', 'kind', 'transaction_intent_event')
    await settle()
    await user.click(rowWith(pipelineList(), 'intent[routed/rejected]'))
    const ui = session.getState().ui
    const arrivals = watchFlows(session)
    if (how === 'click') await user.click(lineAction())
    else {
      // The click left focus on the list: the next stop is the action.
      expect(pipelineList()).toHaveFocus()
      await user.tab()
      expect(lineAction()).toHaveFocus()
      await user.keyboard('{Enter}')
    }
    await settle()
    expectOnFlows(session, arrivals, { kind: 'product', id: 'p_card' })
    // The Pipeline filters and the selected line are kept for the way back.
    expect(session.getState().ui.scope).toEqual(ui.scope)
    expect(session.getState().ui.selected).toEqual(ui.selected)
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    await user.keyboard('2')
    expect(selectedNote()).toHaveTextContent(/^Product of the selected line: p_card$/)
    expect(paneLines()).toContain('  intent_id: to_processor')
    session.stop()
  })

  it('does nothing while blocked, by click and by Enter, and keeps focus', async () => {
    const { session, user } = await shell()
    const before = session.getState().ui
    const arrivals = watchFlows(session)
    await user.click(lineAction())
    expect(lineAction()).toHaveFocus()
    await user.keyboard('{Enter}')
    await user.keyboard(' ')
    await user.click(rowWith(pipelineList(), 'demand T'))
    lineAction().focus()
    await user.keyboard('{Enter}')
    expect(arrivals).toEqual([])
    expect(session.getState().ui.section).toBe('pipeline')
    expect(session.getState().ui.scope).toEqual(before.scope)
    expect(session.getState().linkNotice).toBeNull()
    expect(session.getState().flows.focus).toBeNull()
    session.stop()
  })

  it('keeps the action, and the focus on it, when the selected line leaves the list', async () => {
    const { session, user } = await shell()
    await user.click(rowWith(pipelineList(), 'intent[original]'))
    const action = lineAction()
    action.focus()
    // A filter hides the selected line: it shows as no selection.
    session.setFilter('pipeline', 'kind', 'fee_accrual_event')
    await waitFor(() => expect(selectedNote()).toHaveTextContent(/^No line selected\.$/))
    expect(lineAction()).toBe(action)
    expect(action).toHaveFocus()
    expect(action).toHaveAttribute('aria-disabled', 'true')
    // The stored selection returns with the line.
    session.setFilter('pipeline', 'kind', SCOPE_ALL)
    await waitFor(() => expect(selectedNote()).toHaveTextContent(/^Product of the selected line: p_scheme$/))
    expect(action).toHaveFocus()
    expect(action).not.toHaveAttribute('aria-disabled')
    session.stop()
  })

  it('a product the snapshot does not carry leaves the operator on Pipeline and says so', async () => {
    const { session, user } = await shell(createServer(), [
      ['transaction_intent_event', { ...P_ORIGINAL, product_id: 'p_gone' }],
    ])
    await user.click(rowWith(pipelineList(), 'intent[original]'))
    const before = session.getState().ui
    const arrivals = watchFlows(session)
    await user.click(lineAction())
    expect(arrivals).toEqual([])
    expect(session.getState().ui).toEqual(before)
    expect(session.getState().flows.focus).toBeNull()
    const notice = await screen.findByRole('status', { name: 'Link notice' })
    expect(within(notice).getByTestId('link-notice')).toHaveTextContent(/^p_gone is not in the snapshot: no product has that id\.$/)
    expect(selectedNote()).toHaveTextContent(/^Product of the selected line: p_gone$/)
    expect(paneLines()[0]).toBe('transaction_intent_event')
    // By keyboard the same.
    lineAction().focus()
    await user.keyboard('{Enter}')
    expect(session.getState().ui).toEqual(before)
    session.stop()
  })

  it('a line kept on a Pop id opens the Pop, and one kept on the MAL id opens MAL', async () => {
    const { session, user } = await shell(createServer(), [
      ['invoice_transaction_event', { ...P_INVOICE_SD, product_id: 'MAL_X', invoice_id: 'inv_mal_1' }],
      ['transaction_intent_event', { ...P_ORIGINAL, product_id: 'pop_a' }],
    ])
    await user.click(rowWith(pipelineList(), 'id=inv_mal_1'))
    const arrivals = watchFlows(session)
    await user.click(lineAction())
    expectOnFlows(session, arrivals, { kind: 'mal', id: 'MAL_X' })
    await user.keyboard('2')
    await user.click(rowWith(pipelineList(), 'intent[original]'))
    arrivals.length = 0
    await user.click(lineAction())
    expectOnFlows(session, arrivals, { kind: 'pop', id: 'pop_a' })
    session.stop()
  })

  it('on the default world the product of a held intent opens as the focus', async () => {
    const world = defaultWorld()
    const server = createServer({ snapshot: world.snapshot, records: world.events })
    const { session } = await connect(server)
    render(<App session={session} />)
    const user = userEvent.setup()
    await user.keyboard('2')
    // The window was filled from history: the intents of the captured tick.
    const held = session.getState().logs.pipeline
    const intents = held.filter((line) => line.event === 'transaction_intent_event')
    expect(intents.length).toBeGreaterThan(5)
    const products = Object.values(world.snapshot.vendors ?? {}).flatMap((vendor) => Object.keys(vendor.products ?? {}))
    // One intent of each product the tick's intents name.
    const byProduct = new Map<string, number>()
    for (const line of intents) {
      const product = String(line.data?.product_id)
      if (!byProduct.has(product)) byProduct.set(product, line.id)
    }
    expect(byProduct.size).toBeGreaterThan(2)
    for (const [product, id] of byProduct) {
      expect(products).toContain(product)
      session.select('pipeline', id)
      await waitFor(() => expect(selectedNote()).toHaveTextContent(`Product of the selected line: ${product}`))
      const arrivals = watchFlows(session)
      await user.click(lineAction())
      expectOnFlows(session, arrivals, { kind: 'product', id: product })
      await user.keyboard('2')
    }
    session.stop()
  })

  it('is offered on Pipeline only: the other windowed lists have no selected-line action', async () => {
    const { session, es, user } = await shell()
    emitAll(
      es,
      [
        ['posting_entry_event', { tick_id: 5, posting_id: 'post-1', product_id: 'p_card' }],
        ['value_transfer_event', { tick_id: 5, transfer_id: 'xfer-1', product_id: 'p_card' }],
        ['action_outcome', { tick_id: 5, action_type: 'Transact', pop_id: 'pop_a', vendor_id: 'v_scheme', product_id: 'p_scheme' }],
      ],
      200,
    )
    await user.keyboard('3')
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    await user.click(await waitFor(() => rowWith(screen.getByRole('listbox', { name: 'Books movements' }), 'id=post-1')))
    expect(screen.queryByRole('group', { name: /selected line$/ })).toBeNull()
    await user.keyboard('4')
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    await user.click(await waitFor(() => rowWith(screen.getByRole('listbox', { name: 'Accounts movements' }), 'id=xfer-1')))
    expect(screen.queryByRole('group', { name: /selected line$/ })).toBeNull()
    await user.keyboard('7')
    const list = await screen.findByRole('listbox', { name: 'Log lines' })
    await user.click(within(list).getAllByRole('option')[0])
    expect(screen.queryByRole('group', { name: /selected line$/ })).toBeNull()
    // Logs links nothing, so its pane offers no action either.
    expect(document.querySelector('[data-flow-link]')).toBeNull()
    session.stop()
  })

  // ---- the detail pane

  const paneAction = (field: string) => {
    const action = [...pane().querySelectorAll<HTMLElement>('button[data-flow-link]')].find((el) =>
      (el.closest('[data-flow-action]')!.parentElement!.textContent ?? '').startsWith(`\n  ${field}: `),
    )
    if (!action) throw new Error(`no Open in Flows beside ${field}`)
    return action
  }

  it('the pane offers the action beside each party and product id, after the World link, and none beside an invoice id', async () => {
    const { session, user } = await shell()
    await user.click(rowWith(pipelineList(), 'intent[original]'))
    const fields = [...pane().querySelectorAll<HTMLElement>('[data-flow-action]')].map(
      (el) => /^\n {2}([a-z_]+): /.exec(el.parentElement!.textContent ?? '')?.[1],
    )
    expect(fields).toEqual(['instrument_product_id', 'instrument_vendor_id', 'pop_id', 'product_id'])
    for (const action of pane().querySelectorAll<HTMLElement>('[data-flow-action]')) {
      // The World link, then the action, on the line of the field.
      const idLink = action.previousElementSibling
      expect(idLink).toHaveAttribute('data-link-kind')
      expect(idLink?.tagName).toBe('BUTTON')
      expect(within(action).getByRole('button')).toHaveTextContent(/^Open in Flows$/)
    }
    await user.click(rowWith(pipelineList(), 'id=inv_fee_1'))
    expect(paneLines()).toContain('  invoice_id: inv_fee_1')
    expect(paneAction('creditor_agent_id')).toHaveAccessibleName('Open in Flows: v_scheme')
    session.stop()
  })

  const paneOpens: [field: string, fragment: string, node: FlowNodeRef][] = [
    ['product_id', 'intent[original]', { kind: 'product', id: 'p_scheme' }],
    ['instrument_product_id', 'intent[original]', { kind: 'product', id: 'p_card' }],
    ['instrument_vendor_id', 'intent[original]', { kind: 'vendor', id: 'v_issuer' }],
    ['pop_id', 'intent[original]', { kind: 'pop', id: 'pop_a' }],
    ['debtor_agent_id', 'id=inv_sd_1', { kind: 'pop', id: 'pop_a' }],
    ['creditor_agent_id', 'id=inv_fee_1', { kind: 'vendor', id: 'v_scheme' }],
  ]
  const paneCases = paneOpens.flatMap((open) => (['click', 'keyboard'] as const).map((how) => [...open, how] as const))

  it.each(paneCases)('the action beside %s of the pane (%s) opens Flows on that node (%s)', async (field, fragment, node, how) => {
    const { session, user } = await shell()
    await user.click(rowWith(pipelineList(), fragment))
    const ui = session.getState().ui
    const arrivals = watchFlows(session)
    const action = paneAction(field)
    if (how === 'click') await user.click(action)
    else {
      // The action is the tab stop after its id link; Enter activates it.
      ;(action.closest('[data-flow-action]')!.previousElementSibling as HTMLElement).focus()
      await user.tab()
      expect(action).toHaveFocus()
      await user.keyboard('{Enter}')
    }
    await settle()
    expectOnFlows(session, arrivals, node)
    expect(session.getState().ui.scope).toEqual(ui.scope)
    expect(session.getState().ui.selected).toEqual(ui.selected)
    session.stop()
  })

  it('an id of the pane the snapshot does not carry stays on Pipeline and says which kind of id it was', async () => {
    const { session, user } = await shell(createServer(), [
      ['fee_accrual_event', { tick_id: 5, fee_id: 'fee_x', product_id: 'p_gone', beneficiary_agent_id: 'v_gone', payer_agent_id: 'v_issuer' }],
    ])
    await user.click(rowWith(pipelineList(), 'id=fee_x'))
    const before = session.getState().ui
    const arrivals = watchFlows(session)
    const said: [string, RegExp][] = [
      ['beneficiary_agent_id', /^v_gone is not in the snapshot: no party has that id\.$/],
      ['product_id', /^p_gone is not in the snapshot: no product has that id\.$/],
    ]
    for (const [field, text] of said) {
      await user.click(paneAction(field))
      const notice = await screen.findByRole('status', { name: 'Link notice' })
      await waitFor(() => expect(within(notice).getByTestId('link-notice')).toHaveTextContent(text))
      expect(session.getState().ui).toEqual(before)
      expect(paneLines()[0]).toBe('fee_accrual_event')
    }
    expect(arrivals).toEqual([])
    // The reason is in the Logs list too, as for every link that leads nowhere.
    expect(session.getState().logs.logs.some((line) => line.event === null && line.text.includes('p_gone'))).toBe(true)

    // An action that resolves clears the notice and opens Flows.
    await user.click(paneAction('payer_agent_id'))
    expectOnFlows(session, arrivals, { kind: 'vendor', id: 'v_issuer' })
    session.stop()
  })

  it('the World link beside the action is as before', async () => {
    const { session, user } = await shell()
    await user.click(rowWith(pipelineList(), 'intent[original]'))
    const arrivals = watchFlows(session)
    const idLink = paneAction('instrument_product_id').closest('[data-flow-action]')!.previousElementSibling as HTMLElement
    expect(idLink).toHaveTextContent(/^p_card$/)
    await user.click(idLink)
    expect(session.getState().ui).toMatchObject({
      section: 'world',
      subtab: { world: 'agents' },
      scope: { worldAgent: 'v_issuer', worldProduct: 'p_card' },
    })
    expect(arrivals).toEqual([])
    expect(session.getState().flows.focus).toBeNull()
    session.stop()
  })
})
