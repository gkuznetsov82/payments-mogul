// Flows section (handoff 95 criteria 2–12 and 14; spec 60 §Neighborhood flows
// with Focus and hops, Layers, Tick and missing history, Clicks, Empty and
// offline; spec 52 §Neighborhood flows; spec 62 §Web client tokens, the Flows
// line; ADR-0011). The section is rendered on a session built with the mocked
// fetch and EventSource. The ids below are fixture data of an invented world.
//
// Handoff 96 criterion 9 (spec 60 §Container kinds, the last Links bullet): a
// stock carries the kind words of Accounts / Balances, and a Pop's
// cash-in-hand and bank-claim stocks open their Balances rows.

import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { popCashTarget, popClaimTarget, rowKey } from '../containers'
import { filterKey } from '../filters'
import * as flowsModule from '../flows'
import { SCOPE_ALL } from '../scope'
import { SessionContext } from '../session/context'
import { LINE_CAP } from '../session/session'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, rec, settle } from '../test/harness'
import type { MockServer } from '../test/harness'
import type { ContainerRow, Envelope, HistoryRecord, Payload, PopSnap, ProductSnap, Snapshot } from '../types'
import { Flows } from './Flows'

// The pure functions run as written; the wrappers only count calls, for the
// test of how much one stream notification rebuilds.
vi.mock('../flows', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../flows')>()
  return { ...actual, buildGraph: vi.fn(actual.buildGraph), tickFlows: vi.fn(actual.tickFlows) }
})

const money = (amount: string, currency = 'USD') => ({ amount, currency })

// ---------------------------------------------------------------- the invented world

function product(id: string, label: string, extra: Partial<ProductSnap> = {}): ProductSnap {
  return {
    product_id: id,
    product_label: label,
    product_class: 'GenericProduct',
    accepting_onboard: true,
    accepting_transact: true,
    onboarded_pop_count: 0,
    successful_transact_count: 0,
    successful_transact_amount: money('0.00'),
    disabled_counterparties: [],
    bound_products: [],
    ...extra,
  }
}

/**
 * Five vendors in an order that is not sort order (`v_zeta` is first in the
 * snapshot and last by id), an issuer product that binds a scheme, a rail and
 * a custodian, a channel, a product nothing reaches, two Pops (one banked) and
 * `MAL`.
 *
 * Structural distances from `v_zeta`: hop 0 `v_zeta`, `p_card`; hop 1
 * `p_scheme`, `p_rail`, `p_bank`, `pop_a`, `pop_b`; hop 2 `v_alpha`, `v_mid`,
 * `p_shop`, `MAL_X`; hop 3 `v_acq`. `v_lone` and `p_lone` are never reached.
 */
function vendors(): Snapshot['vendors'] {
  return {
    v_zeta: {
      vendor_id: 'v_zeta',
      vendor_label: 'Zeta Issuer',
      operational: true,
      products: {
        p_card: product('p_card', 'Card One', {
          product_class: 'RetailPayment-Card-Prepaid',
          held_amount: money('265.50'),
          bound_products: [
            { role: 'correspondent_product', product_id: 'p_bank' },
            { role: 'funding_rail_product', product_id: 'p_rail' },
            { role: 'scheme_product', product_id: 'p_scheme' },
          ],
        }),
      },
    },
    v_alpha: {
      vendor_id: 'v_alpha',
      vendor_label: 'Alpha Network',
      operational: true,
      products: { p_scheme: product('p_scheme', 'Scheme One'), p_rail: product('p_rail', 'Rail One') },
    },
    v_mid: {
      vendor_id: 'v_mid',
      vendor_label: 'Mid Bank',
      operational: true,
      products: {
        p_bank: product('p_bank', 'Bank One', {
          product_class: 'CustodianProduct',
          bound_products: [{ role: 'funding_rail_product', product_id: 'p_rail' }],
        }),
      },
    },
    v_acq: {
      vendor_id: 'v_acq',
      vendor_label: 'Acquirer One',
      operational: true,
      products: {
        p_shop: product('p_shop', 'Shop Channel', {
          product_class: 'SinkChannelProduct',
          message_pattern: 'single_message',
          bound_products: [{ role: 'scheme_product', product_id: 'p_scheme' }],
        }),
      },
    },
    v_lone: {
      vendor_id: 'v_lone',
      vendor_label: 'Lone Vendor',
      operational: true,
      products: { p_lone: product('p_lone', 'Lone Product') },
    },
  }
}

function pops(): Record<string, PopSnap> {
  return {
    pop_a: {
      pop_id: 'pop_a',
      pop_label: 'Pop A',
      pop_count: 1000,
      own_funds: money('50000.00'),
      cash_in_hand: money('1200.00'),
      bank_claim: money('48800.00'),
      custodian_product_id: 'p_bank',
      wallet_funds_total: money('59000.00'),
      mal_wallet_share: 0.8475,
      product_links: [
        {
          vendor_id: 'v_zeta',
          product_id: 'p_card',
          known: true,
          onboarded_count: 420,
          active_count: 400,
          dormant_count: 20,
          instrument_balance: money('9000.00'),
          available_balance: money('8734.50'),
          held_amount: money('265.50'),
          wallet_share: 0.1525,
        },
      ],
      channel_links: [{ vendor_id: 'v_acq', product_id: 'p_shop', spend_share: 1 }],
    },
    pop_b: {
      pop_id: 'pop_b',
      pop_label: 'Pop B',
      pop_count: 90,
      own_funds: money('310.25'),
      cash_in_hand: money('310.25'),
      bank_claim: money('0.00'),
      custodian_product_id: null,
      wallet_funds_total: money('460.25'),
      mal_wallet_share: 0.674,
      product_links: [
        {
          vendor_id: 'v_zeta',
          product_id: 'p_card',
          known: true,
          onboarded_count: 77,
          active_count: 70,
          dormant_count: 7,
          instrument_balance: money('150.00'),
          available_balance: money('150.00'),
          held_amount: money('0.00'),
          wallet_share: 0.326,
        },
      ],
      channel_links: [],
    },
  }
}

/** Container rows in snapshot order; a stock's `data-stock` is `container<index>`. */
function containers(): ContainerRow[] {
  const row = (productId: string, ref: string, balance: number, extra: Partial<ContainerRow> = {}): ContainerRow => ({
    product_id: productId,
    container_ref: ref,
    path: `[${ref}][${productId}]`,
    currency: 'USD',
    current_balance: balance,
    movement_net: money('0.00'),
    movement_count: 0,
    ...extra,
  })
  return [
    /* 0 */ row('p_card', 'customer_funds', 9000, { pop_id: 'pop_a', holder_id: 'pop_a' }),
    /* 1 */ row('p_card', 'customer_funds', 150, { pop_id: 'pop_b', holder_id: 'pop_b' }),
    /* 2 */ row('p_card', 'own_funds', 15100.25),
    /* 3 */ row('p_bank', 'deposits', 4321.5, { holder_id: 'p_card', claim_ref: 'settlement' }),
    /* 4 */ row('p_bank', 'deposits', 48800, { holder_id: 'pop_a', claim_ref: 'main' }),
    /* 5 */ row('p_bank', 'vault', 99000),
    /* 6 */ row('p_scheme', 'scheme_vault', 777),
    /* 7 */ row('p_rail', 'rail_vault', 0),
    // The built-in containers of a Pop and of MAL are carried as products of their own.
    /* 8 */ row('pop_a', 'pop_cash', 1200),
    /* 9 */ row('MAL_X', 'mal_sink_container', 14000),
  ]
}

const LAST_SEQ = 60

function world(overrides: Partial<Snapshot> = {}): Snapshot {
  return makeSnapshot({
    vendors: vendors(),
    pops: pops(),
    containers: containers(),
    ledgers: [],
    obligations: [],
    last_event_seq: LAST_SEQ,
    ...overrides,
  })
}

// ---------------------------------------------------------------- the events of ticks 4 and 5

interface End {
  product?: string | null
  holder?: string | null
}

function transfer(tick: number, id: string, from: End, to: End, amount: unknown, extra: Payload = {}): Payload {
  return {
    tick_id: tick,
    transfer_id: id,
    product_id: from.product ?? to.product ?? null,
    source_product_id: from.product ?? null,
    source_holder_id: from.holder ?? null,
    source_container_path: from.product ? `[C][${from.product}]` : null,
    destination_product_id: to.product ?? null,
    destination_holder_id: to.holder ?? null,
    destination_container_path: to.product ? `[C][${to.product}]` : null,
    amount,
    status: 'executed',
    ...extra,
  }
}

function resolution(tick: number, invoiceId: string, finalStatus: string, amount: unknown, ends: Payload): Payload {
  return { tick_id: tick, invoice_id: invoiceId, invoice_category: 'fee', mode: 'autopay', final_status: finalStatus, settled_amount: amount, ...ends }
}

function intent(tick: number, status: string, from: string, to: string, intentId: string, amount: unknown): Payload {
  return { tick_id: tick, status, product_id: from, destination_product_id: to, intent_id: intentId, amount }
}

function outcome(tick: number, kind: string, popId: string, amount: unknown): Payload {
  return { tick_id: tick, action_type: 'Transact', intent_kind: kind, pop_id: popId, successful_total_amount: amount }
}

const CARD_TO_SCHEME = { payer_product_id: 'p_card', beneficiary_product_id: 'p_scheme', debtor_agent_id: 'v_zeta', creditor_agent_id: 'v_alpha' }

/** What GET /history/events holds: tick 4 (never drawn) and tick 5. */
function tickRecords(): HistoryRecord[] {
  let seq = 0
  const of = (tick: number, event: string, data: Payload): HistoryRecord => rec(++seq, tick, event, data)
  return [
    // ---- tick 4: held, and not the snapshot's tick
    of(4, 'value_transfer_event', transfer(4, 'xfer_old', { product: 'pop_a' }, { product: 'p_rail' }, money('5000.00'))),
    of(4, 'settlement_resolution_event', resolution(4, 'inv_old', 'paid', money('1000.00'), CARD_TO_SCHEME)),
    of(4, 'transaction_intent_event', intent(4, 'executed', 'p_scheme', 'p_card', 'Spend-Authorization', money('600.00'))),
    of(4, 'action_outcome', outcome(4, 'Absorb', 'pop_a', money('9999.00'))),
    // ---- tick 5, money. A product id that equals a Pop id is that Pop.
    of(5, 'value_transfer_event', transfer(5, 'xfer_1', { product: 'pop_a' }, { product: 'p_rail' }, money('100.00'))),
    of(5, 'value_transfer_event', transfer(5, 'xfer_2', { product: 'pop_a' }, { product: 'p_rail' }, money('50.25'), { status: 'pending' })),
    // The other direction between the same two nodes.
    of(5, 'value_transfer_event', transfer(5, 'xfer_3', { product: 'p_rail' }, { product: 'pop_a' }, money('20.00'))),
    // A holder end: the Pop's claim at the bank pays the rail.
    of(5, 'value_transfer_event', transfer(5, 'xfer_4', { product: 'p_bank', holder: 'pop_a' }, { product: 'p_rail' }, money('30.00'))),
    // Its backing cash names one side only: the other end is null.
    of(5, 'value_transfer_event', transfer(5, 'xfer_4_cash', { product: 'p_bank' }, {}, money('30.00'), { backing_of_transfer_id: 'xfer_4' })),
    // A backing-cash movement with both ends counts like any transfer.
    of(5, 'value_transfer_event', transfer(5, 'xfer_5_cash', { product: 'p_bank' }, { product: 'p_card' }, money('75.00'), { backing_of_transfer_id: 'xfer_5' })),
    // Both ends are holder rows: the issuer's claim to the Pop's customer-funds row.
    of(5, 'value_transfer_event', transfer(5, 'xfer_5', { product: 'p_bank', holder: 'p_card' }, { product: 'p_card', holder: 'pop_a' }, money('75.00'))),
    of(5, 'value_transfer_event', transfer(5, 'xfer_failed', { product: 'pop_a' }, { product: 'p_rail' }, money('999.00'), { status: 'failed', reason_code: 'insufficient_funds' })),
    // Two ends that are one node join nothing.
    of(5, 'value_transfer_event', transfer(5, 'xfer_same', { product: 'p_card' }, { product: 'p_card' }, money('11.00'))),
    // A product id that equals `mal_id` is MAL.
    of(5, 'value_transfer_event', transfer(5, 'xfer_mal', { product: 'pop_b' }, { product: 'MAL_X' }, money('40.00'))),
    // Another currency between the same two ends is a sum of its own.
    of(5, 'value_transfer_event', transfer(5, 'xfer_eur', { product: 'pop_a' }, { product: 'p_rail' }, money('7.00', 'EUR'))),
    // Two rings apart once the hop count reaches the channel.
    of(5, 'value_transfer_event', transfer(5, 'xfer_far', { product: 'p_card' }, { product: 'p_shop' }, money('5.00'))),
    // ---- tick 5, settlement
    of(5, 'settlement_resolution_event', resolution(5, 'inv_1', 'paid', money('42.10'), CARD_TO_SCHEME)),
    of(5, 'settlement_resolution_event', resolution(5, 'inv_2', 'paid', money('7.90'), CARD_TO_SCHEME)),
    of(5, 'settlement_resolution_event', resolution(5, 'inv_3', 'failed', money('333.00'), CARD_TO_SCHEME)),
    // No payer product: the debtor agent is the end, here a Pop.
    of(5, 'settlement_resolution_event', resolution(5, 'inv_4', 'paid', money('100.00'), { beneficiary_product_id: 'p_rail', debtor_agent_id: 'pop_a', creditor_agent_id: 'v_alpha' })),
    // ---- tick 5, messages
    of(5, 'transaction_intent_event', intent(5, 'executed', 'p_scheme', 'p_card', 'Spend-Authorization', money('12.00'))),
    of(5, 'transaction_intent_event', intent(5, 'executed', 'p_scheme', 'p_card', 'Spend-Authorization', money('8.00'))),
    of(5, 'transaction_intent_event', intent(5, 'rejected', 'p_scheme', 'p_card', 'Spend-Authorization', money('500.00'))),
    of(5, 'transaction_intent_event', intent(5, 'pending', 'p_bank', 'p_rail', 'Load-Funding', money('30.00'))),
    // ---- tick 5, absorption
    of(5, 'action_outcome', outcome(5, 'Absorb', 'pop_a', money('300.00'))),
    of(5, 'action_outcome', outcome(5, 'Absorb', 'pop_a', money('25.50'))),
    of(5, 'action_outcome', outcome(5, 'Absorb', 'pop_b', money('40.00'))),
    of(5, 'action_outcome', outcome(5, 'Spend', 'pop_a', money('77.00'))),
  ]
}

// ---------------------------------------------------------------- mounting

interface MountOptions {
  snapshot?: Snapshot
  records?: HistoryRecord[]
  /** Change the server before the session connects. */
  prepare?: (server: MockServer) => void
}

async function serve(options: MountOptions) {
  const server = createServer({ snapshot: options.snapshot ?? world(), records: options.records ?? tickRecords() })
  options.prepare?.(server)
  const { session, es } = await connect(server)
  return { server, session, es }
}

/** The section alone, on a connected and joined session. */
async function mount(options: MountOptions = {}) {
  const { server, session, es } = await serve(options)
  render(
    <SessionContext.Provider value={session}>
      <Flows />
    </SessionContext.Provider>,
  )
  await act(async () => {
    await settle()
  })
  return { server, session, es, user: userEvent.setup() }
}

/** The whole page with Flows open, for a click that lands in another section. */
async function mountApp(options: MountOptions = {}) {
  const { server, session, es } = await serve(options)
  render(<App session={session} />)
  const user = userEvent.setup()
  await user.click(screen.getByRole('tab', { name: /Flows$/ }))
  await act(async () => {
    await settle()
  })
  return { server, session, es, user }
}

async function emit(es: MockEventSource, ...envelopes: Envelope[]) {
  await act(async () => {
    for (const envelope of envelopes) es.emit(envelope)
    await settle()
  })
}

// ---------------------------------------------------------------- reading the diagram

const HOP_0 = ['vendor:v_zeta', 'product:p_card']
const HOP_1 = [...HOP_0, 'product:p_scheme', 'product:p_rail', 'product:p_bank', 'pop:pop_a', 'pop:pop_b']
const HOP_2 = [...HOP_1, 'vendor:v_alpha', 'vendor:v_mid', 'product:p_shop', 'mal:MAL_X']
const HOP_3 = [...HOP_2, 'vendor:v_acq']

const sorted = (values: readonly string[]) => [...values].sort()
const nodes = () => [...document.querySelectorAll<HTMLElement>('[data-node]')]
const nodeKeys = () => sorted(nodes().map((el) => el.dataset.node ?? ''))
function nodeEl(key: string): HTMLElement {
  const el = nodes().find((candidate) => candidate.dataset.node === key)
  if (!el) throw new Error(`node ${key} is not shown`)
  return el
}
const head = (key: string) => nodeEl(key).querySelector<HTMLButtonElement>('button.flow-node-head')!
const focusedNodes = () => nodes().filter((el) => el.hasAttribute('data-focus')).map((el) => el.dataset.node)
const pressedHeads = () =>
  nodes()
    .filter((el) => el.querySelector('button.flow-node-head')?.getAttribute('aria-pressed') === 'true')
    .map((el) => el.dataset.node)
const focusText = () => screen.getByTestId('flows-focus').textContent
const hopCount = () => screen.getByTestId('flows-hops').textContent
const hopGroup = () => screen.getByRole('group', { name: 'Hops' })
const decrease = () => within(hopGroup()).getByRole('button', { name: 'Decrease hops' })
const increase = () => within(hopGroup()).getByRole('button', { name: 'Increase hops' })
const layerButton = (name: string) => within(screen.getByRole('group', { name: 'Layers' })).getByRole('button', { name })
const layersPressed = () =>
  ['Money', 'Settlement', 'Population', 'Messages'].filter((name) => layerButton(name).getAttribute('aria-pressed') === 'true')

/** `label | figure` of every stock listed on one node, in order. */
const stocksOf = (key: string) =>
  [...nodeEl(key).querySelectorAll<HTMLElement>('[data-stock]')].map(
    (el) => `${el.querySelector('.flow-stock-label')?.textContent} | ${el.querySelector('.flow-stock-amount')?.textContent}`,
  )
const stock = (key: string, stockKey: string) => nodeEl(key).querySelector<HTMLButtonElement>(`button[data-stock="${stockKey}"]`)!
const allStocks = () => [...document.querySelectorAll('[data-stock]')]

const flowButtons = (layer?: string) =>
  [...document.querySelectorAll<HTMLButtonElement>('button[data-flow]')].filter((el) => layer === undefined || el.dataset.flow === layer)
/** The spoken names of the flows drawn, sorted. */
const flowNames = (layer?: string) => sorted(flowButtons(layer).map((el) => el.getAttribute('aria-label') ?? ''))
const flow = (name: string) => screen.getByRole('button', { name })
/** The lines of one entry of a label box, in order. */
const linesOf = (item: Element) => [...item.querySelectorAll('.flow-line')].map((el) => el.textContent ?? '')
/** Every line of every Population figure drawn, sorted. */
const populationLines = () => sorted([...document.querySelectorAll('span[data-flow="population"]')].flatMap(linesOf))
/** The Population figure of one label box. */
const populationItem = (box: HTMLElement | null) => {
  const item = box?.querySelector<HTMLElement>('span[data-flow="population"]')
  if (!item) throw new Error('the label box lists no Population figure')
  return item
}
/** The label box of one pair of nodes, whichever end the layout put first. */
const labelOf = (x: string, y: string) =>
  document.querySelector<HTMLElement>(`[data-edge-label="${x}|${y}"]`) ?? document.querySelector<HTMLElement>(`[data-edge-label="${y}|${x}"]`)
const edgeRanks = () => [...document.querySelectorAll('path[data-edge]')].map((el) => el.getAttribute('data-edge'))

const region = () => screen.getByRole('region', { name: 'Neighborhood diagram' })
/** What the section passes when it brings an element into view. */
const NEAREST = { block: 'nearest', inline: 'nearest' }
/** jsdom has no layout: the calls are recorded, with the element each was made on. */
const stubScroll = () => vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {})

const name = {
  popToRailUsd: 'Money flow of tick 5 from Pop A (pop_a) to Rail One (p_rail): 180.25 USD (3 transfers)',
  popToRailEur: 'Money flow of tick 5 from Pop A (pop_a) to Rail One (p_rail): 7.00 EUR (1 transfer)',
  railToPop: 'Money flow of tick 5 from Rail One (p_rail) to Pop A (pop_a): 20.00 USD (1 transfer)',
  bankToCard: 'Money flow of tick 5 from Bank One (p_bank) to Card One (p_card): 75.00 USD (1 transfer)',
  cardToPop: 'Money flow of tick 5 from Card One (p_card) to Pop A (pop_a): 75.00 USD (1 transfer)',
  popToMal: 'Money flow of tick 5 from Pop B (pop_b) to Market At Large (MAL_X): 40.00 USD (1 transfer)',
  cardToShop: 'Money flow of tick 5 from Card One (p_card) to Shop Channel (p_shop): 5.00 USD (1 transfer)',
  settledCardToScheme: 'Settlement flow of tick 5 from Card One (p_card) to Scheme One (p_scheme): 50.00 USD (2 payments)',
  settledPopToRail: 'Settlement flow of tick 5 from Pop A (pop_a) to Rail One (p_rail): 100.00 USD (1 payment)',
  messageSchemeToCard: 'Message flow of tick 5 from Scheme One (p_scheme) to Card One (p_card): Spend-Authorization 20.00 USD (2 intents)',
  messageBankToRail: 'Message flow of tick 5 from Bank One (p_bank) to Rail One (p_rail): Load-Funding 30.00 USD (1 intent)',
}
const MONEY_HOP_1 = sorted([name.popToRailUsd, name.popToRailEur, name.railToPop, name.bankToCard, name.cardToPop])
const SETTLEMENT_HOP_1 = sorted([name.settledCardToScheme, name.settledPopToRail])

beforeEach(() => MockEventSource.reset())

// ---------------------------------------------------------------- criterion 2

describe('Flows: first focus and hop count (handoff 95 criterion 2)', () => {
  it('focuses the first vendor in snapshot order, not the first in sort order, at one hop', async () => {
    const { session } = await mount()
    // `v_zeta` is the first key of `vendors`; `v_acq` and `v_alpha` sort before it.
    expect(focusText()).toBe('Focus vendor · Zeta Issuer (v_zeta)')
    expect(focusedNodes()).toEqual(['vendor:v_zeta'])
    expect(pressedHeads()).toEqual(['vendor:v_zeta'])
    expect(hopCount()).toBe('1')
    expect(session.getState().flows).toEqual({
      focus: null,
      hops: 1,
      layers: { money: true, settlement: true, population: false, messages: false },
    })
    session.stop()
  })

  it('follows the snapshot order of another world', async () => {
    const all = vendors()!
    const { session } = await mount({ snapshot: world({ vendors: { v_mid: all.v_mid, v_alpha: all.v_alpha, v_zeta: all.v_zeta } }) })
    expect(focusText()).toBe('Focus vendor · Mid Bank (v_mid)')
    expect(nodeKeys()).toEqual(sorted(['vendor:v_mid', 'product:p_bank', 'product:p_card', 'product:p_rail', 'pop:pop_a']))
    session.stop()
  })
})

// ---------------------------------------------------------------- criterion 3

describe('Flows: the hop control (handoff 95 criterion 3)', () => {
  it('is labelled Hops, shows the integer and has a decrease and an increase control', async () => {
    const { session } = await mount()
    const group = hopGroup()
    expect(within(group).getByText('Hops')).toBeInTheDocument()
    expect(within(group).getByRole('status', { name: 'Hop count' })).toHaveTextContent(/^1$/)
    expect(within(group).getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual(['Decrease hops', 'Increase hops'])
    // The same border and text as the other web controls (spec 62).
    for (const button of [decrease(), increase(), layerButton('Money')]) expect(button).toHaveClass('btn')
    session.stop()
  })

  it('accepts 0 through 8: each press redraws at once, keeps the focus and makes no request', async () => {
    const { server, session, user } = await mount()
    const requests = server.calls.length
    const seen: string[] = []
    await user.click(decrease())
    seen.push(hopCount() ?? '')
    for (let i = 0; i < 8; i++) {
      await user.click(increase())
      seen.push(hopCount() ?? '')
      expect(focusText()).toBe('Focus vendor · Zeta Issuer (v_zeta)')
      expect(session.getState().flows.hops).toBe(i + 1)
    }
    expect(seen).toEqual(['0', '1', '2', '3', '4', '5', '6', '7', '8'])
    // The change is client state: not a command, and nothing is asked of the server.
    expect(server.calls.length).toBe(requests)
    expect(session.getState().flows.focus).toBeNull()
    session.stop()
  })

  it('stops at 0 and at 8: the control at the bound is aria-disabled and a press changes nothing', async () => {
    const { server, session, user } = await mount()
    const requests = server.calls.length
    expect(decrease()).toHaveAttribute('aria-disabled', 'false')
    expect(increase()).toHaveAttribute('aria-disabled', 'false')
    await user.click(decrease())
    expect(hopCount()).toBe('0')
    expect(decrease()).toHaveAttribute('aria-disabled', 'true')
    expect(increase()).toHaveAttribute('aria-disabled', 'false')
    const before = session.getState()
    await user.click(decrease())
    await user.click(decrease())
    expect(hopCount()).toBe('0')
    expect(nodeKeys()).toEqual(sorted(HOP_0))
    // Nothing changed, so nothing was told to the page either.
    expect(session.getState()).toBe(before)

    for (let i = 0; i < 8; i++) await user.click(increase())
    expect(hopCount()).toBe('8')
    expect(increase()).toHaveAttribute('aria-disabled', 'true')
    expect(decrease()).toHaveAttribute('aria-disabled', 'false')
    const atMax = session.getState()
    await user.click(increase())
    expect(hopCount()).toBe('8')
    expect(session.getState()).toBe(atMax)
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('keeps keyboard focus on a control that reaches its bound', async () => {
    const { session, user } = await mount()
    // The first Tab stop of the section is the decrease control.
    await user.tab()
    expect(decrease()).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(hopCount()).toBe('0')
    // Not the native `disabled`: the button is still there for the keyboard.
    expect(decrease()).not.toBeDisabled()
    expect(decrease()).toHaveFocus()
    await user.keyboard(' ')
    expect(hopCount()).toBe('0')
    await user.tab()
    expect(increase()).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(hopCount()).toBe('1')
    expect(increase()).toHaveFocus()
    session.stop()
  })

  it.each(['paused', 'running'])('works while the run is %s', async (mode) => {
    const { server, session, user } = await mount({ snapshot: world({ run_mode: mode, engine_state: mode }) })
    expect(session.getState().runMode).toBe(mode)
    const requests = server.calls.length
    await user.click(increase())
    expect(hopCount()).toBe('2')
    expect(nodeKeys()).toEqual(sorted(HOP_2))
    await user.click(decrease())
    await user.click(decrease())
    expect(hopCount()).toBe('0')
    expect(nodeKeys()).toEqual(sorted(HOP_0))
    // It does not pause, resume or reload anything.
    expect(session.getState().runMode).toBe(mode)
    expect(server.calls.length).toBe(requests)
    session.stop()
  })
})

// ---------------------------------------------------------------- criteria 4, 5, 6

describe('Flows: the neighborhood at each hop count (handoff 95 criteria 4–6)', () => {
  it('hop 0 on a vendor shows that vendor and its products, and no other node', async () => {
    const { session, user } = await mount()
    await user.click(decrease())
    expect(nodeKeys()).toEqual(sorted(HOP_0))
    expect(nodes().map((el) => el.dataset.distance)).toEqual(['0', '0'])
    expect(screen.getByTestId('flows-shown')).toHaveTextContent('2 of 14 nodes within 0 hops.')
    // Only the structural edge between the two is drawn.
    expect(edgeRanks()).toEqual(['structure'])
    session.stop()
  })

  it('hop 1 adds every node one structural edge away, bound products and holding Pops included', async () => {
    const { session } = await mount()
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    // The three products `bound_products` of the instrument names.
    for (const bound of ['product:p_bank', 'product:p_rail', 'product:p_scheme']) expect(nodeEl(bound).dataset.distance).toBe('1')
    // The Pops that hold the instrument.
    expect(nodeEl('pop:pop_a').dataset.distance).toBe('1')
    expect(nodeEl('pop:pop_b').dataset.distance).toBe('1')
    expect(nodeEl('vendor:v_zeta').dataset.distance).toBe('0')
    expect(nodeEl('product:p_card').dataset.distance).toBe('0')
    expect(screen.getByTestId('flows-shown')).toHaveTextContent('7 of 14 nodes within 1 hop.')
    // Each node says what it is, with the label and the id of the snapshot.
    expect(within(nodeEl('product:p_bank')).getByRole('button', { name: 'product Bank One (p_bank)' })).toBe(head('product:p_bank'))
    expect(head('pop:pop_a')).toHaveTextContent('pop Pop A')
    expect(head('pop:pop_a')).toHaveTextContent('pop_a')
    session.stop()
  })

  it('raising adds the next ring, lowering removes what the count no longer reaches', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    expect(nodeKeys()).toEqual(sorted(HOP_2))
    await user.click(increase())
    expect(nodeKeys()).toEqual(sorted(HOP_3))
    expect(nodeEl('vendor:v_acq').dataset.distance).toBe('3')
    await user.click(decrease())
    expect(nodeKeys()).toEqual(sorted(HOP_2))
    await user.click(decrease())
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    await user.click(decrease())
    expect(nodeKeys()).toEqual(sorted(HOP_0))
    session.stop()
  })

  it('says the neighborhood is complete once a higher count adds nothing, and not before', async () => {
    const { session, user } = await mount()
    await user.click(decrease())
    for (const hops of [0, 1, 2]) {
      expect(hopCount()).toBe(String(hops))
      expect(screen.queryByTestId('flows-complete')).toBeNull()
      await user.click(increase())
    }
    // Three hops reach everything the focus reaches at all.
    expect(hopCount()).toBe('3')
    expect(screen.getByTestId('flows-complete')).toHaveTextContent('The neighborhood is complete')
    expect(screen.getByTestId('flows-shown')).toHaveTextContent('12 of 14 nodes within 3 hops.')
    for (let hops = 4; hops <= 8; hops++) {
      await user.click(increase())
      expect(hopCount()).toBe(String(hops))
      // A count above the reach adds nothing; the unreached vendor stays out.
      expect(nodeKeys()).toEqual(sorted(HOP_3))
      expect(screen.getByTestId('flows-complete')).toBeInTheDocument()
    }
    await user.click(decrease())
    for (let hops = 7; hops > 2; hops--) await user.click(decrease())
    expect(hopCount()).toBe('2')
    expect(screen.queryByTestId('flows-complete')).toBeNull()
    session.stop()
  })
})

// ---------------------------------------------------------------- criterion 7

describe('Flows: refocus (handoff 95 criterion 7)', () => {
  it('clicking a shown node makes it the focus and redraws at the current hop count, with no request', async () => {
    const { server, session, user } = await mount()
    const requests = server.calls.length
    await user.click(head('product:p_rail'))
    expect(focusText()).toBe('Focus product · Rail One (p_rail)')
    expect(focusedNodes()).toEqual(['product:p_rail'])
    expect(pressedHeads()).toEqual(['product:p_rail'])
    expect(head('vendor:v_alpha')).toHaveAttribute('aria-pressed', 'false')
    expect(hopCount()).toBe('1')
    // One structural edge from the rail: its vendor and the two products that bind it.
    expect(nodeKeys()).toEqual(sorted(['product:p_rail', 'vendor:v_alpha', 'product:p_card', 'product:p_bank']))
    expect(session.getState().flows).toMatchObject({ focus: { kind: 'product', id: 'p_rail' }, hops: 1 })
    // The flows are those between the nodes now shown: the Pop left, so its
    // claim at the bank is the bank's end.
    expect(flowNames('money')).toEqual(
      sorted([
        'Money flow of tick 5 from Bank One (p_bank) to Rail One (p_rail): 30.00 USD (1 transfer)',
        name.bankToCard,
      ]),
    )
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('keeps the hop count the operator set, and a focus that is not a vendor has only itself at hop 0', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    await user.click(head('pop:pop_b'))
    expect(hopCount()).toBe('2')
    expect(focusText()).toBe('Focus pop · Pop B (pop_b)')
    // pop_b: its instrument and MAL, then what those two touch.
    expect(nodeKeys()).toEqual(
      sorted(['pop:pop_b', 'product:p_card', 'mal:MAL_X', 'vendor:v_zeta', 'product:p_bank', 'product:p_rail', 'product:p_scheme', 'pop:pop_a']),
    )
    await user.click(decrease())
    await user.click(decrease())
    expect(nodeKeys()).toEqual(['pop:pop_b'])
    // MAL is a node like the others.
    await user.click(increase())
    await user.click(head('mal:MAL_X'))
    expect(focusText()).toBe('Focus MAL · Market At Large (MAL_X)')
    expect(nodeKeys()).toEqual(sorted(['mal:MAL_X', 'pop:pop_a', 'pop:pop_b']))
    session.stop()
  })

  it('works from the keyboard, and focus stays on the node header after the redraw', async () => {
    const { server, session, user } = await mount()
    const requests = server.calls.length
    act(() => screen.getByRole('region', { name: 'Neighborhood diagram' }).focus())
    // The first node of the diagram, then the next one: a vendor lists no stock.
    await user.tab()
    expect(head('vendor:v_zeta')).toHaveFocus()
    await user.tab()
    expect(head('product:p_card')).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(focusText()).toBe('Focus product · Card One (p_card)')
    expect(pressedHeads()).toEqual(['product:p_card'])
    expect(head('product:p_card')).toHaveFocus()
    // Space too, on a node that moves to another column.
    act(() => head('pop:pop_a').focus())
    await user.keyboard(' ')
    expect(focusText()).toBe('Focus pop · Pop A (pop_a)')
    expect(nodeEl('pop:pop_a').dataset.distance).toBe('0')
    expect(head('pop:pop_a')).toHaveFocus()
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('pressing the focus again changes nothing', async () => {
    const { session, user } = await mount()
    await user.click(head('product:p_card'))
    const before = session.getState()
    await user.click(head('product:p_card'))
    expect(session.getState()).toBe(before)
    expect(focusText()).toBe('Focus product · Card One (p_card)')
    session.stop()
  })

  it('brings the new focus node into view once; a new tick, another hop count and a layer toggle leave the scroll alone', async () => {
    const scroll = stubScroll()
    const { session, es, user } = await mount()
    await user.click(increase())
    // The first render and a hop change do not scroll.
    expect(scroll).not.toHaveBeenCalled()
    // A node two columns to the right of the focus.
    expect(nodeEl('mal:MAL_X').dataset.distance).toBe('2')
    await user.click(head('mal:MAL_X'))
    expect(focusedNodes()).toEqual(['mal:MAL_X'])
    expect(nodeEl('mal:MAL_X').dataset.distance).toBe('0')
    // The node that now carries data-focus, not the header the mouse pressed.
    expect(scroll).toHaveBeenCalledTimes(1)
    expect(scroll.mock.contexts[0]).toBe(nodeEl('mal:MAL_X'))
    expect(scroll).toHaveBeenLastCalledWith(NEAREST)
    expect(head('mal:MAL_X')).toHaveFocus()

    // Pressing the focus again is no refocus.
    await user.click(head('mal:MAL_X'))
    // A new tick.
    await emit(es, { event: 'state_snapshot', seq: LAST_SEQ + 1, data: world({ tick_id: 6, simulation_date: '2030-03-07', last_event_seq: LAST_SEQ }) })
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('tick 6')
    // Another hop count, down and up.
    await user.click(decrease())
    await user.click(increase())
    await user.click(increase())
    expect(hopCount()).toBe('3')
    // Every layer, off and on.
    for (const layer of ['Money', 'Settlement', 'Population', 'Messages', 'Money', 'Settlement', 'Population', 'Messages']) {
      await user.click(layerButton(layer))
    }
    expect(focusedNodes()).toEqual(['mal:MAL_X'])
    expect(scroll).toHaveBeenCalledTimes(1)

    // The next refocus scrolls again, to that node.
    await user.click(head('pop:pop_b'))
    expect(scroll).toHaveBeenCalledTimes(2)
    expect(scroll.mock.contexts[1]).toBe(nodeEl('pop:pop_b'))
    expect(scroll).toHaveBeenLastCalledWith(NEAREST)
    session.stop()
  })
})

// ---------------------------------------------------------------- criterion 8

describe('Flows: layers (handoff 95 criterion 8)', () => {
  it('starts with Money and Settlement on, Population and Messages off', async () => {
    const { session } = await mount()
    expect(layersPressed()).toEqual(['Money', 'Settlement'])
    expect(flowNames('money')).toEqual(MONEY_HOP_1)
    expect(flowNames('settlement')).toEqual(SETTLEMENT_HOP_1)
    expect(flowNames('messages')).toEqual([])
    expect(populationLines()).toEqual([])
    expect(allStocks().length).toBeGreaterThan(0)
    session.stop()
  })

  it('each toggle redraws at once and keeps the focus and the hop count, with no request', async () => {
    const { server, session, user } = await mount()
    await user.click(increase())
    await user.click(head('product:p_card'))
    const requests = server.calls.length
    const shown = nodeKeys()
    for (const layer of ['Money', 'Settlement', 'Population', 'Messages', 'Money', 'Settlement', 'Population', 'Messages']) {
      const was = layerButton(layer).getAttribute('aria-pressed')
      await user.click(layerButton(layer))
      expect(layerButton(layer)).toHaveAttribute('aria-pressed', was === 'true' ? 'false' : 'true')
      expect(focusText()).toBe('Focus product · Card One (p_card)')
      expect(hopCount()).toBe('2')
      expect(nodeKeys()).toEqual(shown)
    }
    expect(layersPressed()).toEqual(['Money', 'Settlement'])
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('with Money off no stock and no money flow is listed; the other layers stay', async () => {
    const { session, user } = await mount()
    await user.click(layerButton('Money'))
    expect(allStocks()).toEqual([])
    expect(flowNames('money')).toEqual([])
    expect(flowNames('settlement')).toEqual(SETTLEMENT_HOP_1)
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    await user.click(layerButton('Money'))
    expect(flowNames('money')).toEqual(MONEY_HOP_1)
    expect(stocksOf('pop:pop_a')).toHaveLength(4)
    session.stop()
  })

  it('with Settlement off no settlement flow is listed', async () => {
    const { session, user } = await mount()
    await user.click(layerButton('Settlement'))
    expect(flowNames('settlement')).toEqual([])
    expect(flowNames('money')).toEqual(MONEY_HOP_1)
    session.stop()
  })

  it('Population shows the counts of a Pop–instrument link and the absorbed amount of the tick on a Pop–MAL edge', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    expect(populationLines()).toEqual([])
    await user.click(layerButton('Population'))
    expect(populationLines()).toEqual(
      sorted(['onboarded 420', 'active 400', 'onboarded 77', 'active 70', 'absorbed 325.50 USD', 'absorbed 40.00 USD']),
    )
    // Each figure sits on the edge it belongs to: the two counts of a link on a line each.
    expect(linesOf(populationItem(labelOf('pop:pop_a', 'product:p_card')))).toEqual(['onboarded 420', 'active 400'])
    expect(linesOf(populationItem(labelOf('pop:pop_b', 'product:p_card')))).toEqual(['onboarded 77', 'active 70'])
    // 300.00 + 25.50 of tick 5: not the 9999.00 of tick 4, not the Spend outcome.
    expect(linesOf(populationItem(labelOf('pop:pop_a', 'mal:MAL_X')))).toEqual(['absorbed 325.50 USD'])
    expect(linesOf(populationItem(labelOf('pop:pop_b', 'mal:MAL_X')))).toEqual(['absorbed 40.00 USD'])
    // A Pop's edge to its channel or its custodian is not an instrument link.
    expect(labelOf('pop:pop_a', 'product:p_shop')).toBeNull()
    expect(labelOf('pop:pop_a', 'product:p_bank')).toBeNull()
    // The figures are text; the money flow on the same edge is still a button.
    const box = labelOf('pop:pop_b', 'mal:MAL_X')!
    expect(within(box).getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual([name.popToMal])
    await user.click(layerButton('Population'))
    expect(populationLines()).toEqual([])
    session.stop()
  })

  it('shows both counts of a link in full from five digits on, each on its own line, and names every Population figure', async () => {
    const snapshot = world()
    const link = (popId: 'pop_a' | 'pop_b', onboarded: number, active: number) => {
      const pop = snapshot.pops![popId]
      pop.pop_count = onboarded
      pop.product_links = [{ ...pop.product_links![0], onboarded_count: onboarded, active_count: active, dormant_count: onboarded - active }]
    }
    link('pop_a', 10000, 8336)
    link('pop_b', 1234567, 1034567)
    const { session, user } = await mount({ snapshot })
    await user.click(increase())
    await user.click(layerButton('Population'))

    const five = populationItem(labelOf('pop:pop_a', 'product:p_card'))
    expect(linesOf(five)).toEqual(['onboarded 10,000', 'active 8,336'])
    const fiveName = 'Population of Pop A (pop_a) on Card One (p_card): onboarded 10,000 · active 8,336'
    expect(five).toHaveAttribute('title', fiveName)
    expect(five).toHaveAccessibleName(fiveName)

    const seven = populationItem(labelOf('pop:pop_b', 'product:p_card'))
    expect(linesOf(seven)).toEqual(['onboarded 1,234,567', 'active 1,034,567'])
    const sevenName = 'Population of Pop B (pop_b) on Card One (p_card): onboarded 1,234,567 · active 1,034,567'
    expect(seven).toHaveAttribute('title', sevenName)
    expect(seven).toHaveAccessibleName(sevenName)

    // The absorbed amount is one line, named with the tick and its two ends.
    const absorbed = populationItem(labelOf('pop:pop_a', 'mal:MAL_X'))
    expect(linesOf(absorbed)).toEqual(['absorbed 325.50 USD'])
    const absorbedName = 'Absorbed amount of tick 5 from Pop A (pop_a) to Market At Large (MAL_X): 325.50 USD'
    expect(absorbed).toHaveAttribute('title', absorbedName)
    expect(absorbed).toHaveAccessibleName(absorbedName)

    // A line of the label box is cut with an ellipsis past its width: 30
    // characters of the diagram's type fit, and no Population line is longer.
    const all = populationLines()
    expect(all).toHaveLength(6)
    for (const line of all) expect(line.length).toBeLessThanOrEqual(30)
    // A figure is still text, not a control, and each box is as tall as its lines.
    for (const item of [five, seven, absorbed]) expect(item.tagName).toBe('SPAN')
    expectCleanLayout()
    session.stop()
  })

  it('Messages draws each accepted intent of the tick with its intent id and amount; a rejected one stays out', async () => {
    const { session, user } = await mount()
    await user.click(layerButton('Messages'))
    expect(flowNames('messages')).toEqual(sorted([name.messageSchemeToCard, name.messageBankToRail]))
    // 12.00 + 8.00: the rejected 500.00 and the 600.00 of tick 4 are not in it.
    const message = flow(name.messageSchemeToCard)
    expect(message).toHaveTextContent('Spend-Authorization')
    expect(message).toHaveTextContent('20.00 USD ×2')
    expect(flow(name.messageBankToRail)).toHaveTextContent('Load-Funding')
    expect(flow(name.messageBankToRail)).toHaveTextContent('30.00 USD')
    expect(document.body).not.toHaveTextContent('500.00')
    expect(document.body).not.toHaveTextContent('600.00')
    // Money and Settlement are unchanged by it.
    expect(flowNames('money')).toEqual(MONEY_HOP_1)
    expect(flowNames('settlement')).toEqual(SETTLEMENT_HOP_1)
    session.stop()
  })
})

// ---------------------------------------------------------------- criterion 9

describe('Flows: stocks and money-flow sums (handoff 95 criterion 9)', () => {
  it('lists on each node exactly the snapshot stocks spec 52 names', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    // A vendor has no stock of its own.
    for (const vendor of ['vendor:v_zeta', 'vendor:v_alpha', 'vendor:v_mid']) expect(stocksOf(vendor)).toEqual([])
    // A product: each container row of that product, named by its kind (spec
    // 60 §Container kinds), then its held amount.
    expect(stocksOf('product:p_card')).toEqual([
      'Instrument balance of pop_a | 9,000.00 USD',
      'Instrument balance of pop_b | 150.00 USD',
      'Cash | 15,100.25 USD',
      'held | 265.50 USD',
    ])
    expect(stocksOf('product:p_bank')).toEqual([
      'Claim of p_card · settlement | 4,321.50 USD',
      'Claim of pop_a · main | 48,800.00 USD',
      'Custodian cash | 99,000.00 USD',
    ])
    expect(stocksOf('product:p_scheme')).toEqual(['Cash | 777.00 USD'])
    expect(stocksOf('product:p_rail')).toEqual(['Cash | 0.00 USD'])
    expect(stocksOf('product:p_shop')).toEqual([])
    // A Pop: cash in hand, bank claim, and per link the balance and the holds.
    expect(stocksOf('pop:pop_a')).toEqual([
      'Cash in hand | 1,200.00 USD',
      'Bank claim | 48,800.00 USD',
      'p_card balance | 9,000.00 USD',
      'p_card held | 265.50 USD',
    ])
    expect(stocksOf('pop:pop_b')).toEqual([
      'Cash in hand | 310.25 USD',
      'Bank claim | 0.00 USD',
      'p_card balance | 150.00 USD',
      'p_card held | 0.00 USD',
    ])
    expect(stocksOf('mal:MAL_X')).toEqual(['MAL sink | 14,000.00 USD'])
    session.stop()
  })

  it('names each kind of container on a world shaped like the default one (handoff 96 criterion 9)', async () => {
    // The rows the default world carries, with the ids of this invented one:
    // customer-funds cash and a balance row per Pop on the card, cash and
    // claims at the bank (the Pop's, and the issuer's fee and settlement
    // claims), sinks at the scheme and the rail.
    const row = (productId: string, ref: string, balance: number, extra: Partial<ContainerRow> = {}): ContainerRow => ({
      product_id: productId,
      container_ref: ref,
      path: `[${ref}][${productId}]`,
      holder_id: null,
      pop_id: null,
      claim_ref: null,
      is_sink: false,
      currency: 'USD',
      current_balance: balance,
      ...extra,
    })
    const snapshot = world({
      containers: [
        /* 0 */ row('MAL_X', 'mal_sink_container', 14000, { is_sink: true }),
        /* 1 */ row('pop_a', 'pop_cash', 1200),
        /* 2 */ row('p_rail', 'rail_settlement_container', 12.5, { is_sink: true }),
        /* 3 */ row('p_card', 'customer_funds_cash_container', 9150),
        /* 4 */ row('p_card', 'customer_funds_container', 9000, { holder_id: 'pop_a', pop_id: 'pop_a' }),
        /* 5 */ row('p_card', 'customer_funds_container', 150, { holder_id: 'pop_b', pop_id: 'pop_b' }),
        /* 6 */ row('p_bank', 'custodian_cash_container', 99000),
        /* 7 */ row('p_bank', 'deposit_container', 48800, { holder_id: 'pop_a', pop_id: 'pop_a', claim_ref: 'own_funds' }),
        /* 8 */ row('p_bank', 'deposit_container', 15000, { holder_id: 'p_card', claim_ref: 'fees' }),
        /* 9 */ row('p_bank', 'deposit_container', 4321.5, { holder_id: 'p_card', claim_ref: 'settlement' }),
        /* 10 */ row('p_scheme', 'scheme_settlement_container', 777, { is_sink: true }),
      ],
    })
    const { session, user } = await mount({ snapshot })
    await user.click(increase())
    expect(stocksOf('product:p_card')).toEqual([
      'Customer-funds cash | 9,150.00 USD',
      'Instrument balance of pop_a | 9,000.00 USD',
      'Instrument balance of pop_b | 150.00 USD',
      'held | 265.50 USD',
    ])
    expect(stocksOf('product:p_bank')).toEqual([
      'Custodian cash | 99,000.00 USD',
      'Claim of pop_a · own_funds | 48,800.00 USD',
      'Claim of p_card · fees | 15,000.00 USD',
      'Claim of p_card · settlement | 4,321.50 USD',
    ])
    expect(stocksOf('product:p_rail')).toEqual(['Sink | 12.50 USD'])
    expect(stocksOf('product:p_scheme')).toEqual(['Sink | 777.00 USD'])
    expect(stocksOf('pop:pop_a')).toEqual([
      'Cash in hand | 1,200.00 USD',
      'Bank claim | 48,800.00 USD',
      'p_card balance | 9,000.00 USD',
      'p_card held | 265.50 USD',
    ])
    expect(stocksOf('mal:MAL_X')).toEqual(['MAL sink | 14,000.00 USD'])
    // No container ref is a label, and every stock button is named with what it shows.
    for (const el of allStocks()) {
      expect(el.querySelector('.flow-stock-label')?.textContent).not.toMatch(/_container|pop_cash/)
      const spoken = `${el.querySelector('.flow-stock-label')?.textContent} ${el.querySelector('.flow-stock-amount')?.textContent}`
      expect(el.getAttribute('aria-label')?.endsWith(`: ${spoken}`)).toBe(true)
      expect(el).toHaveAttribute('title', el.getAttribute('aria-label'))
    }
    session.stop()
  })

  it('two stocks of one node that would read the same both name their container', async () => {
    const snapshot = world()
    snapshot.containers = [
      ...snapshot.containers!,
      /* 10 */ { product_id: 'p_card', container_ref: 'reserve', currency: 'USD', current_balance: 40 },
      /* 11 */ { product_id: 'p_bank', container_ref: 'second_vault', currency: 'USD', current_balance: 5 },
    ]
    const { session } = await mount({ snapshot })
    expect(stocksOf('product:p_card')).toEqual([
      'Instrument balance of pop_a | 9,000.00 USD',
      'Instrument balance of pop_b | 150.00 USD',
      'Cash · own_funds | 15,100.25 USD',
      'Cash · reserve | 40.00 USD',
      'held | 265.50 USD',
    ])
    expect(stocksOf('product:p_bank')).toEqual([
      'Claim of p_card · settlement | 4,321.50 USD',
      'Claim of pop_a · main | 48,800.00 USD',
      'Custodian cash · vault | 99,000.00 USD',
      'Custodian cash · second_vault | 5.00 USD',
    ])
    expect(stock('product:p_card', 'container10')).toHaveAccessibleName('Stock of product Card One (p_card): Cash · reserve 40.00 USD')
    // One row per stock, as before: the node is as tall as its rows.
    expect(nodeEl('product:p_card').style.height).toBe(`${44 + 5 * 20 + 8}px`)
    session.stop()
  })

  it('formats every figure with amount_scale_dp', async () => {
    const snapshot = world()
    snapshot.config = { ...snapshot.config, amount_scale_dp: 3 }
    const { session, user } = await mount({ snapshot })
    await user.click(increase())
    expect(stocksOf('pop:pop_a')).toEqual([
      'Cash in hand | 1,200.000 USD',
      'Bank claim | 48,800.000 USD',
      'p_card balance | 9,000.000 USD',
      'p_card held | 265.500 USD',
    ])
    expect(stocksOf('product:p_card')).toContain('Cash | 15,100.250 USD')
    expect(stocksOf('product:p_card')).toContain('held | 265.500 USD')
    expect(stocksOf('mal:MAL_X')).toEqual(['MAL sink | 14,000.000 USD'])
    expect(flow('Money flow of tick 5 from Pop A (pop_a) to Rail One (p_rail): 180.250 USD (3 transfers)')).toHaveTextContent('money 180.250 USD')
    expect(flow('Settlement flow of tick 5 from Card One (p_card) to Scheme One (p_scheme): 50.000 USD (2 payments)')).toBeInTheDocument()
    session.stop()
  })

  it('a money-flow figure is the sum of the tick-5 transfers between the two ends, each direction and currency apart', async () => {
    const { session } = await mount()
    expect(flowNames('money')).toEqual(MONEY_HOP_1)
    // 100.00 + 50.25 + 30.00 (the Pop's claim at the bank is the Pop's end).
    expect(flow(name.popToRailUsd)).toHaveTextContent('money 180.25 USD')
    expect(flow(name.railToPop)).toHaveTextContent('money 20.00 USD')
    expect(flow(name.popToRailEur)).toHaveTextContent('money 7.00 EUR')
    // One label box for the pair lists every flow between the two.
    const box = labelOf('pop:pop_a', 'product:p_rail')!
    expect(sorted(within(box).getAllByRole('button').map((b) => b.getAttribute('aria-label') ?? ''))).toEqual(
      sorted([name.popToRailUsd, name.popToRailEur, name.railToPop, name.settledPopToRail]),
    )
    // Both ends as holder rows: the issuer's claim to the Pop's row. Its
    // backing cash is a transfer of its own, between the two products.
    expect(flow(name.cardToPop)).toHaveTextContent('money 75.00 USD')
    expect(flow(name.bankToCard)).toHaveTextContent('money 75.00 USD')
    // A transfer whose two ends are one node, and one with a null end, draw nothing.
    expect(document.body).not.toHaveTextContent('11.00')
    expect(labelOf('product:p_bank', 'product:p_rail')).toBeNull()
    session.stop()
  })

  it('a settlement figure is the sum of the paid resolutions of the tick between payer and creditor', async () => {
    const { session } = await mount()
    expect(flowNames('settlement')).toEqual(SETTLEMENT_HOP_1)
    // 42.10 + 7.90: the failed 333.00 and the 1000.00 of tick 4 are not in it.
    expect(flow(name.settledCardToScheme)).toHaveTextContent('settlement 50.00 USD')
    expect(flow(name.settledPopToRail)).toHaveTextContent('settlement 100.00 USD')
    expect(document.body).not.toHaveTextContent('333.00')
    session.stop()
  })

  it('a new state_snapshot changes the stocks; events alone do not', async () => {
    const { session, es, user } = await mount()
    await user.click(increase())
    const before = HOP_2.map((key) => stocksOf(key))
    await emit(
      es,
      { event: 'value_transfer_event', seq: LAST_SEQ + 1, data: transfer(5, 'xfer_late', { product: 'pop_a' }, { product: 'p_rail' }, money('1.00')) },
      { event: 'action_outcome', seq: LAST_SEQ + 2, data: outcome(5, 'Absorb', 'pop_a', money('2.00')) },
    )
    expect(HOP_2.map((key) => stocksOf(key))).toEqual(before)

    const next = world({ last_event_seq: LAST_SEQ + 2 })
    next.pops!.pop_a = { ...next.pops!.pop_a, cash_in_hand: money('1199.00'), bank_claim: money('48770.00') }
    next.pops!.pop_a.product_links = [{ ...pops().pop_a.product_links![0], instrument_balance: money('9075.00'), held_amount: money('1.25') }]
    next.containers![0] = { ...next.containers![0], current_balance: 9075 }
    next.containers![7] = { ...next.containers![7], current_balance: 180.25, currency: 'EUR' }
    next.vendors!.v_zeta.products!.p_card = { ...next.vendors!.v_zeta.products!.p_card, held_amount: money('1.25') }
    next.mal = { ...next.mal, container_balance: money('14365.50') }
    await emit(es, { event: 'state_snapshot', seq: LAST_SEQ + 3, data: next })
    expect(stocksOf('pop:pop_a')).toEqual([
      'Cash in hand | 1,199.00 USD',
      'Bank claim | 48,770.00 USD',
      'p_card balance | 9,075.00 USD',
      'p_card held | 1.25 USD',
    ])
    expect(stocksOf('product:p_card')).toEqual([
      'Instrument balance of pop_a | 9,075.00 USD',
      'Instrument balance of pop_b | 150.00 USD',
      'Cash | 15,100.25 USD',
      'held | 1.25 USD',
    ])
    // A container row carries its own currency.
    expect(stocksOf('product:p_rail')).toEqual(['Cash | 180.25 EUR'])
    expect(stocksOf('mal:MAL_X')).toEqual(['MAL sink | 14,365.50 USD'])
    expect(stocksOf('pop:pop_b')).toEqual(before[HOP_2.indexOf('pop:pop_b')])
    session.stop()
  })

  it('a stock the snapshot does not carry is not invented', async () => {
    const snapshot = world()
    delete snapshot.pops!.pop_b.bank_claim
    delete snapshot.vendors!.v_zeta.products!.p_card.held_amount
    snapshot.mal = { mal_id: 'MAL_X', mal_label: 'Market At Large' }
    const { session, user } = await mount({ snapshot })
    await user.click(increase())
    expect(stocksOf('pop:pop_b')).toEqual(['Cash in hand | 310.25 USD', 'p_card balance | 150.00 USD', 'p_card held | 0.00 USD'])
    expect(stocksOf('product:p_card')).toEqual([
      'Instrument balance of pop_a | 9,000.00 USD',
      'Instrument balance of pop_b | 150.00 USD',
      'Cash | 15,100.25 USD',
    ])
    expect(stocksOf('mal:MAL_X')).toEqual([])
    session.stop()
  })
})

// ---------------------------------------------------------------- criterion 10

describe('Flows: failed transfers and flows that are not held (handoff 95 criterion 10)', () => {
  it('a failed transfer and a transfer of another tick add nothing', async () => {
    const { session } = await mount()
    // xfer_failed (999.00) and xfer_old of tick 4 (5000.00) join the same two ends.
    expect(flow(name.popToRailUsd)).toHaveTextContent('180.25 USD')
    expect(document.body).not.toHaveTextContent('999.00')
    expect(document.body).not.toHaveTextContent('5,000.00')
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('Stocks: latest snapshot. Flows: tick 5.')
    session.stop()
  })

  it('a world whose only transfer between two ends failed draws no flow there, and no alert colour', async () => {
    const records = [
      rec(1, 5, 'value_transfer_event', transfer(5, 'xfer_failed', { product: 'pop_a' }, { product: 'p_rail' }, money('999.00'), { status: 'failed' })),
      rec(2, 5, 'settlement_resolution_event', resolution(5, 'inv_3', 'failed', money('333.00'), CARD_TO_SCHEME)),
    ]
    const { session } = await mount({ records })
    expect(flowButtons()).toEqual([])
    expect(document.querySelectorAll('[data-edge-label]')).toHaveLength(0)
    expect(new Set(edgeRanks())).toEqual(new Set(['structure']))
    // Nothing missing or failed is drawn in the alert tone.
    expect(document.querySelector('.tone-alert')).toBeNull()
    // The tick is held: there is simply no flow.
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    session.stop()
  })

  it('says the flows of the tick are not held when the fill failed, and still shows stocks and structure', async () => {
    const { session, es, user } = await mount({
      prepare: (server) => {
        server.handlers['GET /history/events'] = () => ({ status: 500, body: { detail: 'history is down' } })
      },
    })
    expect(session.getState().flowsHeldFrom).toBeNull()
    const notice = screen.getByTestId('flows-not-held')
    expect(notice).toHaveTextContent('The flows of tick 5 are not held in this window (Money, Settlement), so they are not drawn.')
    expect(notice).toHaveAttribute('role', 'status')
    expect(notice).not.toHaveClass('tone-alert')
    expect(flowButtons()).toEqual([])
    // Stocks and structural edges still show.
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    expect(stocksOf('pop:pop_a')).toHaveLength(4)
    expect(edgeRanks().length).toBeGreaterThan(0)
    expect(new Set(edgeRanks())).toEqual(new Set(['structure']))
    // The statement names the layers that are on.
    await user.click(layerButton('Settlement'))
    await user.click(layerButton('Messages'))
    expect(screen.getByTestId('flows-not-held')).toHaveTextContent('(Money, Messages)')
    await user.click(layerButton('Money'))
    await user.click(layerButton('Messages'))
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    // Population on: the link counts are snapshot figures and still show; the
    // absorbed amount is a flow of the tick and does not.
    await user.click(layerButton('Population'))
    await user.click(increase())
    expect(screen.getByTestId('flows-not-held')).toHaveTextContent('(Population)')
    expect(populationLines()).toEqual(sorted(['onboarded 420', 'active 400', 'onboarded 77', 'active 70']))
    await user.click(layerButton('Money'))
    await user.click(layerButton('Settlement'))

    // A tick seen from its start on the stream is held: its flows are drawn
    // once its snapshot arrives.
    await emit(
      es,
      { event: 'tick_intake_window_opened', seq: 70, data: { tick_id: 6, intake_window_ms: 900, tick_wall_clock_base_ms: 1000 } },
      { event: 'value_transfer_event', seq: 71, data: transfer(6, 'xfer_6', { product: 'pop_a' }, { product: 'p_rail' }, money('66.00')) },
      { event: 'tick_committed', seq: 72, data: { tick_id: 6, inter_tick_wait_ms: 0 } },
    )
    expect(screen.getByTestId('flows-not-held')).toHaveTextContent('The flows of tick 5 are not held')
    expect(flowButtons()).toEqual([])
    await emit(es, { event: 'state_snapshot', seq: 73, data: world({ tick_id: 6, last_event_seq: 72 }) })
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    expect(flowNames()).toEqual(['Money flow of tick 6 from Pop A (pop_a) to Rail One (p_rail): 66.00 USD (1 transfer)'])
    session.stop()
  })

  it('says a layer is not held when the line cap has cut into the tick, and keeps the layers that are whole', async () => {
    const { session, es } = await mount()
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    // Enough transfers of tick 5 that the oldest line Accounts holds is of tick 5.
    await act(async () => {
      for (let i = 1; i <= LINE_CAP; i++) {
        es.emit({
          event: 'value_transfer_event',
          seq: LAST_SEQ + i,
          data: transfer(5, `xfer_bulk_${i}`, { product: 'pop_a' }, { product: 'p_rail' }, money('1.00')),
        })
      }
      await settle()
    })
    const accounts = session.getState().logs.accounts
    expect(accounts).toHaveLength(LINE_CAP)
    expect(accounts[0].tick).toBe(5)
    expect(screen.getByTestId('flows-not-held')).toHaveTextContent('The flows of tick 5 are not held in this window (Money), so they are not drawn.')
    expect(flowNames('money')).toEqual([])
    // Not a partial sum of the lines that are left.
    expect(document.body).not.toHaveTextContent('2,000.00')
    // Books still holds the whole tick.
    expect(flowNames('settlement')).toEqual(SETTLEMENT_HOP_1)
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    expect(stocksOf('pop:pop_a')).toHaveLength(4)
    session.stop()
  })

  it('before the first commit stocks show, flows do not, and nothing is called missing', async () => {
    const { session, user } = await mount({ snapshot: world({ tick_id: 0, last_event_seq: 0 }), records: [] })
    await user.click(layerButton('Population'))
    await user.click(layerButton('Messages'))
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('No tick has committed yet, so there are no flows.')
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    expect(flowButtons()).toEqual([])
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    expect(stocksOf('pop:pop_a')).toHaveLength(4)
    expect(new Set(edgeRanks())).toEqual(new Set(['structure']))
    // The counts of a link are snapshot figures.
    expect(populationLines()).toEqual(sorted(['onboarded 420', 'active 400', 'onboarded 77', 'active 70']))
    session.stop()
  })
})

// ---------------------------------------------------------------- criterion 11

describe('Flows: the frame is the latest snapshot and its tick (handoff 95 criterion 11)', () => {
  it('holds the frame while events of the next tick arrive, then shows the next committed tick', async () => {
    const { session, es, user } = await mount()
    await user.click(layerButton('Population'))
    await user.click(layerButton('Messages'))
    expect(session.getState().runMode).toBe('paused')
    const frame = () => ({
      flows: flowNames(),
      population: populationLines(),
      stocks: HOP_1.map((key) => stocksOf(key)),
      edges: edgeRanks(),
      nodes: nodeKeys(),
    })
    const before = frame()
    expect(before.flows).toHaveLength(MONEY_HOP_1.length + SETTLEMENT_HOP_1.length + 2)

    // Next Day: the events of tick 6 arrive before its snapshot.
    await emit(
      es,
      { event: 'tick_intake_window_opened', seq: LAST_SEQ + 1, data: { tick_id: 6, intake_window_ms: 0, tick_wall_clock_base_ms: 0 } },
      { event: 'tick_intake_window_closed', seq: LAST_SEQ + 2, data: { tick_id: 6 } },
      { event: 'value_transfer_event', seq: LAST_SEQ + 3, data: transfer(6, 'xfer_61', { product: 'pop_a' }, { product: 'p_rail' }, money('999.00')) },
      { event: 'value_transfer_event', seq: LAST_SEQ + 4, data: transfer(6, 'xfer_62', { product: 'p_rail' }, { product: 'p_card' }, money('640.00')) },
      { event: 'settlement_resolution_event', seq: LAST_SEQ + 5, data: resolution(6, 'inv_61', 'paid', money('13.00'), CARD_TO_SCHEME) },
      { event: 'transaction_intent_event', seq: LAST_SEQ + 6, data: intent(6, 'executed', 'p_scheme', 'p_card', 'Spend-Clearing', money('9.00')) },
      { event: 'action_outcome', seq: LAST_SEQ + 7, data: outcome(6, 'Absorb', 'pop_a', money('4.00')) },
      { event: 'tick_committed', seq: LAST_SEQ + 8, data: { tick_id: 6, inter_tick_wait_ms: 0 } },
    )
    // Nothing is drawn between ticks: the diagram is still tick 5 in full.
    expect(frame()).toEqual(before)
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('Flows: tick 5.')
    expect(screen.queryByTestId('flows-not-held')).toBeNull()

    const next = world({ tick_id: 6, simulation_date: '2030-03-07', last_event_seq: LAST_SEQ + 8 })
    next.pops!.pop_a = { ...next.pops!.pop_a, cash_in_hand: money('201.00') }
    await emit(es, { event: 'state_snapshot', seq: LAST_SEQ + 9, data: next })
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('Flows: tick 6.')
    // The flows are those of tick 6 alone; nothing of tick 5 is carried over.
    expect(flowNames()).toEqual(
      sorted([
        'Money flow of tick 6 from Pop A (pop_a) to Rail One (p_rail): 999.00 USD (1 transfer)',
        'Money flow of tick 6 from Rail One (p_rail) to Card One (p_card): 640.00 USD (1 transfer)',
        'Settlement flow of tick 6 from Card One (p_card) to Scheme One (p_scheme): 13.00 USD (1 payment)',
        'Message flow of tick 6 from Scheme One (p_scheme) to Card One (p_card): Spend-Clearing 9.00 USD (1 intent)',
      ]),
    )
    expect(stocksOf('pop:pop_a')[0]).toBe('Cash in hand | 201.00 USD')
    // The operator's view is kept across the tick.
    expect(focusText()).toBe('Focus vendor · Zeta Issuer (v_zeta)')
    expect(hopCount()).toBe('1')
    expect(layersPressed()).toEqual(['Money', 'Settlement', 'Population', 'Messages'])
    session.stop()
  })

  it('Pause and Resume leave the diagram as it is', async () => {
    const { server, session } = await mount({ snapshot: world({ run_mode: 'running', engine_state: 'running' }) })
    const before = { flows: flowNames(), stocks: HOP_1.map((key) => stocksOf(key)), nodes: nodeKeys() }
    await act(async () => {
      await session.control('pause')
      await settle()
    })
    expect(server.callsTo('POST', '/control/pause')).toHaveLength(1)
    expect(session.getState().runMode).toBe('paused')
    expect({ flows: flowNames(), stocks: HOP_1.map((key) => stocksOf(key)), nodes: nodeKeys() }).toEqual(before)
    await act(async () => {
      await session.control('resume')
      await settle()
    })
    expect({ flows: flowNames(), stocks: HOP_1.map((key) => stocksOf(key)), nodes: nodeKeys() }).toEqual(before)
    session.stop()
  })
})

// ---------------------------------------------------------------- criterion 12

const ui = (session: Session) => session.getState().ui
const movementFilter = (label: string) => screen.getByRole<HTMLSelectElement>('combobox', { name: label })
const tickFrom = () => screen.getByRole<HTMLInputElement>('spinbutton', { name: 'Tick from' })
const tickTo = () => screen.getByRole<HTMLInputElement>('spinbutton', { name: 'Tick to' })
const textBox = () => screen.getByRole<HTMLInputElement>('searchbox', { name: 'Text' })
const lines = (list: HTMLElement) => within(list).queryAllByRole('option').map((el) => el.textContent ?? '')

describe('Flows: clicks open the list behind a figure (handoff 95 criterion 12)', () => {
  it('a container stock and the held stock of a product open Accounts / Balances scoped to that product', async () => {
    const { server, session, user } = await mountApp()
    const requests = server.calls.length
    await user.click(stock('product:p_bank', 'container3'))
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'balances' }, scope: { accountsProduct: 'p_bank' } })
    const region = await screen.findByRole('region', { name: 'Container balances' })
    expect(region).toHaveFocus()
    expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Product' }).value).toBe('p_bank')
    expect(server.calls.length).toBe(requests)

    await user.keyboard('8')
    await user.click(stock('product:p_card', 'held_amount'))
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'balances' }, scope: { accountsProduct: 'p_card' } })
    expect(screen.getByRole('region', { name: 'Container balances' })).toHaveFocus()
    // Unchanged by handoff 96: the product, and no one row of it. A claim
    // stock of the custodian is a stock of that product like any other.
    expect(ui(session).scope.accountsRow).toBeUndefined()
    await user.keyboard('8')
    await user.click(stock('pop:pop_a', 'bank_claim'))
    expect(ui(session).scope.accountsRow).toBeDefined()
    await user.keyboard('8')
    await user.click(stock('product:p_bank', 'container4'))
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'balances' }, scope: { accountsProduct: 'p_bank' } })
    expect(ui(session).scope.accountsRow).toBeUndefined()
    expect(ui(session).scope.accountsPop).toBeUndefined()
    session.stop()
  })

  it('a Pop cash-in-hand stock opens Accounts / Balances on that Pop\'s cash-in-hand row, as the World / Pops link does (handoff 96)', async () => {
    const { server, session, user } = await mountApp()
    const snapshot = session.getState().snapshot
    const target = popCashTarget(snapshot, 'pop_a')!
    // The Pop's built-in cash row of the snapshot, and no other.
    expect(target).toEqual({ productId: 'pop_a', row: rowKey(containers()[8]) })
    const requests = server.calls.length
    await user.click(stock('pop:pop_a', 'cash_in_hand'))
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'balances' } })
    const scope = ui(session).scope
    expect(scope.accountsProduct).toBe('pop_a')
    expect(scope.accountsRow).toBe(target.row)
    expect(scope.accountsPop).toBeUndefined()
    expect(await screen.findByRole('region', { name: 'Container balances' })).toBeInTheDocument()
    expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Product' }).value).toBe('pop_a')
    // An in-app link: nothing is requested.
    expect(server.calls.length).toBe(requests)

    // The Balances scope is the one the same link sets from anywhere else.
    const balancesScope = () => {
      const { accountsProduct, accountsPop, accountsRow } = ui(session).scope
      return { accountsProduct, accountsPop, accountsRow }
    }
    const fromStock = balancesScope()
    act(() => session.openAccountsBalances('p_card'))
    expect(balancesScope()).not.toEqual(fromStock)
    act(() => session.openBalancesRow(target))
    expect(balancesScope()).toEqual(fromStock)
    session.stop()
  })

  it('a Pop bank-claim stock opens the custodian Balances row for that Pop (handoff 96)', async () => {
    const { server, session, user } = await mountApp()
    const target = popClaimTarget(session.getState().snapshot, 'pop_a')!
    // The custodian the Pop names, the Pop selector on that Pop, the Pop's claim row.
    expect(target).toEqual({ productId: 'p_bank', popId: 'pop_a', row: rowKey(containers()[4]) })
    // A Pop scope left from earlier is replaced, not kept.
    act(() => session.setScope('accountsPop', 'pop_b'))
    const requests = server.calls.length
    await user.click(stock('pop:pop_a', 'bank_claim'))
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'balances' } })
    const scope = ui(session).scope
    expect(scope.accountsProduct).toBe('p_bank')
    expect(scope.accountsPop).toBe('pop_a')
    expect(scope.accountsRow).toBe(target.row)
    expect(await screen.findByRole('region', { name: 'Container balances' })).toBeInTheDocument()
    expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Product' }).value).toBe('p_bank')
    expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Pop' }).value).toBe('pop_a')
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('shows the row a Pop stock opens: Balances marks that one row and puts keyboard focus on it (handoff 96)', async () => {
    const { session, user } = await mountApp()
    const balances = () => screen.findByRole('region', { name: 'Container balances' })
    const marked = async () => within(await balances()).getAllByRole('listitem', { current: true })

    await user.click(stock('pop:pop_a', 'cash_in_hand'))
    let rows = await marked()
    expect(rows).toHaveLength(1)
    // Spec 60 §Container kinds: the row states its kind, and it is that Pop's cash in hand.
    expect(rows[0]).toHaveTextContent('Cash in hand of pop_a')
    expect(rows[0]).toHaveTextContent('1,200.00 USD')
    expect(rows[0]).toContainElement(document.activeElement as HTMLElement)
    expect(document.activeElement?.tagName).toBe('BUTTON')

    await user.keyboard('8')
    await user.click(stock('pop:pop_a', 'bank_claim'))
    rows = await marked()
    expect(rows).toHaveLength(1)
    // The Pop's claim at its custodian, not the issuer's claim and not the custodian's cash.
    expect(rows[0]).toHaveTextContent('Claim of pop_a · main, held at p_bank')
    expect(rows[0]).toHaveTextContent('48,800.00 USD')
    expect(rows[0]).toContainElement(document.activeElement as HTMLElement)
    expect(document.activeElement?.tagName).toBe('BUTTON')

    // A stock that names no row marks none: the product alone, as in handoff 95.
    await user.keyboard('8')
    await user.click(stock('product:p_bank', 'container4'))
    expect(within(await balances()).queryAllByRole('listitem', { current: true })).toEqual([])
    expect(await balances()).toHaveFocus()
    session.stop()
  })

  it('a Pop stock sets the Balances scope the World / Pops link of the same figure sets (handoff 96)', async () => {
    const { session, user } = await mountApp()
    const balancesScope = () => {
      const { section, subtab, scope } = ui(session)
      return { section, tab: subtab.accounts, product: scope.accountsProduct, pop: scope.accountsPop, row: scope.accountsRow }
    }
    for (const [stockKey, figure] of [
      ['cash_in_hand', /^cash in hand /i],
      ['bank_claim', /^bank claim /i],
    ] as const) {
      // From World / Pops: the figure of that Pop is the link.
      act(() => {
        session.openAccountsBalances('p_card')
        session.openParty('pop_a')
      })
      const pops = await screen.findByRole('tabpanel', { name: 'World Pops' })
      await user.click(within(pops).getByRole('button', { name: figure }))
      const fromWorld = balancesScope()
      expect(fromWorld).toMatchObject({ section: 'accounts', tab: 'balances' })
      expect(fromWorld.row).toBeDefined()
      // From Flows: the stock of the same figure.
      act(() => session.openAccountsBalances('p_card'))
      expect(balancesScope()).not.toEqual(fromWorld)
      await user.keyboard('8')
      await user.click(stock('pop:pop_a', stockKey))
      expect(balancesScope()).toEqual(fromWorld)
    }
    session.stop()
  })

  it('opens both Pop stocks from the keyboard', async () => {
    const { session, user } = await mountApp()
    stock('pop:pop_a', 'bank_claim').focus()
    await user.keyboard('{Enter}')
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'balances' }, scope: { accountsProduct: 'p_bank', accountsPop: 'pop_a' } })
    await user.click(screen.getByRole('tab', { name: /Flows$/ }))
    stock('pop:pop_a', 'cash_in_hand').focus()
    await user.keyboard('{Enter}')
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'balances' }, scope: { accountsProduct: 'pop_a' } })
    expect(ui(session).scope.accountsPop).toBeUndefined()
    session.stop()
  })

  it('a Pop with no custodian keeps World / Pops for bank claim, and a Pop with no cash row keeps it for cash in hand', async () => {
    const { session, user } = await mountApp()
    const snapshot = session.getState().snapshot
    // `pop_b` names no custodian, and the snapshot carries no container of it.
    expect(popClaimTarget(snapshot, 'pop_b')).toBeNull()
    expect(popCashTarget(snapshot, 'pop_b')).toBeNull()
    await user.click(stock('pop:pop_b', 'bank_claim'))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_b' } })
    expect(await screen.findByRole('tabpanel', { name: 'World Pops' })).toHaveFocus()
    expect(ui(session).scope.accountsRow).toBeUndefined()
    act(() => session.openParty('pop_a'))
    await user.keyboard('8')
    await user.click(stock('pop:pop_b', 'cash_in_hand'))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_b' } })
    expect(screen.getByRole('tabpanel', { name: 'World Pops' })).toHaveFocus()
    session.stop()
  })

  it('a link stock of a Pop still opens World / Pops with that Pop', async () => {
    const { session, user } = await mountApp()
    for (const [pop, key] of [
      ['pop_a', 'link0:balance'],
      ['pop_b', 'link0:held'],
      ['pop_a', 'link0:held'],
    ]) {
      await user.click(stock(`pop:${pop}`, key))
      expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: pop } })
      expect(await screen.findByRole('tabpanel', { name: 'World Pops' })).toHaveFocus()
      await user.keyboard('8')
    }
    expect(ui(session).scope.accountsRow).toBeUndefined()
    session.stop()
  })

  it('the MAL stock opens World / Agents with MAL selected', async () => {
    const { session, user } = await mountApp()
    await user.click(increase())
    await user.click(stock('mal:MAL_X', 'container_balance'))
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'MAL_X' } })
    expect(await screen.findByRole('tabpanel', { name: 'World Agents' })).toHaveFocus()
    session.stop()
  })

  it('a money flow opens Accounts / Movements for that tick; product stays All when the focus is not a product end', async () => {
    const { server, session, user } = await mountApp()
    // A filter left from earlier does not survive the link.
    act(() => session.setScope(filterKey('accounts', 'holder'), 'pop_b'))
    const requests = server.calls.length
    await user.click(flow(name.popToRailUsd))
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'movements' } })
    const list = await screen.findByRole('listbox', { name: 'Accounts movements' })
    expect(list).toHaveFocus()
    expect(tickFrom().value).toBe('5')
    expect(tickTo().value).toBe('5')
    expect(movementFilter('Product').value).toBe(SCOPE_ALL)
    expect(movementFilter('Holder').value).toBe(SCOPE_ALL)
    expect(textBox().value).toBe('')
    expect(ui(session).scope[filterKey('accounts', 'product')]).toBeUndefined()
    // The list is the transfers of tick 5, the summed ones among them.
    const shown = lines(list)
    expect(shown.some((line) => line.includes('id=xfer_1 '))).toBe(true)
    expect(shown.some((line) => line.includes('id=xfer_4 '))).toBe(true)
    expect(shown.some((line) => line.includes('id=xfer_old '))).toBe(false)
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('a money flow keeps the focus as product when the focus is a product end of the edge', async () => {
    const { session, user } = await mountApp()
    await user.click(head('product:p_rail'))
    const toFocus = 'Money flow of tick 5 from Bank One (p_bank) to Rail One (p_rail): 30.00 USD (1 transfer)'
    await user.click(flow(toFocus))
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'movements' } })
    expect(await screen.findByRole('listbox', { name: 'Accounts movements' })).toHaveFocus()
    expect(movementFilter('Product').value).toBe('p_rail')
    expect(tickFrom().value).toBe('5')
    expect(tickTo().value).toBe('5')

    // An edge the focus is not an end of: product is All again.
    await user.keyboard('8')
    expect(focusText()).toBe('Focus product · Rail One (p_rail)')
    await user.click(flow(name.bankToCard))
    expect(movementFilter('Product').value).toBe(SCOPE_ALL)
    expect(ui(session).scope[filterKey('accounts', 'product')]).toBeUndefined()
    expect(tickFrom().value).toBe('5')
    expect(tickTo().value).toBe('5')
    session.stop()
  })

  it('a money flow leaves product at All when the focus is an end of it only as a holder, so every summed transfer is listed', async () => {
    const records = tickRecords()
    const add = (data: Payload) => records.push(rec(records.length + 1, 5, 'value_transfer_event', data))
    // The card's claim at the bank pays the scheme: the card is the holder of
    // the row, the bank its product. No field of the transfer names the card
    // as a product.
    add(transfer(5, 'xfer_claim_fee', { product: 'p_bank', holder: 'p_card' }, { product: 'p_scheme' }, money('3.25')))
    // Two transfers of one edge: the card's claim at the bank, and the card's
    // own container, both pay the rail.
    add(transfer(5, 'xfer_claim_rail', { product: 'p_bank', holder: 'p_card' }, { product: 'p_rail' }, money('12.50')))
    add(transfer(5, 'xfer_own_rail', { product: 'p_card' }, { product: 'p_rail' }, money('0.50')))
    const { session, user } = await mountApp({ records })
    await user.click(head('product:p_card'))
    expect(focusText()).toBe('Focus product · Card One (p_card)')
    const listed = (id: string) => lines(screen.getByRole('listbox', { name: 'Accounts movements' })).some((line) => line.includes(`id=${id} `))
    const expectAllProducts = () => {
      expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'movements' } })
      expect(screen.getByRole('listbox', { name: 'Accounts movements' })).toHaveFocus()
      expect(tickFrom().value).toBe('5')
      expect(tickTo().value).toBe('5')
      expect(movementFilter('Product').value).toBe(SCOPE_ALL)
      expect(ui(session).scope[filterKey('accounts', 'product')]).toBeUndefined()
    }

    // The focus is the paying end only as a holder.
    await user.click(flow('Money flow of tick 5 from Card One (p_card) to Scheme One (p_scheme): 3.25 USD (1 transfer)'))
    await screen.findByRole('listbox', { name: 'Accounts movements' })
    expectAllProducts()
    expect(listed('xfer_claim_fee')).toBe(true)
    expect(listed('xfer_old')).toBe(false)

    // One of the two summed transfers reaches the focus through a holder id:
    // the product filter would list the other one alone.
    await user.keyboard('8')
    expect(focusText()).toBe('Focus product · Card One (p_card)')
    await user.click(flow('Money flow of tick 5 from Card One (p_card) to Rail One (p_rail): 13.00 USD (2 transfers)'))
    expectAllProducts()
    expect(listed('xfer_claim_rail')).toBe(true)
    expect(listed('xfer_own_rail')).toBe(true)

    // Holder rows at both ends: the card's claim to the Pop's row at the card.
    await user.keyboard('8')
    await user.click(flow(name.cardToPop))
    expectAllProducts()
    expect(listed('xfer_5')).toBe(true)

    // The focus is the receiving end by its own product id: product is the focus.
    await user.keyboard('8')
    await user.click(flow(name.bankToCard))
    expect(movementFilter('Product').value).toBe('p_card')
    expect(ui(session).scope[filterKey('accounts', 'product')]).toBe('p_card')
    expect(tickFrom().value).toBe('5')
    expect(tickTo().value).toBe('5')
    expect(listed('xfer_5_cash')).toBe(true)
    // The filter is real: a transfer that names the card only as a holder is not in this list.
    expect(listed('xfer_claim_fee')).toBe(false)
    session.stop()
  })

  it('a settlement flow opens Books / Movements with the tick range set to that tick', async () => {
    const { session, user } = await mountApp()
    await user.click(head('product:p_card'))
    await user.click(flow(name.settledCardToScheme))
    expect(ui(session)).toMatchObject({ section: 'books', subtab: { books: 'movements' } })
    const list = await screen.findByRole('listbox', { name: 'Books movements' })
    expect(list).toHaveFocus()
    expect(tickFrom().value).toBe('5')
    expect(tickTo().value).toBe('5')
    // Spec 60 names a product only for a money edge.
    expect(movementFilter('Product').value).toBe(SCOPE_ALL)
    expect(textBox().value).toBe('')
    const shown = lines(list)
    expect(shown.some((line) => line.includes('inv_1'))).toBe(true)
    expect(shown.some((line) => line.includes('inv_old'))).toBe(false)
    session.stop()
  })

  it('a message flow opens Pipeline with the tick range and the text set to that intent id', async () => {
    const { session, user } = await mountApp()
    await user.click(layerButton('Messages'))
    await user.click(flow(name.messageSchemeToCard))
    expect(ui(session).section).toBe('pipeline')
    const list = await screen.findByRole('listbox', { name: 'Pipeline events' })
    expect(list).toHaveFocus()
    expect(tickFrom().value).toBe('5')
    expect(tickTo().value).toBe('5')
    expect(textBox().value).toBe('Spend-Authorization')
    expect(movementFilter('Product').value).toBe(SCOPE_ALL)
    // The three intents of tick 5 with that id, the rejected one among them.
    expect(lines(list)).toHaveLength(3)
    session.stop()
  })

  it('opens a flow from the keyboard, and leaving Flows and returning keeps focus, hops and layers', async () => {
    const { session, user } = await mountApp()
    await user.click(increase())
    await user.click(head('pop:pop_a'))
    await user.click(layerButton('Population'))
    const target = flow(name.cardToPop)
    act(() => target.focus())
    await user.keyboard('{Enter}')
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'movements' } })
    expect(await screen.findByRole('listbox', { name: 'Accounts movements' })).toHaveFocus()
    await user.keyboard('8')
    expect(ui(session).section).toBe('flows')
    expect(focusText()).toBe('Focus pop · Pop A (pop_a)')
    expect(hopCount()).toBe('2')
    expect(layersPressed()).toEqual(['Money', 'Settlement', 'Population'])
    session.stop()
  })
})

// ---------------------------------------------------------------- empty, offline, world reload

describe('Flows: empty and offline (spec 60 §Empty and offline)', () => {
  it('says that no world is loaded when there is no snapshot', async () => {
    const session = newSession(createServer())
    render(
      <SessionContext.Provider value={session}>
        <Flows />
      </SessionContext.Provider>,
    )
    expect(screen.getByTestId('flows-empty')).toHaveTextContent('No world is loaded')
    expect(screen.queryByRole('group', { name: 'Hops' })).toBeNull()
    expect(nodes()).toEqual([])
    session.stop()
  })

  it('keeps the last frame while no stream is live; the hop control and the layers still work', async () => {
    const { server, session, user } = await mount()
    expect(screen.queryByTestId('flows-no-stream')).toBeNull()
    const before = { flows: flowNames(), stocks: HOP_1.map((key) => stocksOf(key)) }
    await act(async () => {
      session.exit()
      await settle()
    })
    expect(session.getState().conn).toBe('exited')
    expect(screen.getByTestId('flows-no-stream')).toHaveTextContent(
      'No live stream: this is the last frame held. Flow figures are those of tick 5, the last tick held.',
    )
    // The last frame stays visible.
    expect({ flows: flowNames(), stocks: HOP_1.map((key) => stocksOf(key)) }).toEqual(before)
    const requests = server.calls.length
    for (const control of [decrease(), increase()]) expect(control).not.toBeDisabled()
    await user.click(increase())
    expect(hopCount()).toBe('2')
    expect(nodeKeys()).toEqual(sorted(HOP_2))
    expect(flowNames('money')).toEqual(sorted([...MONEY_HOP_1, name.popToMal, name.cardToShop]))
    await user.click(decrease())
    await user.click(decrease())
    expect(nodeKeys()).toEqual(sorted(HOP_0))
    await user.click(increase())
    await user.click(layerButton('Messages'))
    expect(flowNames('messages')).toEqual(sorted([name.messageSchemeToCard, name.messageBankToRail]))
    await user.click(layerButton('Money'))
    expect(allStocks()).toEqual([])
    await user.click(head('pop:pop_a'))
    expect(focusText()).toBe('Focus pop · Pop A (pop_a)')
    expect(server.calls.length).toBe(requests)
    session.stop()
  })
})

describe('Flows: a world reload (spec 60 §Focus and hops)', () => {
  const restart = async (es: MockEventSource, snapshot: Snapshot) => {
    await emit(
      es,
      { event: 'world_restarting', seq: LAST_SEQ + 1, data: { world_generation: 1, reason: 'reload_requested' } },
      { event: 'world_restarted', seq: 1, data: { world_generation: 1, tick_id: 0, snapshot } },
      { event: 'state_snapshot', seq: 2, data: { ...snapshot, last_event_seq: 1 } },
    )
  }

  it('keeps the focus and the hop count when the focus is still in the snapshot', async () => {
    const { session, es, user } = await mount()
    await user.click(increase())
    await user.click(head('pop:pop_b'))
    await user.click(layerButton('Population'))
    await restart(es, world({ tick_id: 0, world_generation: 1, last_event_seq: 0 }))
    expect(session.getState().worldGeneration).toBe(1)
    expect(focusText()).toBe('Focus pop · Pop B (pop_b)')
    expect(hopCount()).toBe('2')
    // The layers are selectors like the others: back to their defaults.
    expect(layersPressed()).toEqual(['Money', 'Settlement'])
    // The new world has committed nothing: no flow, and nothing is called missing.
    expect(flowButtons()).toEqual([])
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    session.stop()
  })

  it('returns to the first vendor of the new snapshot when the focus is gone; the hop count stays', async () => {
    const { session, es, user } = await mount()
    await user.click(increase())
    await user.click(head('pop:pop_b'))
    const all = vendors()!
    const fresh = world({
      tick_id: 0,
      world_generation: 1,
      last_event_seq: 0,
      vendors: { v_mid: all.v_mid, v_zeta: all.v_zeta, v_alpha: all.v_alpha },
      pops: { pop_a: pops().pop_a },
    })
    await restart(es, fresh)
    expect(focusText()).toBe('Focus vendor · Mid Bank (v_mid)')
    expect(focusedNodes()).toEqual(['vendor:v_mid'])
    expect(hopCount()).toBe('2')
    session.stop()
  })
})

// ---------------------------------------------------------------- keyboard focus is brought into view

describe('Flows: a control the keyboard reaches is scrolled into view (spec 62 web.focus.ring)', () => {
  it('brings every node header, stock and flow the Tab key reaches into view, and not the region itself', async () => {
    const { session, user } = await mount()
    const scroll = stubScroll()
    // Into the diagram from the control before it: the region is a Tab stop
    // of its own and is not scrolled to.
    act(() => layerButton('Messages').focus())
    await user.tab()
    expect(region()).toHaveFocus()
    expect(scroll).not.toHaveBeenCalled()

    const controls = region().querySelectorAll('button').length
    const visited: Element[] = []
    for (let step = 1; step <= controls; step++) {
      await user.tab()
      const reached = document.activeElement as Element
      expect(screen.getByTestId('flows-canvas').contains(reached)).toBe(true)
      visited.push(reached)
      // Once per move, on the control that took focus.
      expect(scroll).toHaveBeenCalledTimes(step)
      expect(scroll.mock.contexts[step - 1]).toBe(reached)
      expect(scroll).toHaveBeenLastCalledWith(NEAREST)
    }
    expect(new Set(visited).size).toBe(controls)
    for (const control of [
      head('vendor:v_zeta'),
      stock('product:p_card', 'container0'),
      stock('pop:pop_a', 'bank_claim'),
      flow(name.popToRailUsd),
      flow(name.settledCardToScheme),
    ]) {
      expect(visited).toContain(control)
    }
    // Back with Shift+Tab: the control before the last one.
    await user.tab({ shift: true })
    expect(document.activeElement).toBe(visited[controls - 2])
    expect(scroll).toHaveBeenCalledTimes(controls + 1)
    expect(scroll.mock.contexts[controls]).toBe(visited[controls - 2])

    // Focus put on the region itself scrolls nothing.
    act(() => region().focus())
    expect(region()).toHaveFocus()
    expect(scroll).toHaveBeenCalledTimes(controls + 1)
    session.stop()
  })

  it('a mouse click does not shift the diagram; the keyboard brings a control into view again after one', async () => {
    const { session, user } = await mount()
    const scroll = stubScroll()
    // The focus node already: nothing is redrawn.
    await user.click(head('vendor:v_zeta'))
    expect(head('vendor:v_zeta')).toHaveFocus()
    await user.click(flow(name.popToRailUsd))
    expect(flow(name.popToRailUsd)).toHaveFocus()
    await user.click(stock('product:p_card', 'container0'))
    expect(stock('product:p_card', 'container0')).toHaveFocus()
    expect(scroll).not.toHaveBeenCalled()

    // Tab from the control the mouse pressed.
    await user.tab()
    expect(stock('product:p_card', 'container1')).toHaveFocus()
    expect(scroll).toHaveBeenCalledTimes(1)
    expect(scroll.mock.contexts[0]).toBe(stock('product:p_card', 'container1'))
    expect(scroll).toHaveBeenLastCalledWith(NEAREST)

    // A press on the empty canvas gives focus to the region, and Tab goes on from there.
    await user.click(screen.getByTestId('flows-canvas'))
    expect(region()).toHaveFocus()
    expect(scroll).toHaveBeenCalledTimes(1)
    await user.tab()
    expect(head('vendor:v_zeta')).toHaveFocus()
    expect(scroll).toHaveBeenCalledTimes(2)
    expect(scroll.mock.contexts[1]).toBe(head('vendor:v_zeta'))

    // The mouse presses a control, focus leaves the diagram, and Shift+Tab
    // comes back in at its last control: that move is the keyboard's.
    await user.click(stock('product:p_card', 'container0'))
    expect(scroll).toHaveBeenCalledTimes(2)
    act(() => (document.activeElement as HTMLElement).blur())
    await user.tab({ shift: true })
    const buttons = region().querySelectorAll('button')
    const last = buttons[buttons.length - 1]
    expect(last).toHaveFocus()
    expect(scroll).toHaveBeenCalledTimes(3)
    expect(scroll.mock.contexts[2]).toBe(last)
    session.stop()
  })

  it('leaves the diagram where it is when the browser says the focus is not the keyboard\'s', async () => {
    const { session, user } = await mount()
    const scroll = stubScroll()
    // jsdom matches :focus-visible on every focused element. A browser does
    // not match it on a button a pointer focused: that answer is honoured.
    const matches = Element.prototype.matches
    const seen: Element[] = []
    vi.spyOn(Element.prototype, 'matches').mockImplementation(function (this: Element, selectors: string) {
      if (selectors !== ':focus-visible') return matches.call(this, selectors)
      seen.push(this)
      return false
    })
    act(() => region().focus())
    await user.tab()
    await user.tab()
    expect(head('product:p_card')).toHaveFocus()
    // The section asked about each control that took focus, and did not scroll.
    expect(seen).toHaveLength(2)
    expect(seen[0]).toBe(head('vendor:v_zeta'))
    expect(seen[1]).toBe(head('product:p_card'))
    expect(scroll).not.toHaveBeenCalled()
    session.stop()
  })

  it('moves focus and refocuses where the environment has no scrollIntoView', async () => {
    const { session, user } = await mount()
    const prototype = Element.prototype as { scrollIntoView?: unknown }
    const original = prototype.scrollIntoView
    prototype.scrollIntoView = undefined
    try {
      act(() => region().focus())
      await user.tab()
      expect(head('vendor:v_zeta')).toHaveFocus()
      await user.tab()
      await user.keyboard('{Enter}')
      expect(focusText()).toBe('Focus product · Card One (p_card)')
      expect(head('product:p_card')).toHaveFocus()
    } finally {
      prototype.scrollIntoView = original
    }
    session.stop()
  })
})

// ---------------------------------------------------------------- structure for keyboard and assistive technology

describe('Flows: structure for the keyboard and for assistive technology', () => {
  it('every node, stock, flow and control is a real button the Tab key reaches', async () => {
    const { session, user } = await mount()
    await user.click(layerButton('Messages'))
    const section = screen.getByRole('region', { name: 'Neighborhood diagram' })
    const buttons = [
      decrease(),
      increase(),
      ...['Money', 'Settlement', 'Population', 'Messages'].map(layerButton),
      ...nodes().map((el) => el.querySelector<HTMLElement>('button.flow-node-head')!),
      ...allStocks(),
      ...flowButtons(),
    ] as HTMLElement[]
    expect(flowButtons().length).toBe(MONEY_HOP_1.length + SETTLEMENT_HOP_1.length + 2)
    for (const button of buttons) {
      expect(button.tagName).toBe('BUTTON')
      expect(button).toHaveAttribute('type', 'button')
      expect(button).not.toBeDisabled()
      expect(button.tabIndex).toBe(0)
      // A button holds phrasing content, and no control inside it.
      expect(button.querySelector('div, p, button, a, input, select, [tabindex]')).toBeNull()
    }
    // Nothing else in the section acts on a click.
    expect(document.querySelectorAll('[onclick], a[href]')).toHaveLength(0)
    expect(section.querySelectorAll('button')).toHaveLength(nodes().length + allStocks().length + flowButtons().length)
    // The scroll area itself is a Tab stop, so the diagram scrolls from the keyboard.
    expect(section.tabIndex).toBe(0)

    // Tab walks them in reading order: controls, the diagram, node by node.
    act(() => (document.activeElement as HTMLElement | null)?.blur())
    const visited: Element[] = []
    for (let i = 0; i < buttons.length + 1; i++) {
      await user.tab()
      visited.push(document.activeElement as Element)
    }
    expect(visited.slice(0, 7)).toEqual([decrease(), increase(), ...['Money', 'Settlement', 'Population', 'Messages'].map(layerButton), section])
    expect(new Set(visited.slice(7))).toEqual(new Set(buttons.slice(6)))
    session.stop()
  })

  it('names every flow with both ends and the amount, every stock with its node, and hides the drawing', async () => {
    const { session } = await mount()
    for (const button of flowButtons()) {
      expect(button.getAttribute('aria-label')).toMatch(/^(Money|Settlement) flow of tick 5 from .+ \(.+\) to .+ \(.+\): [\d,.]+ [A-Z]{3} \(\d+ (transfer|payment)s?\)$/)
      expect(button).toHaveAttribute('title', button.getAttribute('aria-label'))
    }
    // A stock is named, and titled, with its kind words (handoff 96).
    const named: [HTMLElement, string][] = [
      [stock('pop:pop_a', 'cash_in_hand'), 'Stock of pop Pop A (pop_a): Cash in hand 1,200.00 USD'],
      [stock('pop:pop_a', 'bank_claim'), 'Stock of pop Pop A (pop_a): Bank claim 48,800.00 USD'],
      [stock('product:p_bank', 'container3'), 'Stock of product Bank One (p_bank): Claim of p_card · settlement 4,321.50 USD'],
      [stock('product:p_bank', 'container5'), 'Stock of product Bank One (p_bank): Custodian cash 99,000.00 USD'],
      [stock('product:p_card', 'container0'), 'Stock of product Card One (p_card): Instrument balance of pop_a 9,000.00 USD'],
      [stock('product:p_card', 'held_amount'), 'Stock of product Card One (p_card): held 265.50 USD'],
    ]
    for (const [button, spoken] of named) {
      expect(button).toHaveAccessibleName(spoken)
      expect(button).toHaveAttribute('title', spoken)
    }
    expect(head('vendor:v_zeta')).toHaveAccessibleName('vendor Zeta Issuer (v_zeta)')
    // Each node is a group; each label box says which two nodes it lies between.
    expect(screen.getByRole('group', { name: 'pop Pop A (pop_a)' })).toBe(nodeEl('pop:pop_a'))
    const box = labelOf('pop:pop_a', 'product:p_rail')!
    expect(box).toHaveAttribute('role', 'group')
    expect(box.getAttribute('aria-label')).toMatch(/^Between (Rail One \(p_rail\) and Pop A \(pop_a\)|Pop A \(pop_a\) and Rail One \(p_rail\))$/)
    // The lines are decoration: the buttons and the text carry everything.
    const svg = document.querySelector('svg')!
    expect(svg).toHaveAttribute('aria-hidden', 'true')
    expect(svg.querySelector('[tabindex], a, button, text')).toBeNull()
    session.stop()
  })

  it('renders snapshot and payload text as text only', async () => {
    const hostile = '<img src=x onerror=alert(1)>'
    const snapshot = world()
    snapshot.vendors!.v_zeta.vendor_label = hostile
    snapshot.vendors!.v_zeta.products!.p_card.product_label = '<b>Card</b>'
    // A stock label carries the holder and the claim ref of its row.
    snapshot.containers![3] = { ...snapshot.containers![3], claim_ref: '<i>own</i>' }
    const records = [rec(1, 5, 'transaction_intent_event', intent(5, 'executed', 'p_scheme', 'p_card', '<script>x</script>', money('1.00')))]
    const { session, user } = await mount({ snapshot, records })
    await user.click(layerButton('Messages'))
    expect(document.querySelector('img, b, i, script')).toBeNull()
    expect(head('vendor:v_zeta')).toHaveTextContent(hostile)
    expect(focusText()).toBe(`Focus vendor · ${hostile} (v_zeta)`)
    expect(stocksOf('product:p_bank')).toContain('Claim of p_card · <i>own</i> | 4,321.50 USD')
    expect(stock('product:p_bank', 'container3')).toHaveAccessibleName('Stock of product Bank One (p_bank): Claim of p_card · <i>own</i> 4,321.50 USD')
    expect(flowButtons('messages')[0]).toHaveTextContent('<script>x</script>')
    expect(flowButtons('messages')[0].getAttribute('aria-label')).toBe(
      'Message flow of tick 5 from Scheme One (p_scheme) to <b>Card</b> (p_card): <script>x</script> 1.00 USD (1 intent)',
    )
    session.stop()
  })

  it('shows a node whose label is its id once, and a snapshot with no vendor has nothing to focus', async () => {
    const snapshot = world()
    delete snapshot.vendors!.v_zeta.vendor_label
    const { session } = await mount({ snapshot })
    expect(focusText()).toBe('Focus vendor · v_zeta')
    expect(head('vendor:v_zeta')).toHaveAccessibleName('vendor v_zeta')
    session.stop()
    MockEventSource.reset()
    document.body.innerHTML = ''

    const empty = await serve({ snapshot: world({ vendors: {} }), records: [] })
    render(
      <SessionContext.Provider value={empty.session}>
        <Flows />
      </SessionContext.Provider>,
    )
    expect(screen.getByTestId('flows-empty')).toHaveTextContent('The snapshot carries no vendor')
    empty.session.stop()
  })
})

// ---------------------------------------------------------------- layout

interface Rect {
  left: number
  top: number
  right: number
  bottom: number
}

function rectOf(el: HTMLElement): Rect {
  const px = (value: string) => {
    expect(value).toMatch(/^-?\d+(\.\d+)?px$/)
    return Number.parseFloat(value)
  }
  const left = px(el.style.left)
  const top = px(el.style.top)
  return { left, top, right: left + px(el.style.width), bottom: top + px(el.style.height) }
}

const intersects = (a: Rect, b: Rect) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom

/** Every box of the diagram lies on the canvas, no label box covers a node
 *  box, and no two boxes of one kind overlap. */
function expectCleanLayout(): { nodeRects: Rect[]; labelRects: Rect[] } {
  const canvas = screen.getByTestId('flows-canvas')
  const width = Number.parseFloat(canvas.style.width)
  const height = Number.parseFloat(canvas.style.height)
  const nodeRects = nodes().map(rectOf)
  const labels = [...document.querySelectorAll<HTMLElement>('[data-edge-label]')]
  const labelRects = labels.map(rectOf)
  for (const rect of [...nodeRects, ...labelRects]) {
    expect(rect.left).toBeGreaterThanOrEqual(0)
    expect(rect.top).toBeGreaterThanOrEqual(0)
    expect(rect.right).toBeLessThanOrEqual(width)
    expect(rect.bottom).toBeLessThanOrEqual(height)
  }
  const svg = document.querySelector('svg')!
  expect(svg.getAttribute('width')).toBe(String(width))
  expect(svg.getAttribute('height')).toBe(String(height))
  nodeRects.forEach((a, i) => nodeRects.slice(i + 1).forEach((b) => expect(intersects(a, b)).toBe(false)))
  labelRects.forEach((a, i) => labelRects.slice(i + 1).forEach((b) => expect(intersects(a, b)).toBe(false)))
  labelRects.forEach((label, i) =>
    nodeRects.forEach((node, j) => {
      if (intersects(label, node)) throw new Error(`label ${labels[i].dataset.edgeLabel} covers node ${nodes()[j].dataset.node}`)
    }),
  )
  // A label box is as tall as the lines it lists.
  labels.forEach((label, i) => {
    const rows = label.querySelectorAll('.flow-line').length
    expect(rows).toBeGreaterThan(0)
    expect(labelRects[i].bottom - labelRects[i].top).toBe(rows * 18 + 4)
  })
  return { nodeRects, labelRects }
}

describe('Flows: the computed layout', () => {
  it('puts one column per hop distance and sizes a node by its stock rows', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    const left = (key: string) => rectOf(nodeEl(key)).left
    for (const key of HOP_2) expect(left(key) - left('vendor:v_zeta')).toBe(Number(nodeEl(key).dataset.distance) * 620)
    const heightOf = (key: string) => rectOf(nodeEl(key)).bottom - rectOf(nodeEl(key)).top
    expect(heightOf('vendor:v_zeta')).toBe(52)
    expect(heightOf('product:p_card')).toBe(52 + 4 * 20)
    expect(heightOf('pop:pop_a')).toBe(52 + 4 * 20)
    session.stop()
  })

  it.each([0, 1, 2, 3])('keeps label boxes clear of node boxes and of each other at %i hops, all layers on', async (hops) => {
    const { session, user } = await mount()
    await user.click(layerButton('Population'))
    await user.click(layerButton('Messages'))
    await user.click(decrease())
    for (let i = 0; i < hops; i++) await user.click(increase())
    expect(hopCount()).toBe(String(hops))
    const { labelRects } = expectCleanLayout()
    if (hops >= 1) expect(labelRects.length).toBeGreaterThan(3)
    session.stop()
  })

  it('keeps the label of a flow that spans two rings out of the ring between', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    // The instrument is in ring 0 and the channel in ring 2.
    expect(nodeEl('product:p_card').dataset.distance).toBe('0')
    expect(nodeEl('product:p_shop').dataset.distance).toBe('2')
    const box = labelOf('product:p_card', 'product:p_shop')!
    expect(within(box).getByRole('button')).toHaveAccessibleName(name.cardToShop)
    const rect = rectOf(box)
    const middle = HOP_2.filter((key) => nodeEl(key).dataset.distance === '1').map((key) => rectOf(nodeEl(key)))
    expect(middle).toHaveLength(5)
    // It sits in the gap beside its nearer end, left of the whole middle column.
    for (const node of middle) expect(rect.right).toBeLessThanOrEqual(node.left)
    expect(rect.left).toBeGreaterThanOrEqual(rectOf(nodeEl('product:p_card')).right)
    expectCleanLayout()
    session.stop()
  })

  it('keeps a tall label box on the canvas, and a second pair in the same gap beside it', async () => {
    // Eight currencies between the vendor (as debtor agent) and its product,
    // and as many between two products of ring 1: with Money off the nodes
    // are short, so a box centred on its line would start above the canvas.
    const currencies = ['AED', 'CHF', 'EUR', 'GBP', 'JPY', 'NOK', 'SEK', 'USD']
    let seq = 0
    const records = currencies.flatMap((currency) => [
      rec(++seq, 5, 'settlement_resolution_event', resolution(5, `inv_v_${currency}`, 'paid', money('1.00', currency), { debtor_agent_id: 'v_zeta', beneficiary_product_id: 'p_card' })),
      rec(++seq, 5, 'settlement_resolution_event', resolution(5, `inv_s_${currency}`, 'paid', money('2.00', currency), { payer_product_id: 'p_scheme', beneficiary_product_id: 'p_rail' })),
      rec(++seq, 5, 'settlement_resolution_event', resolution(5, `inv_c_${currency}`, 'paid', money('3.00', currency), { payer_product_id: 'p_card', beneficiary_product_id: 'p_scheme' })),
    ])
    const { session, user } = await mount({ records })
    await user.click(layerButton('Money'))
    expect(flowButtons('settlement')).toHaveLength(24)
    const { labelRects } = expectCleanLayout()
    expect(labelRects).toHaveLength(3)
    // The box of the two top nodes starts at the top edge, not above it.
    expect(Math.min(...labelRects.map((r) => r.top))).toBe(12)
    // Every flow of a pair is in the one box of that pair.
    expect(within(labelOf('vendor:v_zeta', 'product:p_card')!).getAllByRole('button')).toHaveLength(8)
    expect(within(labelOf('product:p_scheme', 'product:p_rail')!).getAllByRole('button')).toHaveLength(8)
    expect(within(labelOf('product:p_card', 'product:p_scheme')!).getAllByRole('button')).toHaveLength(8)
    session.stop()
  })

  it('draws one line per joined pair, ranked by the flows it carries', async () => {
    const { session, user } = await mount()
    // Structural edges at one hop: vendor–card, card–scheme, card–rail,
    // card–bank, card–pop_a, card–pop_b, bank–rail, bank–pop_a. One pair is
    // joined by flows only: pop_a–rail.
    expect(edgeRanks()).toHaveLength(9)
    const count = (rank: string) => edgeRanks().filter((r) => r === rank).length
    // Money: pop_a–rail, bank–card, card–pop_a. Settlement alone: card–scheme.
    expect(count('money')).toBe(3)
    expect(count('settlement')).toBe(1)
    expect(count('structure')).toBe(5)
    await user.click(layerButton('Money'))
    // pop_a–rail still carries a settlement flow.
    expect(count('money')).toBe(0)
    expect(count('settlement')).toBe(2)
    expect(count('structure')).toBe(7)
    await user.click(layerButton('Settlement'))
    // No flow is left: only the structural edges are drawn.
    expect(edgeRanks()).toHaveLength(8)
    expect(new Set(edgeRanks())).toEqual(new Set(['structure']))
    await user.click(layerButton('Messages'))
    // scheme–card, and bank–rail which is structural too.
    expect(count('messages')).toBe(2)
    expect(edgeRanks()).toHaveLength(8)
    session.stop()
  })
})

describe('Flows: which line a label box belongs to', () => {
  const markedPaths = () => document.querySelectorAll('path[data-marked]')
  const ends = () => sorted(nodes().filter((el) => el.hasAttribute('data-end')).map((el) => el.dataset.node ?? ''))

  it('marks the line and the two nodes of the label box under the pointer', async () => {
    const { server, session, user } = await mount()
    const requests = server.calls.length
    expect(markedPaths()).toHaveLength(0)
    expect(ends()).toEqual([])
    await user.hover(labelOf('pop:pop_a', 'product:p_rail')!)
    expect(markedPaths()).toHaveLength(1)
    expect(markedPaths()[0]).toHaveAttribute('data-edge', 'money')
    expect(ends()).toEqual(sorted(['pop:pop_a', 'product:p_rail']))
    await user.hover(labelOf('product:p_card', 'product:p_scheme')!)
    expect(markedPaths()).toHaveLength(1)
    expect(markedPaths()[0]).toHaveAttribute('data-edge', 'settlement')
    expect(ends()).toEqual(sorted(['product:p_card', 'product:p_scheme']))
    await user.unhover(labelOf('product:p_card', 'product:p_scheme')!)
    expect(markedPaths()).toHaveLength(0)
    expect(ends()).toEqual([])
    // It is where the pointer is: not session state, and nothing is asked.
    expect(session.getState().flows.focus).toBeNull()
    expect(focusedNodes()).toEqual(['vendor:v_zeta'])
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('marks them for the flow that has keyboard focus too', async () => {
    const { session, user } = await mount()
    act(() => flow(name.bankToCard).focus())
    expect(ends()).toEqual(sorted(['product:p_bank', 'product:p_card']))
    expect(markedPaths()).toHaveLength(1)
    await user.tab()
    // Focus moved to another label box, or out of the label boxes.
    expect(ends()).not.toEqual(sorted(['product:p_bank', 'product:p_card']))
    act(() => (document.activeElement as HTMLElement | null)?.blur())
    expect(markedPaths()).toHaveLength(0)
    expect(ends()).toEqual([])
    session.stop()
  })
})

// ---------------------------------------------------------------- work per notification

describe('Flows: work per stream notification', () => {
  it('rebuilds the graph only for a new snapshot, and sums the tick only when a list it reads changed', async () => {
    const buildGraph = vi.mocked(flowsModule.buildGraph)
    const tickFlows = vi.mocked(flowsModule.tickFlows)
    const { session, es, user } = await mount()
    buildGraph.mockClear()
    tickFlows.mockClear()

    // A line of a list whose layer is off (Messages reads Pipeline, Population reads Logs).
    await emit(
      es,
      { event: 'transaction_intent_event', seq: LAST_SEQ + 1, data: intent(5, 'executed', 'p_scheme', 'p_card', 'Spend-Authorization', money('1.00')) },
      { event: 'action_outcome', seq: LAST_SEQ + 2, data: outcome(5, 'Spend', 'pop_a', money('1.00')) },
      { event: 'command_ack', seq: LAST_SEQ + 3, data: { accepted: true, target_tick: 6 } },
    )
    expect(session.getState().logs.pipeline.some((line) => line.seq === LAST_SEQ + 1)).toBe(true)
    expect(buildGraph).not.toHaveBeenCalled()
    expect(tickFlows).not.toHaveBeenCalled()

    // A line of a list a layer reads: the tick is summed once more, on the same graph.
    await emit(es, { event: 'value_transfer_event', seq: LAST_SEQ + 4, data: transfer(6, 'xfer_next', { product: 'pop_a' }, { product: 'p_rail' }, money('1.00')) })
    expect(buildGraph).not.toHaveBeenCalled()
    expect(tickFlows).toHaveBeenCalledTimes(1)

    // The hop count and the focus walk the same graph.
    await user.click(increase())
    await user.click(head('product:p_card'))
    await user.click(layerButton('Messages'))
    expect(buildGraph).not.toHaveBeenCalled()

    // Only a new snapshot is a new graph.
    await emit(es, { event: 'state_snapshot', seq: LAST_SEQ + 5, data: world({ last_event_seq: LAST_SEQ + 4 }) })
    expect(buildGraph).toHaveBeenCalledTimes(1)
    session.stop()
  })
})

// ---------------------------------------------------------------- spec 62

// The stylesheet is read from disk: with `test.css` off, Vitest hands out an
// imported stylesheet as an empty string. The Node modules are loaded by a
// computed name because the project carries no Node typings.
interface NodeFs {
  readFileSync(path: string, encoding: 'utf8'): string
}
interface NodePath {
  dirname(path: string): string
  join(...parts: string[]): string
}
interface NodeUrl {
  fileURLToPath(url: string): string
}
const node = async <T,>(moduleName: string): Promise<T> => (await import(/* @vite-ignore */ `node:${moduleName}`)) as T

describe('Flows: design tokens (spec 62 §Web client tokens, the Flows line)', () => {
  /** selector → declarations of every rule that styles a `.flow-*` class. */
  async function flowRules(): Promise<Map<string, string>> {
    const fs = await node<NodeFs>('fs')
    const path = await node<NodePath>('path')
    const url = await node<NodeUrl>('url')
    const srcDir = path.dirname(path.dirname(url.fileURLToPath(import.meta.url)))
    const css = fs.readFileSync(path.join(srcDir, 'index.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    const rules = new Map<string, string>()
    for (const match of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const selector = match[1].trim().replace(/\s+/g, ' ')
      if (selector.includes('.flow-')) rules.set(selector, (rules.get(selector) ?? '') + match[2])
    }
    return rules
  }

  it('uses only panel, border, accent, text, muted and bg, and never the alert colour', async () => {
    const rules = await flowRules()
    expect(rules.size).toBeGreaterThanOrEqual(12)
    const allowed = new Set(['--color-panel', '--color-border', '--color-accent', '--color-text', '--color-muted', '--color-bg'])
    for (const [selector, body] of rules) {
      for (const token of body.matchAll(/var\((--[\w-]+)\)/g)) {
        if (!allowed.has(token[1])) throw new Error(`${selector} uses ${token[1]}`)
      }
      expect(body).not.toContain('--color-alert')
      // No colour outside the tokens: no literal colour and no named one.
      expect(body).not.toMatch(/#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(/)
      for (const declaration of body.split(';')) {
        const [property, value = ''] = declaration.split(':').map((part) => part.trim())
        if (/^(color|background|background-color|border-color|stroke|fill)$/.test(property)) {
          expect(value).toMatch(/^(var\(--color-(panel|border|accent|text|muted|bg)\)|none)$/)
        }
        // Radius stays 0.
        if (property.includes('radius')) expect(value).toBe('0')
      }
    }
  })

  it('draws nodes in panel and border, the focus node with the accent border, money in text and settlement in muted', async () => {
    const rules = await flowRules()
    const rule = (selector: string) => {
      const body = rules.get(selector)
      if (body === undefined) throw new Error(`no rule ${selector}`)
      return body
    }
    expect(rule('.flow-node')).toMatch(/background:\s*var\(--color-panel\)/)
    expect(rule('.flow-node')).toMatch(/border:\s*1px solid var\(--color-border\)/)
    expect(rule('.flow-node[data-focus]')).toMatch(/border:\s*2px solid var\(--color-accent\)/)
    expect(rule('.flow-edge-money')).toMatch(/stroke:\s*var\(--color-text\)/)
    expect(rule('.flow-edge-settlement')).toMatch(/stroke:\s*var\(--color-muted\)/)
    expect(rule('.flow-item-money')).toMatch(/color:\s*var\(--color-text\)/)
    expect(rule('.flow-item-settlement')).toMatch(/color:\s*var\(--color-muted\)/)
    // The focus ring of a control inside a node box is drawn inside it, where
    // the box does not clip it.
    expect(rule('.flow-node')).toMatch(/overflow:\s*hidden/)
    // A marked line keeps its colour; a marked end is outlined in text, so the
    // accent border stays the focus node's alone.
    expect(rule('.flow-edge[data-marked]')).not.toMatch(/stroke:/)
    expect(rule('.flow-node[data-end]')).toMatch(/outline:\s*1px solid var\(--color-text\)/)
    expect(rule('.flow-node[data-end]')).not.toMatch(/border/)
    expect(rule('.flow-node-head:focus-visible, .flow-stock:focus-visible, .flow-item:focus-visible')).toMatch(/outline-offset:\s*-2px/)
  })

  it('gives the drawing the classes those rules style', async () => {
    const { session } = await mount()
    expect(nodeEl('vendor:v_zeta')).toHaveClass('flow-node')
    expect(head('vendor:v_zeta')).toHaveClass('flow-node-head')
    expect(stock('pop:pop_a', 'cash_in_hand')).toHaveClass('flow-stock')
    for (const path of document.querySelectorAll('path[data-edge]')) {
      expect(path).toHaveClass('flow-edge', `flow-edge-${path.getAttribute('data-edge')}`)
    }
    for (const button of flowButtons()) expect(button).toHaveClass('flow-item', `flow-item-${button.dataset.flow}`)
    expect(labelOf('pop:pop_a', 'product:p_rail')).toHaveClass('flow-label')
    // The alert tone is used nowhere in the section.
    expect(document.querySelector('.tone-alert')).toBeNull()
    await waitFor(() => expect(screen.getByTestId('flows-shown')).toBeInTheDocument())
    session.stop()
  })
})
