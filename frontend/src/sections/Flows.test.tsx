// Flows section (handoff 95 criteria 2–12 and 14; spec 60 §Neighborhood flows
// with Focus and hops, Layers, Tick and missing history, Clicks, Empty and
// offline; spec 52 §Neighborhood flows; spec 62 §Web client tokens, the Flows
// line; ADR-0011). The section is rendered on a session built with the mocked
// fetch and EventSource. The ids below are fixture data of an invented world.
//
// Handoff 103 (spec 60 §Flows navigation, layout and layer names; ADR-0011
// decisions 11–16): the canvas (pan, wheel and button zoom within 0.1–2.5,
// Fit, minimap, node drag), Node gap and Layer gap, Reset layout, the layered
// layout with no overlapping boxes at hop 2 on the default world, the layer
// names Transfers and Payments with the legend, Motion, and the Flows side of
// the Focus control and of Open in Flows. The handoff 95 tests below are kept
// with Money read as Transfers and Settlement read as Payments (criterion 9).
//
// Handoff 96 criterion 9 (spec 60 §Container kinds, the last Links bullet): a
// stock carries the kind words of Accounts / Balances, and a Pop's
// cash-in-hand and bank-claim stocks open their Balances rows.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { popCashTarget, popClaimTarget, rowKey } from '../containers'
import { filterKey } from '../filters'
import * as flowsModule from '../flows'
import { SCOPE_ALL } from '../scope'
import { SessionContext } from '../session/context'
import { LINE_CAP } from '../session/session'
import type { Session } from '../session/session'
import { defaultWorld } from '../test/defaultWorld'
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
/** The focus as the diagram shows it: the spoken name of the node drawn as the focus. */
const focusName = () => {
  const drawn = nodes().filter((el) => el.hasAttribute('data-focus'))
  expect(drawn).toHaveLength(1)
  return drawn[0].querySelector('button.flow-node-head')?.getAttribute('aria-label')
}
/** The `Focus` control (the combobox of `FocusPicker`). */
const focusBox = () => screen.getByRole<HTMLInputElement>('combobox', { name: 'Focus' })
const LAYER_NAMES = ['Transfers', 'Payments', 'Population', 'Messages']
const hopCount = () => screen.getByTestId('flows-hops').textContent
const hopGroup = () => screen.getByRole('group', { name: 'Hops' })
const decrease = () => within(hopGroup()).getByRole('button', { name: 'Decrease hops' })
const increase = () => within(hopGroup()).getByRole('button', { name: 'Increase hops' })
const layerButton = (name: string) => within(screen.getByRole('group', { name: 'Layers' })).getByRole('button', { name })
const layersPressed = () => LAYER_NAMES.filter((name) => layerButton(name).getAttribute('aria-pressed') === 'true')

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
const layerEl = () => screen.getByTestId('flows-canvas')
const flowsOf = (session: Session) => session.getState().flows
const viewOf = (session: Session) => flowsOf(session).view

/** The pan and the zoom the layer is drawn at, read from its transform. */
function drawnView(): { x: number; y: number; zoom: number } {
  const match = /^translate\((-?[\d.e+-]+)px, (-?[\d.e+-]+)px\) scale\((-?[\d.e+-]+)\)$/.exec(layerEl().style.transform)
  if (!match) throw new Error(`the layer is not drawn at a pan and a zoom: ${layerEl().style.transform}`)
  return { x: Number(match[1]), y: Number(match[2]), zoom: Number(match[3]) }
}

/** The layer is drawn at that view. (jsdom writes a transform with six
 *  significant digits, so the comparison is to a hundredth of a pixel.) */
function expectDrawnAt(view: { x: number; y: number; zoom: number }): void {
  const drawn = drawnView()
  expect(Math.abs(drawn.x - view.x)).toBeLessThan(0.01)
  expect(Math.abs(drawn.y - view.y)).toBeLessThan(0.01)
  expect(Math.abs(drawn.zoom - view.zoom)).toBeLessThan(0.0001)
}

/** The size jsdom reports for every element is 0: the canvas then reads its
 *  viewport as this (`FIT_FALLBACK` of flows.ts). */
const FALLBACK = { width: 1200, height: 700 }

/** Gives the canvas viewport a size, as a browser would. Undone after the test. */
function sizeViewport(width: number, height: number): void {
  const sized = (el: Element) => el.classList.contains('flow-viewport')
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockImplementation(function (this: Element) {
    return sized(this) ? width : 0
  })
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockImplementation(function (this: Element) {
    return sized(this) ? height : 0
  })
}

const canvasButton = (name: string) => within(screen.getByRole('group', { name: 'Canvas' })).getByRole('button', { name })
const gapBox = (name: 'Node gap' | 'Layer gap') => screen.getByRole<HTMLInputElement>('spinbutton', { name })
const motionButton = () => screen.getByRole('button', { name: 'Motion' })
const resetButton = () => screen.getByRole('button', { name: 'Reset layout' })
const minimap = () => screen.getByTestId('flows-minimap')
const marks = () => [...document.querySelectorAll<HTMLElement>('[data-mark]')]
/** `layer from>to` of every mark drawn, sorted. */
const markNames = () => sorted(marks().map((el) => `${el.dataset.mark} ${el.dataset.from}>${el.dataset.to}`))

/** One pointer gesture: press on `target`, move through `path` (screen
 *  pixels from the press), release. Moves and the release reach the window,
 *  as they do when the pointer has left the element. */
function drag(target: Element, path: [number, number][], from: [number, number] = [400, 300]): void {
  act(() => {
    fireEvent.pointerDown(target, { button: 0, pointerId: 1, clientX: from[0], clientY: from[1] })
  })
  for (const [dx, dy] of path) {
    act(() => {
      fireEvent.pointerMove(window, { pointerId: 1, clientX: from[0] + dx, clientY: from[1] + dy })
    })
  }
  const [dx, dy] = path[path.length - 1] ?? [0, 0]
  act(() => {
    fireEvent.pointerUp(window, { pointerId: 1, clientX: from[0] + dx, clientY: from[1] + dy })
  })
}

function wheel(deltaY: number, at: [number, number] = [0, 0], init: WheelEventInit = {}): WheelEvent {
  const event = new WheelEvent('wheel', { deltaY, clientX: at[0], clientY: at[1], bubbles: true, cancelable: true, ...init })
  act(() => {
    region().dispatchEvent(event)
  })
  return event
}

const name = {
  popToRailUsd: 'Transfers flow of tick 5 from Pop A (pop_a) to Rail One (p_rail): 180.25 USD (3 transfers)',
  popToRailEur: 'Transfers flow of tick 5 from Pop A (pop_a) to Rail One (p_rail): 7.00 EUR (1 transfer)',
  railToPop: 'Transfers flow of tick 5 from Rail One (p_rail) to Pop A (pop_a): 20.00 USD (1 transfer)',
  bankToCard: 'Transfers flow of tick 5 from Bank One (p_bank) to Card One (p_card): 75.00 USD (1 transfer)',
  cardToPop: 'Transfers flow of tick 5 from Card One (p_card) to Pop A (pop_a): 75.00 USD (1 transfer)',
  popToMal: 'Transfers flow of tick 5 from Pop B (pop_b) to Market At Large (MAL_X): 40.00 USD (1 transfer)',
  cardToShop: 'Transfers flow of tick 5 from Card One (p_card) to Shop Channel (p_shop): 5.00 USD (1 transfer)',
  settledCardToScheme: 'Payments flow of tick 5 from Card One (p_card) to Scheme One (p_scheme): 50.00 USD (2 payments)',
  settledPopToRail: 'Payments flow of tick 5 from Pop A (pop_a) to Rail One (p_rail): 100.00 USD (1 payment)',
  messageSchemeToCard: 'Message flow of tick 5 from Scheme One (p_scheme) to Card One (p_card): Spend-Authorization 20.00 USD (2 intents)',
  messageBankToRail: 'Message flow of tick 5 from Bank One (p_bank) to Rail One (p_rail): Load-Funding 30.00 USD (1 intent)',
}
const TRANSFERS_HOP_1 = sorted([name.popToRailUsd, name.popToRailEur, name.railToPop, name.bankToCard, name.cardToPop])
const PAYMENTS_HOP_1 = sorted([name.settledCardToScheme, name.settledPopToRail])

beforeEach(() => MockEventSource.reset())

// ---------------------------------------------------------------- criterion 2

describe('Flows: first focus and hop count (handoff 95 criterion 2)', () => {
  it('focuses the first vendor in snapshot order, not the first in sort order, at one hop', async () => {
    const { session } = await mount()
    // `v_zeta` is the first key of `vendors`; `v_acq` and `v_alpha` sort before it.
    expect(focusName()).toBe('vendor Zeta Issuer (v_zeta)')
    expect(focusedNodes()).toEqual(['vendor:v_zeta'])
    expect(pressedHeads()).toEqual(['vendor:v_zeta'])
    expect(hopCount()).toBe('1')
    // The Focus control shows it too (its entries are tested with the control).
    expect(focusBox().value).toContain('v_zeta')
    expect(flowsOf(session)).toEqual({
      focus: null,
      hops: 1,
      layers: { money: true, settlement: true, population: false, messages: false },
      gaps: { node: 48, layer: 160 },
      motion: true,
      dragged: {},
      // The first view is fitted (tested with the canvas below).
      view: viewOf(session),
      fitPending: false,
    })
    session.stop()
  })

  it('follows the snapshot order of another world', async () => {
    const all = vendors()!
    const { session } = await mount({ snapshot: world({ vendors: { v_mid: all.v_mid, v_alpha: all.v_alpha, v_zeta: all.v_zeta } }) })
    expect(focusName()).toBe('vendor Mid Bank (v_mid)')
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
    for (const button of [decrease(), increase(), layerButton('Transfers')]) expect(button).toHaveClass('btn')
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
      expect(focusName()).toBe('vendor Zeta Issuer (v_zeta)')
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
    // The first Tab stop of the section is the Focus control, the next the
    // decrease control.
    await user.tab()
    expect(focusBox()).toHaveFocus()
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
    expect(focusName()).toBe('product Rail One (p_rail)')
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
        'Transfers flow of tick 5 from Bank One (p_bank) to Rail One (p_rail): 30.00 USD (1 transfer)',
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
    expect(focusName()).toBe('pop Pop B (pop_b)')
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
    expect(focusName()).toBe('MAL Market At Large (MAL_X)')
    expect(nodeKeys()).toEqual(sorted(['mal:MAL_X', 'pop:pop_a', 'pop:pop_b']))
    session.stop()
  })

  it('works from the keyboard, and focus stays on the node header after the redraw', async () => {
    const { server, session, user } = await mount()
    const requests = server.calls.length
    act(() => canvasButton('Fit').focus())
    // The first node of the diagram, then the next one: a vendor lists no stock.
    await user.tab()
    expect(head('vendor:v_zeta')).toHaveFocus()
    await user.tab()
    expect(head('product:p_card')).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(focusName()).toBe('product Card One (p_card)')
    expect(pressedHeads()).toEqual(['product:p_card'])
    expect(head('product:p_card')).toHaveFocus()
    // Space too, on a node that moves to another layer.
    act(() => head('pop:pop_a').focus())
    await user.keyboard(' ')
    expect(focusName()).toBe('pop Pop A (pop_a)')
    expect(nodeEl('pop:pop_a').dataset.distance).toBe('0')
    expect(head('pop:pop_a')).toHaveFocus()
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('pressing the focus again fits the view again and changes nothing else', async () => {
    const { server, session, user } = await mount()
    await user.click(head('product:p_card'))
    const before = flowsOf(session)
    const shown = nodeKeys()
    const requests = server.calls.length
    // The operator pans and zooms away, then presses the focus node.
    act(() => session.setFlowView({ x: before.view.x - 900, y: before.view.y + 350, zoom: 2 }))
    expect(viewOf(session)).not.toEqual(before.view)
    await user.click(head('product:p_card'))
    expect(flowsOf(session)).toEqual(before)
    expectDrawnAt(before.view)
    expect(focusName()).toBe('product Card One (p_card)')
    expect(nodeKeys()).toEqual(shown)
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('fits the view on a refocus; a new tick, a layer toggle and a hop change that adds no node keep the pan and the zoom', async () => {
    const { session, es, user } = await mount()
    await user.click(increase())
    // A node two layers to the right of the focus.
    expect(nodeEl('mal:MAL_X').dataset.distance).toBe('2')
    const away = { x: -777, y: 123, zoom: 0.5 }
    act(() => session.setFlowView(away))
    await user.click(head('mal:MAL_X'))
    expect(focusedNodes()).toEqual(['mal:MAL_X'])
    expect(nodeEl('mal:MAL_X').dataset.distance).toBe('0')
    expect(head('mal:MAL_X')).toHaveFocus()
    // The refocus fitted the view: every drawn node is inside the viewport.
    expect(viewOf(session)).not.toEqual(away)
    expect(flowsOf(session).fitPending).toBe(false)
    expectAllInView()

    // From here the operator's pan and zoom are kept.
    act(() => session.setFlowView(away))
    // A new tick.
    await emit(es, { event: 'state_snapshot', seq: LAST_SEQ + 1, data: world({ tick_id: 6, simulation_date: '2030-03-07', last_event_seq: LAST_SEQ }) })
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('tick 6')
    expect(viewOf(session)).toEqual(away)
    // Every layer, off and on.
    for (const layer of [...LAYER_NAMES, ...LAYER_NAMES]) await user.click(layerButton(layer))
    expect(viewOf(session)).toEqual(away)
    // A lower hop count removes nodes and adds none.
    await user.click(decrease())
    expect(hopCount()).toBe('1')
    expect(viewOf(session)).toEqual(away)
    expectDrawnAt(away)
    // MAL reaches every node it reaches at all within four hops: a fifth adds none.
    for (let i = 0; i < 3; i++) await user.click(increase())
    expect(hopCount()).toBe('4')
    act(() => session.setFlowView(away))
    const shown = nodeKeys()
    await user.click(increase())
    expect(hopCount()).toBe('5')
    expect(nodeKeys()).toEqual(shown)
    expect(viewOf(session)).toEqual(away)
    expect(focusedNodes()).toEqual(['mal:MAL_X'])

    // The next refocus fits again.
    await user.click(head('pop:pop_b'))
    expect(viewOf(session)).not.toEqual(away)
    expectAllInView()
    session.stop()
  })

  it('fits the view when a hop change adds a node, so the added node is on screen', async () => {
    const { session, user } = await mount()
    const away = { x: -5000, y: -3000, zoom: 2.5 }
    act(() => session.setFlowView(away))
    const before = nodeKeys().length
    await user.click(increase())
    expect(nodeKeys().length).toBeGreaterThan(before)
    expect(viewOf(session)).not.toEqual(away)
    expectAllInView()
    session.stop()
  })
})

// ---------------------------------------------------------------- criterion 8

describe('Flows: layers (handoff 95 criterion 8)', () => {
  it('starts with Money and Settlement on, Population and Messages off', async () => {
    const { session } = await mount()
    expect(layersPressed()).toEqual(['Transfers', 'Payments'])
    expect(flowNames('money')).toEqual(TRANSFERS_HOP_1)
    expect(flowNames('settlement')).toEqual(PAYMENTS_HOP_1)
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
    for (const layer of [...LAYER_NAMES, ...LAYER_NAMES]) {
      const was = layerButton(layer).getAttribute('aria-pressed')
      await user.click(layerButton(layer))
      expect(layerButton(layer)).toHaveAttribute('aria-pressed', was === 'true' ? 'false' : 'true')
      expect(focusName()).toBe('product Card One (p_card)')
      expect(hopCount()).toBe('2')
      expect(nodeKeys()).toEqual(shown)
    }
    expect(layersPressed()).toEqual(['Transfers', 'Payments'])
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('with Money off no stock and no money flow is listed; the other layers stay', async () => {
    const { session, user } = await mount()
    await user.click(layerButton('Transfers'))
    expect(allStocks()).toEqual([])
    expect(flowNames('money')).toEqual([])
    expect(flowNames('settlement')).toEqual(PAYMENTS_HOP_1)
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    await user.click(layerButton('Transfers'))
    expect(flowNames('money')).toEqual(TRANSFERS_HOP_1)
    expect(stocksOf('pop:pop_a')).toHaveLength(4)
    session.stop()
  })

  it('with Settlement off no settlement flow is listed', async () => {
    const { session, user } = await mount()
    await user.click(layerButton('Payments'))
    expect(flowNames('settlement')).toEqual([])
    expect(flowNames('money')).toEqual(TRANSFERS_HOP_1)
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
    expect(flowNames('money')).toEqual(TRANSFERS_HOP_1)
    expect(flowNames('settlement')).toEqual(PAYMENTS_HOP_1)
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
    expect(flow('Transfers flow of tick 5 from Pop A (pop_a) to Rail One (p_rail): 180.250 USD (3 transfers)')).toHaveTextContent('transfer 180.250 USD')
    expect(flow('Payments flow of tick 5 from Card One (p_card) to Scheme One (p_scheme): 50.000 USD (2 payments)')).toBeInTheDocument()
    session.stop()
  })

  it('a money-flow figure is the sum of the tick-5 transfers between the two ends, each direction and currency apart', async () => {
    const { session } = await mount()
    expect(flowNames('money')).toEqual(TRANSFERS_HOP_1)
    // 100.00 + 50.25 + 30.00 (the Pop's claim at the bank is the Pop's end).
    expect(flow(name.popToRailUsd)).toHaveTextContent('transfer 180.25 USD')
    expect(flow(name.railToPop)).toHaveTextContent('transfer 20.00 USD')
    expect(flow(name.popToRailEur)).toHaveTextContent('transfer 7.00 EUR')
    // One label box for the pair lists every flow between the two.
    const box = labelOf('pop:pop_a', 'product:p_rail')!
    expect(sorted(within(box).getAllByRole('button').map((b) => b.getAttribute('aria-label') ?? ''))).toEqual(
      sorted([name.popToRailUsd, name.popToRailEur, name.railToPop, name.settledPopToRail]),
    )
    // Both ends as holder rows: the issuer's claim to the Pop's row. Its
    // backing cash is a transfer of its own, between the two products.
    expect(flow(name.cardToPop)).toHaveTextContent('transfer 75.00 USD')
    expect(flow(name.bankToCard)).toHaveTextContent('transfer 75.00 USD')
    // A transfer whose two ends are one node, and one with a null end, draw nothing.
    expect(document.body).not.toHaveTextContent('11.00')
    expect(labelOf('product:p_bank', 'product:p_rail')).toBeNull()
    session.stop()
  })

  it('a settlement figure is the sum of the paid resolutions of the tick between payer and creditor', async () => {
    const { session } = await mount()
    expect(flowNames('settlement')).toEqual(PAYMENTS_HOP_1)
    // 42.10 + 7.90: the failed 333.00 and the 1000.00 of tick 4 are not in it.
    expect(flow(name.settledCardToScheme)).toHaveTextContent('payment 50.00 USD')
    expect(flow(name.settledPopToRail)).toHaveTextContent('payment 100.00 USD')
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
    expect(notice).toHaveTextContent('The flows of tick 5 are not held in this window (Transfers, Payments), so they are not drawn.')
    expect(notice).toHaveAttribute('role', 'status')
    expect(notice).not.toHaveClass('tone-alert')
    expect(flowButtons()).toEqual([])
    // Stocks and structural edges still show.
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    expect(stocksOf('pop:pop_a')).toHaveLength(4)
    expect(edgeRanks().length).toBeGreaterThan(0)
    expect(new Set(edgeRanks())).toEqual(new Set(['structure']))
    // The statement names the layers that are on.
    await user.click(layerButton('Payments'))
    await user.click(layerButton('Messages'))
    expect(screen.getByTestId('flows-not-held')).toHaveTextContent('(Transfers, Messages)')
    await user.click(layerButton('Transfers'))
    await user.click(layerButton('Messages'))
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    // Population on: the link counts are snapshot figures and still show; the
    // absorbed amount is a flow of the tick and does not.
    await user.click(layerButton('Population'))
    await user.click(increase())
    expect(screen.getByTestId('flows-not-held')).toHaveTextContent('(Population)')
    expect(populationLines()).toEqual(sorted(['onboarded 420', 'active 400', 'onboarded 77', 'active 70']))
    await user.click(layerButton('Transfers'))
    await user.click(layerButton('Payments'))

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
    expect(flowNames()).toEqual(['Transfers flow of tick 6 from Pop A (pop_a) to Rail One (p_rail): 66.00 USD (1 transfer)'])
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
    expect(screen.getByTestId('flows-not-held')).toHaveTextContent('The flows of tick 5 are not held in this window (Transfers), so they are not drawn.')
    expect(flowNames('money')).toEqual([])
    // Not a partial sum of the lines that are left.
    expect(document.body).not.toHaveTextContent('2,000.00')
    // Books still holds the whole tick.
    expect(flowNames('settlement')).toEqual(PAYMENTS_HOP_1)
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
    expect(before.flows).toHaveLength(TRANSFERS_HOP_1.length + PAYMENTS_HOP_1.length + 2)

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
        'Transfers flow of tick 6 from Pop A (pop_a) to Rail One (p_rail): 999.00 USD (1 transfer)',
        'Transfers flow of tick 6 from Rail One (p_rail) to Card One (p_card): 640.00 USD (1 transfer)',
        'Payments flow of tick 6 from Card One (p_card) to Scheme One (p_scheme): 13.00 USD (1 payment)',
        'Message flow of tick 6 from Scheme One (p_scheme) to Card One (p_card): Spend-Clearing 9.00 USD (1 intent)',
      ]),
    )
    expect(stocksOf('pop:pop_a')[0]).toBe('Cash in hand | 201.00 USD')
    // The operator's view is kept across the tick.
    expect(focusName()).toBe('vendor Zeta Issuer (v_zeta)')
    expect(hopCount()).toBe('1')
    expect(layersPressed()).toEqual(LAYER_NAMES)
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
    const toFocus = 'Transfers flow of tick 5 from Bank One (p_bank) to Rail One (p_rail): 30.00 USD (1 transfer)'
    await user.click(flow(toFocus))
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'movements' } })
    expect(await screen.findByRole('listbox', { name: 'Accounts movements' })).toHaveFocus()
    expect(movementFilter('Product').value).toBe('p_rail')
    expect(tickFrom().value).toBe('5')
    expect(tickTo().value).toBe('5')

    // An edge the focus is not an end of: product is All again.
    await user.keyboard('8')
    expect(focusName()).toBe('product Rail One (p_rail)')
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
    expect(focusName()).toBe('product Card One (p_card)')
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
    await user.click(flow('Transfers flow of tick 5 from Card One (p_card) to Scheme One (p_scheme): 3.25 USD (1 transfer)'))
    await screen.findByRole('listbox', { name: 'Accounts movements' })
    expectAllProducts()
    expect(listed('xfer_claim_fee')).toBe(true)
    expect(listed('xfer_old')).toBe(false)

    // One of the two summed transfers reaches the focus through a holder id:
    // the product filter would list the other one alone.
    await user.keyboard('8')
    expect(focusName()).toBe('product Card One (p_card)')
    await user.click(flow('Transfers flow of tick 5 from Card One (p_card) to Rail One (p_rail): 13.00 USD (2 transfers)'))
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
    expect(focusName()).toBe('pop Pop A (pop_a)')
    expect(hopCount()).toBe('2')
    expect(layersPressed()).toEqual(['Transfers', 'Payments', 'Population'])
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
    // The controls are still there; the Focus control has nothing to list.
    expect(focusBox()).toBeDisabled()
    expect(focusBox()).toHaveValue('')
    expect(screen.getByRole('group', { name: 'Hops' })).toBeInTheDocument()
    expect(screen.getByTestId('flows-legend')).toBeInTheDocument()
    expect(nodes()).toEqual([])
    expect(screen.queryByRole('region', { name: 'Neighborhood diagram' })).toBeNull()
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
    expect(flowNames('money')).toEqual(sorted([...TRANSFERS_HOP_1, name.popToMal, name.cardToShop]))
    await user.click(decrease())
    await user.click(decrease())
    expect(nodeKeys()).toEqual(sorted(HOP_0))
    await user.click(increase())
    await user.click(layerButton('Messages'))
    expect(flowNames('messages')).toEqual(sorted([name.messageSchemeToCard, name.messageBankToRail]))
    await user.click(layerButton('Transfers'))
    expect(allStocks()).toEqual([])
    await user.click(head('pop:pop_a'))
    expect(focusName()).toBe('pop Pop A (pop_a)')
    expect(server.calls.length).toBe(requests)
    session.stop()
  })
})

describe('Flows: a world reload (spec 60 §Focus and hops, §Unchanged)', () => {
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
    expect(focusName()).toBe('pop Pop B (pop_b)')
    expect(hopCount()).toBe('2')
    // The layers are selectors like the others: back to their defaults.
    expect(layersPressed()).toEqual(['Transfers', 'Payments'])
    // The new world has committed nothing: no flow, and nothing is called missing.
    expect(flowButtons()).toEqual([])
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    session.stop()
  })

  it('keeps the gaps and the Motion choice, clears the dropped positions and returns pan and zoom to Fit (handoff 103)', async () => {
    const { session, es, user } = await mount()
    await user.click(increase())
    await user.click(motionButton())
    act(() => {
      session.setFlowGap('node', 90)
      session.setFlowGap('layer', 300)
    })
    drag(head('pop:pop_a'), [[200, -300]])
    expect(Object.keys(flowsOf(session).dragged)).toEqual(['pop:pop_a'])
    const moved = rectOf(nodeEl('pop:pop_a'))
    const away = { x: -4000, y: -2500, zoom: 2.5 }
    act(() => session.setFlowView(away))

    await restart(es, world({ tick_id: 0, world_generation: 1, last_event_seq: 0 }))
    expect(session.getState().worldGeneration).toBe(1)
    expect(flowsOf(session)).toMatchObject({ hops: 2, gaps: { node: 90, layer: 300 }, motion: false, dragged: {}, fitPending: false })
    expect(gapBox('Node gap')).toHaveValue(90)
    expect(gapBox('Layer gap')).toHaveValue(300)
    expect(motionButton()).toHaveAttribute('aria-pressed', 'false')
    expect(resetButton()).toHaveAttribute('aria-disabled', 'true')
    // The node is placed by the layout again, and the view shows every node.
    expect(rectOf(nodeEl('pop:pop_a'))).not.toEqual(moved)
    expect(viewOf(session)).not.toEqual(away)
    expectAllInView()
    expectNoOverlap()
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
    expect(focusName()).toBe('vendor Mid Bank (v_mid)')
    expect(focusedNodes()).toEqual(['vendor:v_mid'])
    expect(hopCount()).toBe('2')
    session.stop()
  })
})

// ---------------------------------------------------------------- keyboard focus is brought into view

/** Where a control of the diagram lies on screen: its box in diagram units
 *  (the box of its node or label, and the fixed row heights), at the view. */
function screenRectOf(control: Element): Rect {
  const view = drawnView()
  let box: Rect
  const node = control.closest<HTMLElement>('[data-node]')
  if (node) {
    const whole = rectOf(node)
    if (control.hasAttribute('data-stock')) {
      const row = [...node.querySelectorAll('[data-stock]')].indexOf(control)
      box = { left: whole.left, right: whole.right, top: whole.top + 44 + row * 20, bottom: whole.top + 44 + (row + 1) * 20 }
    } else {
      box = { left: whole.left, right: whole.right, top: whole.top, bottom: whole.top + 44 }
    }
  } else {
    const label = control.closest<HTMLElement>('[data-edge-label]')
    if (!label) throw new Error('the control is neither in a node box nor in a label box')
    const whole = rectOf(label)
    let before = 0
    for (const item of label.children) {
      if (item === control) break
      before += item.querySelectorAll('.flow-line').length
    }
    const rows = control.querySelectorAll('.flow-line').length
    box = { left: whole.left, right: whole.right, top: whole.top + 2 + before * 18, bottom: whole.top + 2 + (before + rows) * 18 }
  }
  return {
    left: box.left * view.zoom + view.x,
    right: box.right * view.zoom + view.x,
    top: box.top * view.zoom + view.y,
    bottom: box.bottom * view.zoom + view.y,
  }
}

/** The control starts inside the viewport, and ends inside it when it fits. */
function expectControlInView(control: Element, size = FALLBACK): void {
  const rect = screenRectOf(control)
  expect(rect.left).toBeGreaterThanOrEqual(0)
  expect(rect.top).toBeGreaterThanOrEqual(0)
  expect(rect.left).toBeLessThan(size.width)
  expect(rect.top).toBeLessThan(size.height)
  if (rect.right - rect.left <= size.width - 24) expect(rect.right).toBeLessThanOrEqual(size.width)
  if (rect.bottom - rect.top <= size.height - 24) expect(rect.bottom).toBeLessThanOrEqual(size.height)
}

describe('Flows: a control the keyboard reaches is brought into view by panning (spec 62 web.focus.ring)', () => {
  /** Far from the diagram, and zoomed in as far as the zoom goes. */
  const AWAY = { x: 9000, y: -7000, zoom: 2.5 }

  it('pans to every node header, stock and flow the Tab key reaches, and never scrolls', async () => {
    const { session, user } = await mount()
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView')
    act(() => session.setFlowView(AWAY))
    // Into the diagram from the control before it: the region is a Tab stop
    // of its own, then the canvas controls in its corner. None of them pans.
    act(() => motionButton().focus())
    await user.tab()
    expect(region()).toHaveFocus()
    for (const control of ['Zoom out', 'Zoom in', 'Fit']) {
      await user.tab()
      expect(canvasButton(control)).toHaveFocus()
    }
    expect(viewOf(session)).toEqual(AWAY)

    const controls = layerEl().querySelectorAll('button').length
    const visited: Element[] = []
    for (let step = 1; step <= controls; step++) {
      await user.tab()
      const reached = document.activeElement as Element
      expect(layerEl().contains(reached)).toBe(true)
      visited.push(reached)
      // The view panned, at the same zoom, and the control is inside the viewport.
      expect(viewOf(session).zoom).toBe(2.5)
      expectControlInView(reached)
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
    // Back with Shift+Tab: the control before the last one, panned to as well.
    await user.tab({ shift: true })
    expect(document.activeElement).toBe(visited[controls - 2])
    expectControlInView(visited[controls - 2])

    // The canvas pans; it does not scroll, and nothing is scrolled into view.
    expect(scroll).not.toHaveBeenCalled()
    expect(region().scrollLeft).toBe(0)
    expect(region().scrollTop).toBe(0)
    // Focus put on the region itself pans nothing.
    const held = viewOf(session)
    act(() => region().focus())
    expect(region()).toHaveFocus()
    expect(viewOf(session)).toEqual(held)
    session.stop()
  })

  it('does not leave the control under the canvas controls and the minimap', async () => {
    const { session, user } = await mount()
    // The corner the zoom buttons and the minimap lie over, as the stylesheet
    // places them: 8 px in from the right and the bottom of the viewport.
    const over = { width: 8 + 222, height: 8 + 134 + 4 + 30 }
    const underCorner = (control: Element) => {
      const rect = screenRectOf(control)
      return rect.right > FALLBACK.width - over.width && rect.bottom > FALLBACK.height - over.height
    }
    // Far to the right of the viewport and below it: each control comes in
    // at the bottom right, where the corner is.
    for (const zoom of [2.5, 1, 0.4]) {
      act(() => session.setFlowView({ x: 9000, y: 8000, zoom }))
      act(() => canvasButton('Fit').focus())
      const controls = layerEl().querySelectorAll('button').length
      for (let step = 0; step < controls; step++) {
        await user.tab()
        const reached = document.activeElement as Element
        expect(layerEl().contains(reached)).toBe(true)
        expectControlInView(reached)
        expect(underCorner(reached)).toBe(false)
      }
    }
    // A control that is in the viewport and under the corner is moved out of
    // it as well, the shorter way.
    act(() => session.setFlowView({ x: 10, y: 10, zoom: 1 }))
    const first = head('vendor:v_zeta')
    const at = screenRectOf(first)
    act(() => session.setFlowView({ x: 10 + FALLBACK.width - 20 - at.right, y: 10 + FALLBACK.height - 100 - at.bottom, zoom: 1 }))
    expect(underCorner(first)).toBe(true)
    const placed = viewOf(session)
    act(() => canvasButton('Fit').focus())
    await user.tab()
    expect(first).toHaveFocus()
    expect(underCorner(first)).toBe(false)
    expectControlInView(first)
    // Upwards: less far than to the left of the corner.
    expect(viewOf(session).x).toBe(placed.x)
    expect(viewOf(session).y).toBeLessThan(placed.y)
    session.stop()
  })

  it('leaves the view alone when the control the keyboard reached is already shown', async () => {
    const { session, user } = await mount()
    // The first view is fitted: every control is in it.
    const fitted = viewOf(session)
    act(() => canvasButton('Fit').focus())
    const controls = layerEl().querySelectorAll('button').length
    for (let step = 0; step < controls; step++) await user.tab()
    expect(layerEl().contains(document.activeElement)).toBe(true)
    expect(viewOf(session)).toEqual(fitted)
    session.stop()
  })

  it('a mouse click does not shift the diagram; the keyboard brings a control into view again after one', async () => {
    const { session, user } = await mount()
    act(() => session.setFlowView(AWAY))
    await user.click(flow(name.popToRailUsd))
    expect(flow(name.popToRailUsd)).toHaveFocus()
    await user.click(stock('product:p_card', 'container0'))
    expect(stock('product:p_card', 'container0')).toHaveFocus()
    expect(viewOf(session)).toEqual(AWAY)

    // Tab from the control the mouse pressed.
    await user.tab()
    expect(stock('product:p_card', 'container1')).toHaveFocus()
    expect(viewOf(session)).not.toEqual(AWAY)
    expectControlInView(stock('product:p_card', 'container1'))

    // A press on the empty canvas gives focus to the region, and Tab goes on
    // from there: the canvas controls, then the first node.
    act(() => session.setFlowView(AWAY))
    await user.click(layerEl())
    expect(region()).toHaveFocus()
    expect(viewOf(session)).toEqual(AWAY)
    for (let i = 0; i < 4; i++) await user.tab()
    expect(head('vendor:v_zeta')).toHaveFocus()
    expectControlInView(head('vendor:v_zeta'))

    // The mouse presses a control, focus leaves the diagram, and Shift+Tab
    // comes back in at its last control: that move is the keyboard's.
    act(() => session.setFlowView(AWAY))
    await user.click(stock('product:p_card', 'container0'))
    expect(viewOf(session)).toEqual(AWAY)
    act(() => (document.activeElement as HTMLElement).blur())
    await user.tab({ shift: true })
    const buttons = region().querySelectorAll('button')
    const last = buttons[buttons.length - 1]
    expect(last).toHaveFocus()
    expectControlInView(last)
    session.stop()
  })

  it('leaves the diagram where it is when the browser says the focus is not the keyboard\'s', async () => {
    const { session, user } = await mount()
    act(() => session.setFlowView(AWAY))
    // jsdom matches :focus-visible on every focused element. A browser does
    // not match it on a button a pointer focused: that answer is honoured.
    const matches = Element.prototype.matches
    const seen: Element[] = []
    vi.spyOn(Element.prototype, 'matches').mockImplementation(function (this: Element, selectors: string) {
      if (selectors !== ':focus-visible') return matches.call(this, selectors)
      seen.push(this)
      return false
    })
    act(() => canvasButton('Fit').focus())
    await user.tab()
    await user.tab()
    expect(head('product:p_card')).toHaveFocus()
    // The section asked about each control of the diagram that took focus, and did not pan.
    expect(seen).toEqual([head('vendor:v_zeta'), head('product:p_card')])
    expect(viewOf(session)).toEqual(AWAY)
    session.stop()
  })

  it('does not scroll: a scroll the browser made is undone, and the picture stays where it was', async () => {
    const { session, user } = await mount()
    const fitted = viewOf(session)
    // Any scroll of the clipped box (a find in the page) is folded into the view.
    region().scrollLeft = 40
    region().scrollTop = 25
    act(() => {
      fireEvent.scroll(region())
    })
    expect(region().scrollLeft).toBe(0)
    expect(region().scrollTop).toBe(0)
    expect(viewOf(session)).toEqual({ zoom: fitted.zoom, x: fitted.x - 40, y: fitted.y - 25 })
    expectDrawnAt(viewOf(session))
    // A scroll event with nothing scrolled changes nothing.
    const folded = viewOf(session)
    act(() => {
      fireEvent.scroll(region())
    })
    expect(viewOf(session)).toEqual(folded)

    // A browser scrolls the clipped box to the control the keyboard focuses.
    // The canvas undoes that and pans by its own reckoning instead.
    act(() => session.setFlowView(AWAY))
    act(() => canvasButton('Fit').focus())
    region().scrollLeft = 333
    region().scrollTop = 222
    await user.tab()
    expect(head('vendor:v_zeta')).toHaveFocus()
    expect(region().scrollLeft).toBe(0)
    expect(region().scrollTop).toBe(0)
    expectControlInView(head('vendor:v_zeta'))
    session.stop()
  })
})

// ---------------------------------------------------------------- structure for keyboard and assistive technology

describe('Flows: structure for the keyboard and for assistive technology', () => {
  it('every node, stock, flow and control is a real button the Tab key reaches', async () => {
    const { session, user } = await mount()
    await user.click(layerButton('Messages'))
    const section = screen.getByRole('region', { name: 'Neighborhood diagram' })
    const bar = [decrease(), increase(), ...LAYER_NAMES.map(layerButton), resetButton(), motionButton()]
    const onCanvas = ['Zoom out', 'Zoom in', 'Fit'].map(canvasButton)
    const buttons = [
      ...bar,
      ...onCanvas,
      ...nodes().map((el) => el.querySelector<HTMLElement>('button.flow-node-head')!),
      ...allStocks(),
      ...flowButtons(),
    ] as HTMLElement[]
    expect(flowButtons().length).toBe(TRANSFERS_HOP_1.length + PAYMENTS_HOP_1.length + 2)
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
    expect(section.querySelectorAll('button')).toHaveLength(onCanvas.length + nodes().length + allStocks().length + flowButtons().length)
    // The canvas itself is a Tab stop, so the diagram pans and zooms from the keyboard.
    expect(section.tabIndex).toBe(0)
    // The other controls of the bar are text boxes, each with its name.
    const boxes = [focusBox(), gapBox('Node gap'), gapBox('Layer gap')]
    for (const box of boxes) {
      expect(box.tagName).toBe('INPUT')
      expect(box).not.toBeDisabled()
    }
    // The minimap is a picture with a name; it is worked by the pointer.
    expect(screen.getByRole('img', { name: 'Minimap' })).toBe(minimap())

    // Tab walks them in reading order: the controls, the canvas and the
    // controls in its corner, then the diagram node by node.
    act(() => (document.activeElement as HTMLElement | null)?.blur())
    const visited: Element[] = []
    const stops = buttons.length + boxes.length + 1
    for (let i = 0; i < stops; i++) {
      await user.tab()
      visited.push(document.activeElement as Element)
    }
    const inBar = [focusBox(), decrease(), increase(), ...LAYER_NAMES.map(layerButton), gapBox('Node gap'), gapBox('Layer gap'), resetButton(), motionButton()]
    expect(visited.slice(0, inBar.length + 4)).toEqual([...inBar, section, ...onCanvas])
    expect(new Set(visited.slice(inBar.length + 4))).toEqual(new Set(buttons.slice(bar.length + onCanvas.length)))
    session.stop()
  })

  it('names every flow with both ends and the amount, every stock with its node, and hides the drawing', async () => {
    const { session } = await mount()
    for (const button of flowButtons()) {
      expect(button.getAttribute('aria-label')).toMatch(/^(Transfers|Payments) flow of tick 5 from .+ \(.+\) to .+ \(.+\): [\d,.]+ [A-Z]{3} \(\d+ (transfer|payment)s?\)$/)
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
    const svg = layerEl().querySelector('svg')!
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
    expect(focusName()).toBe(`vendor ${hostile} (v_zeta)`)
    expect(focusBox().value).toContain(hostile)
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
    expect(focusName()).toBe('vendor v_zeta')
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

// ---------------------------------------------------------------- handoff 103: the canvas

describe('Flows: the canvas zooms within 0.1–2.5 (handoff 103 criterion 3)', () => {
  /** The diagram point drawn under a point of the viewport. */
  const under = (view: { x: number; y: number; zoom: number }, at: [number, number]) => ({
    x: (at[0] - view.x) / view.zoom,
    y: (at[1] - view.y) / view.zoom,
  })

  it('the wheel zooms about the pointer, and the page does not scroll under it', async () => {
    const { server, session } = await mount()
    const requests = server.calls.length
    const before = viewOf(session)
    const at: [number, number] = [310, 205]
    const held = under(before, at)

    const inward = wheel(-120, at)
    // The canvas takes the wheel: the page behind it does not scroll.
    expect(inward.defaultPrevented).toBe(true)
    const closer = viewOf(session)
    expect(closer.zoom).toBeGreaterThan(before.zoom)
    expectDrawnAt(closer)
    // The point of the diagram under the pointer is still under it.
    expect(under(closer, at).x).toBeCloseTo(held.x, 6)
    expect(under(closer, at).y).toBeCloseTo(held.y, 6)

    // The same travel back is the same zoom again.
    wheel(120, at)
    expect(viewOf(session).zoom).toBeCloseTo(before.zoom, 9)
    expect(viewOf(session).x).toBeCloseTo(before.x, 6)
    expect(viewOf(session).y).toBeCloseTo(before.y, 6)
    wheel(120, at)
    expect(viewOf(session).zoom).toBeLessThan(before.zoom)
    expectDrawnAt(viewOf(session))
    // The focus, the hop count and the drawing are untouched, and nothing is asked.
    expect(focusedNodes()).toEqual(['vendor:v_zeta'])
    expect(hopCount()).toBe('1')
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('the wheel stops at 2.5 and at 0.1', async () => {
    const { session } = await mount()
    const seen: number[] = []
    for (let i = 0; i < 40; i++) {
      wheel(-400, [600, 350])
      seen.push(viewOf(session).zoom)
    }
    expect(Math.max(...seen)).toBe(2.5)
    expect(viewOf(session).zoom).toBe(2.5)
    expect(drawnView().zoom).toBe(2.5)
    // At the bound the wheel changes nothing at all.
    const atMax = session.getState()
    wheel(-400, [100, 100])
    expect(session.getState()).toBe(atMax)

    seen.length = 0
    for (let i = 0; i < 80; i++) {
      wheel(400, [600, 350])
      seen.push(viewOf(session).zoom)
    }
    expect(Math.min(...seen)).toBe(0.1)
    expect(viewOf(session).zoom).toBe(0.1)
    expect(drawnView().zoom).toBe(0.1)
    const atMin = session.getState()
    wheel(400, [100, 100])
    expect(session.getState()).toBe(atMin)

    // A pinch (the browser sends a wheel with Ctrl) and a wheel that reports
    // lines are held to the same bounds.
    for (let i = 0; i < 40; i++) wheel(-50, [0, 0], { ctrlKey: true })
    expect(viewOf(session).zoom).toBe(2.5)
    for (let i = 0; i < 80; i++) wheel(30, [0, 0], { deltaMode: 1 })
    expect(viewOf(session).zoom).toBe(0.1)
    session.stop()
  })

  it('Zoom in and Zoom out step about the middle of the viewport and stop at the bounds', async () => {
    sizeViewport(1000, 600)
    const { server, session, user } = await mount()
    const requests = server.calls.length
    const zoomIn = canvasButton('Zoom in')
    const zoomOut = canvasButton('Zoom out')
    const shownZoom = () => screen.getByTestId('flows-zoom').textContent
    const middle: [number, number] = [500, 300]

    const before = viewOf(session)
    const held = under(before, middle)
    await user.click(zoomIn)
    expect(viewOf(session).zoom).toBeCloseTo(before.zoom * 1.25, 9)
    expect(under(viewOf(session), middle).x).toBeCloseTo(held.x, 6)
    expect(under(viewOf(session), middle).y).toBeCloseTo(held.y, 6)
    expectDrawnAt(viewOf(session))
    await user.click(zoomOut)
    expect(viewOf(session).zoom).toBeCloseTo(before.zoom, 9)
    expect(under(viewOf(session), middle).x).toBeCloseTo(held.x, 6)

    for (let i = 0; i < 20; i++) await user.click(zoomIn)
    expect(viewOf(session).zoom).toBe(2.5)
    expect(shownZoom()).toBe('250%')
    // aria-disabled, not disabled: the button keeps the keyboard focus.
    expect(zoomIn).toHaveAttribute('aria-disabled', 'true')
    expect(zoomIn).not.toBeDisabled()
    expect(zoomIn).toHaveFocus()
    expect(zoomOut).toHaveAttribute('aria-disabled', 'false')
    const atMax = session.getState()
    await user.click(zoomIn)
    await user.keyboard('{Enter}')
    expect(session.getState()).toBe(atMax)

    for (let i = 0; i < 30; i++) await user.click(zoomOut)
    expect(viewOf(session).zoom).toBe(0.1)
    expect(shownZoom()).toBe('10%')
    expect(zoomOut).toHaveAttribute('aria-disabled', 'true')
    expect(zoomOut).toHaveFocus()
    expect(zoomIn).toHaveAttribute('aria-disabled', 'false')
    const atMin = session.getState()
    await user.click(zoomOut)
    expect(session.getState()).toBe(atMin)
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('on the focused canvas the arrow keys pan and + and - zoom; a digit still switches the section', async () => {
    const { session, user } = await mountApp()
    act(() => region().focus())
    const start = viewOf(session)
    // An arrow shows what lies that way: the picture moves the other way.
    await user.keyboard('{ArrowRight}')
    expect(viewOf(session)).toEqual({ ...start, x: start.x - 48 })
    await user.keyboard('{ArrowLeft}{ArrowLeft}')
    expect(viewOf(session)).toEqual({ ...start, x: start.x + 48 })
    await user.keyboard('{ArrowDown}')
    expect(viewOf(session)).toEqual({ ...start, x: start.x + 48, y: start.y - 48 })
    await user.keyboard('{ArrowUp}{ArrowRight}')
    expect(viewOf(session)).toEqual(start)
    expectDrawnAt(start)
    await user.keyboard('+')
    expect(viewOf(session).zoom).toBeCloseTo(start.zoom * 1.25, 9)
    await user.keyboard('=')
    expect(viewOf(session).zoom).toBeCloseTo(start.zoom * 1.25 * 1.25, 9)
    await user.keyboard('--')
    expect(viewOf(session).zoom).toBeCloseTo(start.zoom, 9)
    expect(region()).toHaveFocus()
    // Digits are not the canvas's: `1`–`8` switch sections, and move nothing.
    const held = viewOf(session)
    await user.keyboard('8')
    expect(ui(session).section).toBe('flows')
    expect(region()).toHaveFocus()
    expect(viewOf(session)).toEqual(held)
    await user.keyboard('1')
    expect(ui(session).section).toBe('world')
    expect(viewOf(session)).toEqual(held)
    await user.keyboard('8')
    act(() => region().focus())
    await user.keyboard('3')
    expect(ui(session).section).toBe('books')
    expect(viewOf(session)).toEqual(held)
    session.stop()
  })
})

describe('Flows: dragging the background pans (handoff 103 criterion 3)', () => {
  it('pans by the pointer travel at the same zoom, with no request', async () => {
    const { server, session } = await mount()
    const requests = server.calls.length
    const before = viewOf(session)
    const drawn = nodes().map(rectOf)
    drag(region(), [
      [30, -20],
      [120, 45],
    ])
    expect(viewOf(session)).toEqual({ zoom: before.zoom, x: before.x + 120, y: before.y + 45 })
    expectDrawnAt(viewOf(session))
    // The layer moved; nothing in it did.
    expect(nodes().map(rectOf)).toEqual(drawn)
    expect(flowsOf(session).dragged).toEqual({})
    // A press on the layer between two boxes is a press on the background too.
    drag(layerEl(), [[-120, -45]])
    expect(viewOf(session)).toEqual(before)
    // After the release the pointer is not followed.
    act(() => {
      fireEvent.pointerMove(window, { pointerId: 1, clientX: 900, clientY: 900 })
    })
    expect(viewOf(session)).toEqual(before)
    expect(focusedNodes()).toEqual(['vendor:v_zeta'])
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('only the background pans: not a label box, not the canvas controls, and not another mouse button', async () => {
    const { session } = await mount()
    const before = viewOf(session)
    drag(labelOf('pop:pop_a', 'product:p_rail')!, [[80, 80]])
    drag(flow(name.popToRailUsd), [[80, 80]])
    drag(canvasButton('Fit'), [[80, 80]])
    drag(screen.getByTestId('flows-zoom'), [[80, 80]])
    expect(viewOf(session)).toEqual(before)
    act(() => {
      fireEvent.pointerDown(region(), { button: 2, pointerId: 1, clientX: 10, clientY: 10 })
      fireEvent.pointerMove(window, { pointerId: 1, clientX: 90, clientY: 90 })
      fireEvent.pointerUp(window, { pointerId: 1, clientX: 90, clientY: 90 })
    })
    expect(viewOf(session)).toEqual(before)
    // Another pointer moving meanwhile is not the one that pans.
    act(() => {
      fireEvent.pointerDown(region(), { button: 0, pointerId: 1, clientX: 10, clientY: 10 })
    })
    // While the background is held, the canvas says so (no text is selected).
    expect(region().dataset.gesture).toBe('pan')
    act(() => {
      fireEvent.pointerMove(window, { pointerId: 2, clientX: 500, clientY: 500 })
    })
    expect(viewOf(session)).toEqual(before)
    act(() => {
      fireEvent.pointerMove(window, { pointerId: 1, clientX: 15, clientY: 30 })
      fireEvent.pointerUp(window, { pointerId: 1, clientX: 15, clientY: 30 })
    })
    expect(viewOf(session)).toEqual({ zoom: before.zoom, x: before.x + 5, y: before.y + 20 })
    expect(region().dataset.gesture).toBeUndefined()
    session.stop()
  })
})

describe('Flows: Fit shows every drawn node (handoff 103 criterion 3)', () => {
  const SIZE = { width: 940, height: 520 }

  /** No drawn box lies under the canvas controls and the minimap. */
  function expectCornerFree(): void {
    const overlay = { left: SIZE.width - 236, top: SIZE.height - 180, right: SIZE.width, bottom: SIZE.height }
    const view = drawnView()
    for (const el of [...nodes(), ...labelBoxes()]) {
      const rect = rectOf(el)
      const onScreen = {
        left: rect.left * view.zoom + view.x,
        right: rect.right * view.zoom + view.x,
        top: rect.top * view.zoom + view.y,
        bottom: rect.bottom * view.zoom + view.y,
      }
      if (intersects(onScreen, overlay)) throw new Error(`${el.dataset.node ?? el.dataset.edgeLabel} lies under the minimap`)
    }
  }

  it('the first view is fitted to the viewport', async () => {
    sizeViewport(SIZE.width, SIZE.height)
    const { session } = await mount()
    expect(flowsOf(session).fitPending).toBe(false)
    expectAllInView(SIZE)
    expectCornerFree()
    // Fit never zooms in past 1, and never leaves the zoom range.
    expect(viewOf(session).zoom).toBeLessThanOrEqual(1)
    expect(viewOf(session).zoom).toBeGreaterThanOrEqual(0.1)
    session.stop()
  })

  it('brings every node and label back into the viewport from wherever the view was, at each hop count', async () => {
    sizeViewport(SIZE.width, SIZE.height)
    const { server, session, user } = await mount()
    const requests = server.calls.length
    await user.click(layerButton('Population'))
    await user.click(layerButton('Messages'))
    await user.click(decrease())
    for (const hops of [0, 1, 2, 3]) {
      expect(hopCount()).toBe(String(hops))
      for (const away of [
        { x: 4000, y: -3000, zoom: 2.5 },
        { x: -9000, y: 800, zoom: 0.1 },
      ]) {
        act(() => session.setFlowView(away))
        expect(() => expectAllInView(SIZE)).toThrow()
        await user.click(canvasButton('Fit'))
        expect(flowsOf(session).fitPending).toBe(false)
        expectAllInView(SIZE)
        expectCornerFree()
        expectDrawnAt(viewOf(session))
        expect(viewOf(session).zoom).toBeLessThanOrEqual(1)
      }
      // Fit is a view of the same diagram: focus, hops and layers stay.
      expect(focusedNodes()).toEqual(['vendor:v_zeta'])
      expect(layersPressed()).toEqual(LAYER_NAMES)
      await user.click(increase())
    }
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('shows a dropped node too', async () => {
    sizeViewport(SIZE.width, SIZE.height)
    const { session, user } = await mount()
    drag(head('pop:pop_b'), [[900, 700]])
    expect(() => expectAllInView(SIZE)).toThrow()
    await user.click(canvasButton('Fit'))
    expectAllInView(SIZE)
    session.stop()
  })
})

describe('Flows: the minimap (spec 60 §Canvas)', () => {
  it('a press on the minimap starts no text selection: the default of the press is prevented', async () => {
    await mount()
    // fireEvent returns false when a handler prevented the default.
    expect(fireEvent.pointerDown(minimap(), { button: 0, pointerId: 1, clientX: 10, clientY: 10 })).toBe(false)
    fireEvent.pointerUp(window, { pointerId: 1 })
    expect(fireEvent.mouseDown(minimap(), { button: 0 })).toBe(false)
  })

  const attr = (el: Element, name: string) => Number(el.getAttribute(name))
  const viewRect = () => {
    const el = minimap().querySelector('[data-minimap-view]')!
    return { x: attr(el, 'x'), y: attr(el, 'y'), width: attr(el, 'width'), height: attr(el, 'height') }
  }

  it('draws every drawn node box and the part of the diagram now visible, to one scale', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    const drawn = [...minimap().querySelectorAll('[data-minimap-node]')]
    expect(sorted(drawn.map((el) => el.getAttribute('data-minimap-node') ?? ''))).toEqual(nodeKeys())
    expect(drawn.filter((el) => el.hasAttribute('data-minimap-focus')).map((el) => el.getAttribute('data-minimap-node'))).toEqual(['vendor:v_zeta'])
    // The focus node of the diagram is the one element marked `data-focus`.
    expect(document.querySelectorAll('[data-focus]')).toHaveLength(1)
    expect(minimap()).toHaveAttribute('width', '220')
    expect(minimap()).toHaveAttribute('height', '132')
    // One scale and one offset place every box: the minimap is the diagram, small.
    const first = rectOf(nodeEl('vendor:v_zeta'))
    const far = rectOf(nodeEl('mal:MAL_X'))
    const mini = (key: string) => drawn.find((el) => el.getAttribute('data-minimap-node') === key)!
    const scale = (attr(mini('mal:MAL_X'), 'x') - attr(mini('vendor:v_zeta'), 'x')) / (far.left - first.left)
    expect(scale).toBeGreaterThan(0)
    const ox = attr(mini('vendor:v_zeta'), 'x') - first.left * scale
    const oy = attr(mini('vendor:v_zeta'), 'y') - first.top * scale
    for (const el of drawn) {
      const rect = rectOf(nodeEl(el.getAttribute('data-minimap-node')!))
      expect(attr(el, 'x')).toBeCloseTo(rect.left * scale + ox, 6)
      expect(attr(el, 'y')).toBeCloseTo(rect.top * scale + oy, 6)
      expect(attr(el, 'width')).toBeCloseTo(Math.max(2, (rect.right - rect.left) * scale), 6)
      // Inside the picture.
      expect(attr(el, 'x')).toBeGreaterThanOrEqual(0)
      expect(attr(el, 'x') + attr(el, 'width')).toBeLessThanOrEqual(220)
      expect(attr(el, 'y') + attr(el, 'height')).toBeLessThanOrEqual(132)
    }
    // The rectangle is what the viewport shows at the view.
    const view = viewOf(session)
    const shown = viewRect()
    expect((shown.x - ox) / scale).toBeCloseTo(-view.x / view.zoom, 4)
    expect((shown.y - oy) / scale).toBeCloseTo(-view.y / view.zoom, 4)
    expect(shown.width / scale).toBeCloseTo(FALLBACK.width / view.zoom, 4)
    expect(shown.height / scale).toBeCloseTo(FALLBACK.height / view.zoom, 4)
    session.stop()
  })

  it('pressing or dragging on it pans the canvas so that the visible rectangle follows the pointer', async () => {
    const { server, session } = await mount()
    const requests = server.calls.length
    act(() => session.setFlowView({ ...viewOf(session), zoom: 2 }))
    const zoom = viewOf(session).zoom
    const centre = () => {
      const rect = viewRect()
      return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 }
    }
    const before = viewOf(session)
    act(() => {
      fireEvent.pointerDown(minimap(), { button: 0, pointerId: 1, clientX: 60, clientY: 40 })
    })
    // The press alone pans: the rectangle is centred on the pointer.
    expect(viewOf(session)).not.toEqual(before)
    expect(viewOf(session).zoom).toBe(zoom)
    expect(centre().x).toBeCloseTo(60, 4)
    expect(centre().y).toBeCloseTo(40, 4)
    const pressed = viewOf(session)
    act(() => {
      fireEvent.pointerMove(window, { pointerId: 1, clientX: 95, clientY: 52 })
    })
    expect(centre().x).toBeCloseTo(95, 4)
    expect(centre().y).toBeCloseTo(52, 4)
    // Right on the minimap is right on the diagram: the picture moves left.
    expect(viewOf(session).x).toBeLessThan(pressed.x)
    expect(viewOf(session).y).toBeLessThan(pressed.y)
    expectDrawnAt(viewOf(session))
    act(() => {
      fireEvent.pointerUp(window, { pointerId: 1, clientX: 95, clientY: 52 })
    })
    const released = viewOf(session)
    act(() => {
      fireEvent.pointerMove(window, { pointerId: 1, clientX: 10, clientY: 10 })
    })
    expect(viewOf(session)).toEqual(released)
    // It is a view of the diagram only: no node moved, nothing refocused, nothing asked.
    expect(flowsOf(session).dragged).toEqual({})
    expect(focusedNodes()).toEqual(['vendor:v_zeta'])
    expect(server.calls.length).toBe(requests)
    session.stop()
  })
})

// ---------------------------------------------------------------- handoff 103: node drag

describe('Flows: a dragged node stays where it was dropped (handoff 103 criterion 4)', () => {
  it('dragging a node moves it by the pointer travel at the zoom, and the drop neither refocuses nor opens anything', async () => {
    const { server, session, user } = await mount()
    const requests = server.calls.length
    const zoom = viewOf(session).zoom
    const view = viewOf(session)
    const before = rectOf(nodeEl('pop:pop_a'))
    const others = () => HOP_1.filter((key) => key !== 'pop:pop_a').map((key) => rectOf(nodeEl(key)))
    const othersBefore = others()

    // A press that moves no farther than four pixels is a click, not a drag.
    drag(head('pop:pop_a'), [[3, 2]])
    expect(flowsOf(session).dragged).toEqual({})
    expect(rectOf(nodeEl('pop:pop_a'))).toEqual(before)

    // Out to the right of its layer, where no other box is.
    drag(head('pop:pop_a'), [
      [30, 20],
      [520, -80],
    ])
    const moved = rectOf(nodeEl('pop:pop_a'))
    expect(moved.left).toBe(Math.round(before.left + 520 / zoom))
    expect(moved.top).toBe(Math.round(before.top - 80 / zoom))
    // Its size is its own; only its place changed.
    expect(moved.right - moved.left).toBe(before.right - before.left)
    expect(moved.bottom - moved.top).toBe(before.bottom - before.top)
    expect(flowsOf(session).dragged).toEqual({ 'pop:pop_a': { x: moved.left, y: moved.top } })
    // Every other node is where the layout put it, and pan and zoom are kept.
    expect(others()).toEqual(othersBefore)
    expect(viewOf(session)).toEqual(view)
    expectCleanLayout()

    // The click the browser sends after the release is not a click on the node.
    act(() => {
      fireEvent.click(head('pop:pop_a'))
    })
    expect(focusedNodes()).toEqual(['vendor:v_zeta'])
    expect(flowsOf(session).focus).toBeNull()
    expect(viewOf(session)).toEqual(view)
    // A click of its own, later, is one: the node becomes the focus and keeps its place.
    await user.click(head('pop:pop_a'))
    expect(focusedNodes()).toEqual(['pop:pop_a'])
    expect(rectOf(nodeEl('pop:pop_a'))).toEqual(moved)
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('a drag that starts on a stock moves the node and does not open the stock', async () => {
    const { session, user } = await mount()
    const before = rectOf(nodeEl('pop:pop_a'))
    const uiBefore = ui(session)
    drag(stock('pop:pop_a', 'cash_in_hand'), [[-210, 95]])
    act(() => {
      fireEvent.click(stock('pop:pop_a', 'cash_in_hand'))
    })
    expect(rectOf(nodeEl('pop:pop_a'))).not.toEqual(before)
    expect(Object.keys(flowsOf(session).dragged)).toEqual(['pop:pop_a'])
    expect(ui(session)).toBe(uiBefore)
    // The body of the box between its rows drags it as well.
    drag(nodeEl('product:p_bank'), [[0, 300]])
    expect(Object.keys(flowsOf(session).dragged).sort()).toEqual(['pop:pop_a', 'product:p_bank'])
    // A press and a release without a drag: the stock is a button as before.
    await user.click(stock('pop:pop_a', 'cash_in_hand'))
    expect(ui(session)).toMatchObject({ section: 'accounts', subtab: { accounts: 'balances' } })
    session.stop()
  })

  it('a later tick leaves it where it was dropped, and Reset layout puts it back under the layout', async () => {
    const { session, es, user } = await mount()
    const before = HOP_1.map((key) => rectOf(nodeEl(key)))
    expect(resetButton()).toHaveAttribute('aria-disabled', 'true')
    drag(head('product:p_rail'), [[-260, 410]])
    const dropped = rectOf(nodeEl('product:p_rail'))
    expect(dropped).not.toEqual(before[HOP_1.indexOf('product:p_rail')])
    const afterDrop = HOP_1.map((key) => rectOf(nodeEl(key)))
    expect(resetButton()).toHaveAttribute('aria-disabled', 'false')
    // Its lines follow it: the line to the card ends on the box where it is now.
    const card = rectOf(nodeEl('product:p_card'))
    const lines = [...document.querySelectorAll('path[data-edge]')].map(lineEnds)
    const touches = (point: [number, number], rect: Rect) =>
      (point[0] === rect.left || point[0] === rect.right) && point[1] >= rect.top && point[1] <= rect.bottom
    expect(lines.some((line) => (touches(line.from, dropped) && touches(line.to, card)) || (touches(line.from, card) && touches(line.to, dropped)))).toBe(true)

    // Two ticks commit: new stocks, new flows, the same places.
    for (const tick of [6, 7]) {
      const next = world({ tick_id: tick, last_event_seq: LAST_SEQ + tick })
      next.pops!.pop_a = { ...next.pops!.pop_a, cash_in_hand: money(`${tick}00.00`) }
      await emit(
        es,
        { event: 'tick_intake_window_opened', seq: LAST_SEQ + tick * 10, data: { tick_id: tick, intake_window_ms: 0, tick_wall_clock_base_ms: 0 } },
        { event: 'value_transfer_event', seq: LAST_SEQ + tick * 10 + 1, data: transfer(tick, `xfer_${tick}`, { product: 'p_rail' }, { product: 'p_card' }, money('12.00')) },
        { event: 'tick_committed', seq: LAST_SEQ + tick * 10 + 2, data: { tick_id: tick, inter_tick_wait_ms: 0 } },
        { event: 'state_snapshot', seq: LAST_SEQ + tick * 10 + 3, data: { ...next, last_event_seq: LAST_SEQ + tick * 10 + 2 } },
      )
      expect(screen.getByTestId('flows-frame')).toHaveTextContent(`Flows: tick ${tick}.`)
      expect(stocksOf('pop:pop_a')[0]).toBe(`Cash in hand | ${tick}00.00 USD`)
      expect(HOP_1.map((key) => rectOf(nodeEl(key)))).toEqual(afterDrop)
    }
    expect(flowsOf(session).dragged).toEqual({ 'product:p_rail': { x: dropped.left, y: dropped.top } })

    // Reset layout: every node is placed by the layout again; pan and zoom stay.
    const view = viewOf(session)
    await user.click(resetButton())
    expect(flowsOf(session).dragged).toEqual({})
    expect(HOP_1.map((key) => rectOf(nodeEl(key)))).toEqual(before)
    expect(viewOf(session)).toEqual(view)
    expect(resetButton()).toHaveAttribute('aria-disabled', 'true')
    expect(resetButton()).not.toBeDisabled()
    expect(resetButton()).toHaveFocus()
    session.stop()
  })

  it('a node the layout would put on a dropped node is not drawn on it', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    const zoom = viewOf(session).zoom
    const bank = rectOf(nodeEl('product:p_bank'))
    const pop = rectOf(nodeEl('pop:pop_a'))
    // Dropped right onto the bank.
    drag(head('pop:pop_a'), [[(bank.left - pop.left) * zoom, (bank.top - pop.top) * zoom]])
    const dropped = rectOf(nodeEl('pop:pop_a'))
    expect(Math.abs(dropped.left - bank.left)).toBeLessThanOrEqual(1)
    expect(Math.abs(dropped.top - bank.top)).toBeLessThanOrEqual(1)
    // The bank gave way; no two boxes overlap, and no label lies on a box.
    expect(rectOf(nodeEl('product:p_bank'))).not.toEqual(bank)
    expectCleanLayout()
    session.stop()
  })

  it('a node that leaves the shown set forgets its drop; one that stays keeps it through a hop change', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    const laidOut = rectOf(nodeEl('mal:MAL_X'))
    drag(head('mal:MAL_X'), [[40, 260]])
    drag(head('pop:pop_b'), [[-90, 120]])
    const popDropped = rectOf(nodeEl('pop:pop_b'))
    expect(rectOf(nodeEl('mal:MAL_X'))).not.toEqual(laidOut)
    // MAL is two hops away: at one hop it is not shown.
    await user.click(decrease())
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    expect(Object.keys(flowsOf(session).dragged)).toEqual(['pop:pop_b'])
    expect(rectOf(nodeEl('pop:pop_b'))).toEqual(popDropped)
    await user.click(increase())
    expect(rectOf(nodeEl('mal:MAL_X'))).toEqual(laidOut)
    expect(rectOf(nodeEl('pop:pop_b'))).toEqual(popDropped)
    expectNoOverlap()
    session.stop()
  })
})

// ---------------------------------------------------------------- handoff 103: gaps

describe('Flows: Node gap and Layer gap (handoff 103 criterion 5)', () => {
  const left = (key: string) => rectOf(nodeEl(key)).left
  /** The least clear space between two boxes stacked in the layer at `distance`. */
  const stackGap = (distance: string) => {
    const layer = nodes()
      .filter((el) => el.dataset.distance === distance)
      .map(rectOf)
      .sort((a, b) => a.top - b.top)
    return Math.min(...layer.slice(1).map((rect, i) => rect.top - layer[i].bottom))
  }
  const typeInto = async (user: ReturnType<typeof userEvent.setup>, box: HTMLInputElement, text: string) => {
    await user.clear(box)
    if (text !== '') await user.type(box, text)
  }

  it('start at 48 and 160 and take integers from 16 through 320', async () => {
    const { session } = await mount()
    expect(flowsOf(session).gaps).toEqual({ node: 48, layer: 160 })
    for (const [name, value] of [
      ['Node gap', 48],
      ['Layer gap', 160],
    ] as const) {
      const box = gapBox(name)
      expect(box).toHaveValue(value)
      expect(box).toHaveAttribute('type', 'number')
      expect(box).toHaveAttribute('min', '16')
      expect(box).toHaveAttribute('max', '320')
      expect(box).toHaveAttribute('step', '1')
      // The label is on the page, beside the box.
      expect(box.closest('label')).toHaveTextContent(name)
    }
    expect(left('pop:pop_a') - left('vendor:v_zeta')).toBe(360 + 230 + 160)
    expect(stackGap('1')).toBe(48)
    session.stop()
  })

  it('accepts 16 and 320: each redraws at once, keeps focus, hops, pan and zoom, and makes no request', async () => {
    const { server, session, user } = await mount()
    const requests = server.calls.length
    const view = viewOf(session)
    await typeInto(user, gapBox('Layer gap'), '320')
    expect(flowsOf(session).gaps).toEqual({ node: 48, layer: 320 })
    expect(left('pop:pop_a') - left('vendor:v_zeta')).toBe(360 + 230 + 320)
    expect(gapBox('Layer gap')).toHaveValue(320)
    await typeInto(user, gapBox('Layer gap'), '16')
    expect(flowsOf(session).gaps).toEqual({ node: 48, layer: 16 })
    expect(left('pop:pop_a') - left('vendor:v_zeta')).toBe(360 + 230 + 16)
    expectCleanLayout()

    await typeInto(user, gapBox('Node gap'), '16')
    expect(flowsOf(session).gaps).toEqual({ node: 16, layer: 16 })
    expect(stackGap('0')).toBe(16)
    expect(stackGap('1')).toBe(16)
    expectCleanLayout()
    await typeInto(user, gapBox('Node gap'), '320')
    expect(flowsOf(session).gaps).toEqual({ node: 320, layer: 16 })
    expect(stackGap('0')).toBe(320)
    expect(stackGap('1')).toBe(320)
    expectCleanLayout()

    // A gap is a layout setting: what is shown, and where the view is, stay.
    expect(focusedNodes()).toEqual(['vendor:v_zeta'])
    expect(hopCount()).toBe('1')
    expect(nodeKeys()).toEqual(sorted(HOP_1))
    expect(viewOf(session)).toEqual(view)
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('refuses 15 and 321: what is typed is kept and changes nothing, and Enter or leaving the box takes the nearer bound', async () => {
    const { session, user } = await mount()
    const drawn = () => HOP_1.map((key) => rectOf(nodeEl(key)))
    const before = drawn()

    await typeInto(user, gapBox('Node gap'), '15')
    expect(gapBox('Node gap')).toHaveValue(15)
    expect(flowsOf(session).gaps.node).toBe(48)
    expect(drawn()).toEqual(before)
    // Leaving the box: the nearer bound.
    await user.tab()
    expect(flowsOf(session).gaps.node).toBe(16)
    expect(gapBox('Node gap')).toHaveValue(16)
    expect(stackGap('1')).toBe(16)

    await typeInto(user, gapBox('Layer gap'), '321')
    expect(gapBox('Layer gap')).toHaveValue(321)
    // 321 is not a gap; the last valid value typed on the way (32) is.
    expect(flowsOf(session).gaps.layer).toBe(32)
    await user.keyboard('{Enter}')
    expect(flowsOf(session).gaps.layer).toBe(320)
    expect(gapBox('Layer gap')).toHaveValue(320)
    expect(gapBox('Layer gap')).toHaveFocus()
    expect(left('pop:pop_a') - left('vendor:v_zeta')).toBe(360 + 230 + 320)

    // Far outside the range, and below it, in one go.
    await typeInto(user, gapBox('Node gap'), '9')
    expect(flowsOf(session).gaps.node).toBe(16)
    await user.keyboard('{Enter}')
    expect(flowsOf(session).gaps.node).toBe(16)
    expect(gapBox('Node gap')).toHaveValue(16)

    // An empty box is no number: the gap in force is put back.
    await typeInto(user, gapBox('Layer gap'), '')
    expect(gapBox('Layer gap')).toHaveValue(null)
    expect(flowsOf(session).gaps.layer).toBe(320)
    await user.tab()
    expect(gapBox('Layer gap')).toHaveValue(320)
    expect(flowsOf(session).gaps).toEqual({ node: 16, layer: 320 })
    for (const gap of Object.values(flowsOf(session).gaps)) {
      expect(gap).toBeGreaterThanOrEqual(16)
      expect(gap).toBeLessThanOrEqual(320)
    }
    session.stop()
  })

  it('the digits typed into a gap box are its own: they do not switch the section', async () => {
    const { session, user } = await mountApp()
    await typeInto(user, gapBox('Node gap'), '128')
    expect(ui(session).section).toBe('flows')
    expect(flowsOf(session).gaps.node).toBe(128)
    await typeInto(user, gapBox('Layer gap'), '87')
    expect(ui(session).section).toBe('flows')
    expect(flowsOf(session).gaps.layer).toBe(87)
    session.stop()
  })
})

// ---------------------------------------------------------------- handoff 103: the default world

describe('Flows: the default world at hop 2 (handoff 103 criterion 5)', () => {
  async function mountDefault() {
    const captured = defaultWorld()
    const mounted = await mount({ snapshot: captured.snapshot, records: captured.events })
    return { ...mounted, captured }
  }

  it('whichever node is the focus, no two node boxes overlap and no label box covers a node box', async () => {
    const { session, captured } = await mountDefault()
    const graph = flowsModule.buildGraph(captured.snapshot)
    // Eight vendors with a product each, the Pop and MAL.
    expect(graph.nodes.size).toBe(18)
    act(() => session.setFlowHops(2))
    expect(hopCount()).toBe('2')
    let most = 0
    let flows = 0
    let led = 0
    for (const node of graph.nodes.values()) {
      act(() => session.setFlowFocus({ kind: node.kind, id: node.id }))
      expect(focusedNodes()).toEqual([node.key])
      expectCleanLayout()
      // No line runs behind a node box that is not one of its ends.
      led += expectLinesClearOfNodes()
      // Layered, left to right: a node's layer is its hop distance.
      const origin = rectOf(nodeEl(node.key)).left
      for (const el of nodes()) expect(rectOf(el).left - origin).toBe(Number(el.dataset.distance) * (360 + 230 + 160))
      expectAllInView()
      most = Math.max(most, nodes().length)
      flows = Math.max(flows, flowButtons().length)
    }
    // The test is of a full diagram: most of the world, with its tick's flows on it.
    expect(most).toBeGreaterThanOrEqual(14)
    expect(flows).toBeGreaterThan(10)
    // Some of its flows join nodes two layers apart: those lines had a box in their way.
    expect(led).toBeGreaterThan(0)
    session.stop()
  })

  it.each([
    [16, 16],
    [320, 320],
    [16, 320],
    [320, 16],
  ])('holds with every layer on at node gap %i and layer gap %i', async (nodeGap, layerGap) => {
    const { session, captured } = await mountDefault()
    act(() => {
      session.setFlowHops(2)
      session.setFlowLayer('population', true)
      session.setFlowLayer('messages', true)
      session.setFlowGap('node', nodeGap)
      session.setFlowGap('layer', layerGap)
    })
    for (const node of flowsModule.buildGraph(captured.snapshot).nodes.values()) {
      act(() => session.setFlowFocus({ kind: node.kind, id: node.id }))
      expectCleanLayout()
      expectLinesClearOfNodes()
    }
    session.stop()
  })

  it('draws the captured tick in the new words: transfers and payments, no money and no settlement', async () => {
    const { session, captured } = await mountDefault()
    act(() => {
      session.setFlowHops(2)
      session.setFlowLayer('population', true)
      session.setFlowLayer('messages', true)
      session.setFlowFocus({ kind: 'pop', id: Object.keys(captured.snapshot.pops ?? {})[0] })
    })
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    expect(flowButtons('money').length).toBeGreaterThan(0)
    expect(flowButtons('settlement').length).toBeGreaterThan(0)
    expect(flowButtons('messages').length).toBeGreaterThan(0)
    for (const button of flowButtons('money')) {
      expect(button.getAttribute('aria-label')).toMatch(new RegExp(`^Transfers flow of tick ${captured.tick} from .+ to .+: [\\d,.]+ [A-Z]{3} \\(\\d+ transfers?\\)$`))
      expect(button.textContent).toMatch(/^[→←↓↑] transfer [\d,.]+ [A-Z]{3}$/)
    }
    for (const button of flowButtons('settlement')) {
      expect(button.getAttribute('aria-label')).toMatch(new RegExp(`^Payments flow of tick ${captured.tick} from .+ to .+: [\\d,.]+ [A-Z]{3} \\(\\d+ payments?\\)$`))
      expect(button.textContent).toMatch(/^[→←↓↑] payment [\d,.]+ [A-Z]{3}$/)
    }
    expectNoLayerWordsOfHandoff95()
    session.stop()
  })
})

// ---------------------------------------------------------------- handoff 103: layer names and the legend

/**
 * The words Money and Settlement appear nowhere on the section: not as
 * text, not in an accessible name, not in a title. A stock label is left
 * out: it carries snapshot data (a claim a world may name `settlement`).
 */
function expectNoLayerWordsOfHandoff95(): void {
  const page = document.body.cloneNode(true) as HTMLElement
  for (const el of page.querySelectorAll('[data-stock]')) el.remove()
  expect(page.textContent).not.toMatch(/money|settlement/i)
  const named = [...page.querySelectorAll('[aria-label], [title]')]
  expect(named.length).toBeGreaterThan(10)
  for (const el of named) {
    expect(el.getAttribute('aria-label') ?? '').not.toMatch(/money|settlement/i)
    expect(el.getAttribute('title') ?? '').not.toMatch(/money|settlement/i)
  }
}

describe('Flows: layer names and the legend (handoff 103 criterion 6)', () => {
  const legendLines = () => within(screen.getByRole('list', { name: 'Legend' })).getAllByRole('listitem').map((el) => el.textContent)
  const LEGEND = [
    'Transfers: container balances that moved this tick.',
    'Payments: invoices paid this tick.',
    'Population: onboarded and active counts on a Pop–instrument edge, and the absorbed amount on a Pop–MAL edge.',
    'Messages: intents that were not rejected, from one product to another.',
    'A paid invoice and the balance transfers that paid it are shown separately.',
  ]

  it('the toggles read Transfers, Payments, Population and Messages, the first two on', async () => {
    const { session } = await mount()
    const toggles = within(screen.getByRole('group', { name: 'Layers' })).getAllByRole('button')
    expect(toggles.map((button) => button.textContent)).toEqual(['Transfers', 'Payments', 'Population', 'Messages'])
    expect(toggles.map((button) => button.getAttribute('aria-pressed'))).toEqual(['true', 'true', 'false', 'false'])
    // The state behind them is the one handoff 95 keeps: only the words changed.
    expect(flowsOf(session).layers).toEqual({ money: true, settlement: true, population: false, messages: false })
    session.stop()
  })

  it('the legend under the toggles states what each layer draws, and that a paid invoice and its transfers are shown separately', async () => {
    const { session, user } = await mount()
    expect(legendLines()).toEqual(LEGEND)
    // Under the toggles, above the diagram.
    const legend = screen.getByRole('list', { name: 'Legend' })
    const after = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    expect(after(screen.getByRole('group', { name: 'Layers' }), legend)).toBe(true)
    expect(after(legend, region())).toBe(true)
    // It is there whichever layers are on, and while no stream is live.
    for (const layer of LAYER_NAMES) await user.click(layerButton(layer))
    expect(legendLines()).toEqual(LEGEND)
    await act(async () => {
      session.exit()
      await settle()
    })
    expect(legendLines()).toEqual(LEGEND)
    session.stop()
  })

  it('the words Money and Settlement are nowhere on the section, whatever is drawn', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    await user.click(layerButton('Population'))
    await user.click(layerButton('Messages'))
    expect(flowButtons('money').length).toBeGreaterThan(0)
    expect(flowButtons('settlement').length).toBeGreaterThan(0)
    expectNoLayerWordsOfHandoff95()
    // Marked label, every control focused once: nothing else is spoken.
    await user.hover(labelOf('pop:pop_a', 'product:p_rail')!)
    expectNoLayerWordsOfHandoff95()
    session.stop()
  })

  it('names the layers that are not held by the same words', async () => {
    const { session, user } = await mount({
      prepare: (server) => {
        server.handlers['GET /history/events'] = () => ({ status: 500, body: { detail: 'history is down' } })
      },
    })
    await user.click(layerButton('Population'))
    await user.click(layerButton('Messages'))
    expect(screen.getByTestId('flows-not-held')).toHaveTextContent('(Transfers, Payments, Population, Messages)')
    expectNoLayerWordsOfHandoff95()
    session.stop()
  })
})

// ---------------------------------------------------------------- handoff 103: motion

describe('Flows: Motion (handoff 103 criterion 7)', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  /** Deliver envelopes under fake timers: the session notifies on a timer. */
  function emitNow(es: MockEventSource, ...envelopes: Envelope[]): void {
    act(() => {
      for (const envelope of envelopes) es.emit(envelope)
      vi.advanceTimersByTime(0)
    })
  }
  const pass = (ms: number) =>
    act(() => {
      vi.advanceTimersByTime(ms)
    })

  /** The events of one tick and its snapshot. Transfers: Pop A to the rail in
   *  two currencies and back, the rail to the card, and one that failed.
   *  Payments: the card to the scheme. One message, one absorption. */
  function commit(tick: number, base: number, cash: string): Envelope[] {
    const next = world({ tick_id: tick })
    next.pops!.pop_a = { ...next.pops!.pop_a, cash_in_hand: money(cash) }
    const events: [string, Payload][] = [
      ['tick_intake_window_opened', { tick_id: tick, intake_window_ms: 0, tick_wall_clock_base_ms: 0 }],
      ['tick_intake_window_closed', { tick_id: tick }],
      ['value_transfer_event', transfer(tick, `x${tick}_1`, { product: 'pop_a' }, { product: 'p_rail' }, money('999.00'))],
      ['value_transfer_event', transfer(tick, `x${tick}_2`, { product: 'pop_a' }, { product: 'p_rail' }, money('3.00', 'EUR'))],
      ['value_transfer_event', transfer(tick, `x${tick}_3`, { product: 'p_rail' }, { product: 'pop_a' }, money('5.00'))],
      ['value_transfer_event', transfer(tick, `x${tick}_4`, { product: 'p_rail' }, { product: 'p_card' }, money('640.00'))],
      ['value_transfer_event', transfer(tick, `x${tick}_5`, { product: 'p_card' }, { product: 'p_bank' }, money('77.00'), { status: 'failed' })],
      ['settlement_resolution_event', resolution(tick, `inv${tick}`, 'paid', money('13.00'), CARD_TO_SCHEME)],
      ['transaction_intent_event', intent(tick, 'executed', 'p_scheme', 'p_card', 'Spend-Clearing', money('9.00'))],
      ['action_outcome', outcome(tick, 'Absorb', 'pop_a', money('4.00'))],
      ['tick_committed', { tick_id: tick, inter_tick_wait_ms: 0 }],
    ]
    const envelopes: Envelope[] = events.map(([event, data], i) => ({ event, seq: base + i, data }))
    envelopes.push({ event: 'state_snapshot', seq: base + events.length, data: { ...next, last_event_seq: base + events.length - 1 } })
    return envelopes
  }
  const TICK_MARKS = sorted([
    'money pop:pop_a>product:p_rail',
    'money product:p_rail>pop:pop_a',
    'money product:p_rail>product:p_card',
    'settlement product:p_card>product:p_scheme',
  ])

  /** The line a mark travels along: where it starts and where it ends. */
  function travel(mark: HTMLElement): { from: [number, number]; to: [number, number] } {
    const path = mark.style.getPropertyValue('--flow-mark-path')
    const match = /^path\('M (-?[\d.]+) (-?[\d.]+) C .*, (-?[\d.]+) (-?[\d.]+)'\)$/.exec(path)
    if (!match) throw new Error(`the mark has no line to travel: ${path}`)
    return { from: [Number(match[1]), Number(match[2])], to: [Number(match[3]), Number(match[4])] }
  }
  const onSide = (point: [number, number], rect: Rect) =>
    (point[0] === rect.left || point[0] === rect.right) && point[1] >= rect.top && point[1] <= rect.bottom

  it('is a toggle, on by default', async () => {
    const { server, session, user } = await mount()
    const requests = server.calls.length
    expect(motionButton()).toHaveAttribute('aria-pressed', 'true')
    expect(motionButton()).toHaveClass('btn')
    expect(flowsOf(session).motion).toBe(true)
    await user.click(motionButton())
    expect(motionButton()).toHaveAttribute('aria-pressed', 'false')
    expect(flowsOf(session).motion).toBe(false)
    await user.keyboard('{Enter}')
    expect(flowsOf(session).motion).toBe(true)
    // Client state: no command, no request.
    expect(server.calls.length).toBe(requests)
    session.stop()
  })

  it('draws no mark on opening the section: the frame shown first did not just commit', async () => {
    const { session } = await mount()
    expect(flowNames('money')).toEqual(TRANSFERS_HOP_1)
    expect(marks()).toEqual([])
    session.stop()
  })

  it('a newly committed tick moves one mark along each Transfers edge and each Payments edge, from the sender to the receiver, for 600 ms', async () => {
    const { session, es } = await mount()
    fireEvent.click(layerButton('Population'))
    fireEvent.click(layerButton('Messages'))
    vi.useFakeTimers()
    // While the events of the tick arrive nothing is drawn of it: no mark before the commit is shown.
    const envelopes = commit(6, LAST_SEQ + 1, '201.00')
    emitNow(es, ...envelopes.slice(0, -1))
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('Flows: tick 5.')
    expect(marks()).toEqual([])

    emitNow(es, envelopes[envelopes.length - 1])
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('Flows: tick 6.')
    // One per edge and direction: two currencies the same way are one mark;
    // the failed transfer, the message and the absorption have none.
    expect(markNames()).toEqual(TICK_MARKS)
    expect(marks().map((el) => el.dataset.mark).sort()).toEqual(['money', 'money', 'money', 'settlement'])
    for (const mark of marks()) {
      expect(mark).toHaveClass('flow-mark', `flow-mark-${mark.dataset.mark}`)
      // The travel along the line takes the 600 ms the mark is drawn for.
      expect(mark.style.animationDuration).toBe('600ms')
      // Drawing only: it is hidden from assistive technology and takes no focus.
      expect(mark).toHaveAttribute('aria-hidden', 'true')
      expect(mark.tabIndex).toBe(-1)
      expect(layerEl().contains(mark)).toBe(true)
      // It runs from the box of the sending node to the box of the receiving node.
      const line = travel(mark)
      expect(onSide(line.from, rectOf(nodeEl(mark.dataset.from!)))).toBe(true)
      expect(onSide(line.to, rectOf(nodeEl(mark.dataset.to!)))).toBe(true)
    }
    // A to B and B to A are two marks on one line, in opposite directions.
    const there = travel(marks().find((el) => el.dataset.from === 'pop:pop_a' && el.dataset.to === 'product:p_rail')!)
    const back = travel(marks().find((el) => el.dataset.from === 'product:p_rail' && el.dataset.to === 'pop:pop_a')!)
    expect(back).toEqual({ from: there.to, to: there.from })
    // The line the mark travels is the line drawn for that pair.
    const drawn = [...document.querySelectorAll('path[data-edge]')].map(lineEnds)
    expect(drawn.filter((line) => [there, back].some((way) => JSON.stringify(way) === JSON.stringify(line)))).toHaveLength(1)

    // The figures are the new snapshot's and the new tick's as soon as it commits.
    const figures = () => ({ stocks: HOP_1.map((key) => stocksOf(key)), flows: flowNames(), population: populationLines() })
    const atCommit = figures()
    expect(stocksOf('pop:pop_a')[0]).toBe('Cash in hand | 201.00 USD')
    expect(atCommit.flows).toEqual(
      sorted([
        'Transfers flow of tick 6 from Pop A (pop_a) to Rail One (p_rail): 999.00 USD (1 transfer)',
        'Transfers flow of tick 6 from Pop A (pop_a) to Rail One (p_rail): 3.00 EUR (1 transfer)',
        'Transfers flow of tick 6 from Rail One (p_rail) to Pop A (pop_a): 5.00 USD (1 transfer)',
        'Transfers flow of tick 6 from Rail One (p_rail) to Card One (p_card): 640.00 USD (1 transfer)',
        'Payments flow of tick 6 from Card One (p_card) to Scheme One (p_scheme): 13.00 USD (1 payment)',
        'Message flow of tick 6 from Scheme One (p_scheme) to Card One (p_card): Spend-Clearing 9.00 USD (1 intent)',
      ]),
    )

    // The travel lasts 600 ms; the mark changes no figure on the way or at its end.
    pass(599)
    expect(markNames()).toEqual(TICK_MARKS)
    expect(figures()).toEqual(atCommit)
    pass(1)
    expect(marks()).toEqual([])
    expect(figures()).toEqual(atCommit)
    // The edges stay drawn.
    expect(edgeRanks().filter((rank) => rank === 'money')).toHaveLength(2)
    pass(5000)
    expect(marks()).toEqual([])
    session.stop()
  })

  it('the next committed tick ends the travel early and starts its own', async () => {
    const { session, es } = await mount()
    vi.useFakeTimers()
    emitNow(es, ...commit(6, LAST_SEQ + 1, '201.00'))
    const first = marks()
    expect(markNames()).toEqual(TICK_MARKS)
    pass(300)
    // Tick 7: the rail pays the card, and nothing else moves.
    const next = world({ tick_id: 7 })
    emitNow(
      es,
      { event: 'tick_intake_window_opened', seq: LAST_SEQ + 40, data: { tick_id: 7, intake_window_ms: 0, tick_wall_clock_base_ms: 0 } },
      { event: 'value_transfer_event', seq: LAST_SEQ + 41, data: transfer(7, 'x7', { product: 'p_rail' }, { product: 'p_card' }, money('1.00')) },
      { event: 'tick_committed', seq: LAST_SEQ + 42, data: { tick_id: 7, inter_tick_wait_ms: 0 } },
      { event: 'state_snapshot', seq: LAST_SEQ + 43, data: { ...next, last_event_seq: LAST_SEQ + 42 } },
    )
    // The marks of tick 6 are gone at once, 300 ms into their travel.
    expect(markNames()).toEqual(['money product:p_rail>product:p_card'])
    // A mark of the new tick is a new mark: it starts from its sender again.
    for (const el of first) expect(document.body.contains(el)).toBe(false)
    // Its own 600 ms run from its own commit.
    pass(599)
    expect(markNames()).toEqual(['money product:p_rail>product:p_card'])
    pass(1)
    expect(marks()).toEqual([])
    session.stop()
  })

  it('starts no mark for a frame that is not a newly committed tick: the same tick again, events alone, a layer or a hop change, a pan', async () => {
    const { session, es } = await mount()
    vi.useFakeTimers()
    // The snapshot of the tick already shown, read again (a refill).
    emitNow(es, { event: 'state_snapshot', seq: LAST_SEQ + 1, data: world({ last_event_seq: LAST_SEQ }) })
    expect(marks()).toEqual([])
    // Events of the next tick without its snapshot: the frame is still tick 5.
    emitNow(es, ...commit(6, LAST_SEQ + 2, '201.00').slice(0, -1))
    expect(marks()).toEqual([])
    // Client state changes redraw, and commit nothing.
    fireEvent.click(layerButton('Messages'))
    fireEvent.click(increase())
    fireEvent.click(head('product:p_card'))
    drag(region(), [[50, 50]])
    act(() => session.setFlowGap('node', 80))
    expect(marks()).toEqual([])
    session.stop()
  })

  it('starts no mark on a world reload, and marks the first tick the new world commits', async () => {
    const { session, es } = await mount()
    vi.useFakeTimers()
    const fresh = world({ tick_id: 0, world_generation: 1, last_event_seq: 0 })
    emitNow(
      es,
      { event: 'world_restarting', seq: LAST_SEQ + 1, data: { world_generation: 1, reason: 'reload_requested' } },
      { event: 'world_restarted', seq: 1, data: { world_generation: 1, tick_id: 0, snapshot: fresh } },
      { event: 'state_snapshot', seq: 2, data: { ...fresh, last_event_seq: 1 } },
    )
    expect(session.getState().worldGeneration).toBe(1)
    expect(marks()).toEqual([])
    // A world whose tick id is above the one last drawn is still another world.
    const later = world({ tick_id: 9, world_generation: 2, last_event_seq: 0 })
    emitNow(
      es,
      { event: 'world_restarting', seq: 3, data: { world_generation: 2, reason: 'reload_requested' } },
      { event: 'world_restarted', seq: 1, data: { world_generation: 2, tick_id: 9, snapshot: later } },
      { event: 'state_snapshot', seq: 2, data: { ...later, last_event_seq: 1 } },
    )
    expect(session.getState().worldGeneration).toBe(2)
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('Flows: tick 9.')
    expect(marks()).toEqual([])
    // The Motion choice is kept, and the next commit of this world is marked.
    expect(flowsOf(session).motion).toBe(true)
    emitNow(es, ...commit(10, 3, '55.00').map((envelope) => (envelope.event === 'state_snapshot' ? { ...envelope, data: { ...envelope.data, world_generation: 2 } } : envelope)))
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('Flows: tick 10.')
    expect(markNames()).toEqual(TICK_MARKS)
    session.stop()
  })

  it('draws no mark for a tick whose flows are not held', async () => {
    const { session, es } = await mount({
      prepare: (server) => {
        server.handlers['GET /history/events'] = () => ({ status: 500, body: { detail: 'history is down' } })
      },
    })
    expect(session.getState().flowsHeldFrom).toBeNull()
    vi.useFakeTimers()
    // The snapshot of tick 6 arrives; none of its events was seen from the start.
    emitNow(es, { event: 'state_snapshot', seq: 70, data: world({ tick_id: 6, last_event_seq: 69 }) })
    expect(screen.getByTestId('flows-not-held')).toHaveTextContent('The flows of tick 6 are not held')
    expect(flowButtons()).toEqual([])
    expect(marks()).toEqual([])
    // A tick seen from its start is held, and marked.
    emitNow(es, ...commit(7, 71, '88.00'))
    expect(screen.queryByTestId('flows-not-held')).toBeNull()
    expect(markNames()).toEqual(TICK_MARKS)
    session.stop()
  })

  it('Population and Messages do not move: with only those layers on a committed tick draws no mark', async () => {
    const { session, es } = await mount()
    for (const layer of LAYER_NAMES) fireEvent.click(layerButton(layer))
    expect(layersPressed()).toEqual(['Population', 'Messages'])
    vi.useFakeTimers()
    emitNow(es, ...commit(6, LAST_SEQ + 1, '201.00'))
    expect(flowNames('messages')).toHaveLength(1)
    expect(populationLines().length).toBeGreaterThan(0)
    expect(marks()).toEqual([])
    // One layer of the two that move: its marks alone.
    fireEvent.click(layerButton('Payments'))
    emitNow(es, ...commit(7, LAST_SEQ + 20, '202.00'))
    expect(markNames()).toEqual(['settlement product:p_card>product:p_scheme'])
    session.stop()
  })

  it('with Motion off the edges and the amounts draw and no mark travels; turning it off stops the marks at once', async () => {
    const { session, es } = await mount()
    fireEvent.click(motionButton())
    expect(flowsOf(session).motion).toBe(false)
    vi.useFakeTimers()
    emitNow(es, ...commit(6, LAST_SEQ + 1, '201.00'))
    expect(screen.getByTestId('flows-frame')).toHaveTextContent('Flows: tick 6.')
    expect(marks()).toEqual([])
    // The same picture as with Motion on: stocks, edges and amounts of the tick.
    expect(stocksOf('pop:pop_a')[0]).toBe('Cash in hand | 201.00 USD')
    expect(flowNames('money')).toHaveLength(4)
    expect(flowNames('settlement')).toEqual(['Payments flow of tick 6 from Card One (p_card) to Scheme One (p_scheme): 13.00 USD (1 payment)'])
    expect(edgeRanks().filter((rank) => rank === 'money')).toHaveLength(2)
    expect(edgeRanks().filter((rank) => rank === 'settlement')).toHaveLength(1)
    // Turning it on starts nothing: no tick has just committed.
    fireEvent.click(motionButton())
    expect(marks()).toEqual([])

    emitNow(es, ...commit(7, LAST_SEQ + 20, '202.00'))
    expect(markNames()).toEqual(TICK_MARKS)
    pass(200)
    // Off, mid-travel: the marks are gone at once, and the figures stay.
    fireEvent.click(motionButton())
    expect(marks()).toEqual([])
    expect(flowNames('money')).toHaveLength(4)
    // On again before the 600 ms are over: the travel that was stopped does not resume.
    fireEvent.click(motionButton())
    expect(marks()).toEqual([])
    pass(1000)
    expect(marks()).toEqual([])
    session.stop()
  })

  it('starts off when the browser asks for reduced motion, and can be turned on', async () => {
    const asked: string[] = []
    vi.stubGlobal('matchMedia', (query: string) => {
      asked.push(query)
      return { matches: query === '(prefers-reduced-motion: reduce)', media: query, addEventListener: () => {}, removeEventListener: () => {} }
    })
    const { session, es } = await mount()
    expect(asked).toContain('(prefers-reduced-motion: reduce)')
    expect(flowsOf(session).motion).toBe(false)
    expect(motionButton()).toHaveAttribute('aria-pressed', 'false')
    vi.useFakeTimers()
    emitNow(es, ...commit(6, LAST_SEQ + 1, '201.00'))
    expect(flowNames('money')).toHaveLength(4)
    expect(marks()).toEqual([])
    // The operator may still ask for it.
    fireEvent.click(motionButton())
    expect(motionButton()).toHaveAttribute('aria-pressed', 'true')
    emitNow(es, ...commit(7, LAST_SEQ + 20, '202.00'))
    expect(markNames()).toEqual(TICK_MARKS)
    session.stop()
  })

  it('starts on when the browser does not ask for reduced motion', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener: () => {}, removeEventListener: () => {} }))
    const { session } = await mount()
    expect(flowsOf(session).motion).toBe(true)
    expect(motionButton()).toHaveAttribute('aria-pressed', 'true')
    session.stop()
  })
})

// ---------------------------------------------------------------- handoff 103: Focus control, Open in Flows, leaving and returning

// The `Focus` control is `components/FocusPicker`, tested there. These tests
// are of the section around it: a choice made in it is drawn.
describe('Flows: a focus chosen from the whole snapshot is drawn (handoff 103 criteria 1 and 2)', () => {
  const list = () => screen.getByRole('listbox', { name: 'Focus' })
  const entry = (key: string) => {
    const option = list().querySelector<HTMLElement>(`[role="option"][data-node-key="${key}"]`)
    if (!option) throw new Error(`the Focus list has no entry ${key}`)
    return option
  }

  it('choosing a node that is not on screen sets the focus, draws that neighborhood at the current hop count and fits the view', async () => {
    const { server, session, user } = await mount()
    const requests = server.calls.length
    // The first focus never reaches this vendor, at any hop count.
    expect(nodeKeys()).not.toContain('vendor:v_lone')
    const away = { x: -6000, y: 4000, zoom: 2.5 }
    act(() => session.setFlowView(away))

    await user.click(focusBox())
    expect(within(list()).getAllByRole('group').map((group) => group.getAttribute('aria-label'))).toEqual(['Vendors', 'Products', 'Pops', 'MAL'])
    await user.click(entry('vendor:v_lone'))
    expect(flowsOf(session).focus).toEqual({ kind: 'vendor', id: 'v_lone' })
    expect(focusedNodes()).toEqual(['vendor:v_lone'])
    expect(focusName()).toBe('vendor Lone Vendor (v_lone)')
    expect(nodeKeys()).toEqual(sorted(['vendor:v_lone', 'product:p_lone']))
    expect(hopCount()).toBe('1')
    expect(screen.getByTestId('flows-shown')).toHaveTextContent('2 of 14 nodes within 1 hop.')
    // Fitted on it, from wherever the view was.
    expect(viewOf(session)).not.toEqual(away)
    expectAllInView()
    expect(focusBox().value).toContain('v_lone')
    // Client state: nothing is asked of the server.
    expect(server.calls.length).toBe(requests)

    // A node of another kind, far from the last focus: MAL.
    await user.click(focusBox())
    await user.click(entry('mal:MAL_X'))
    expect(focusedNodes()).toEqual(['mal:MAL_X'])
    expect(nodeKeys()).toEqual(sorted(['mal:MAL_X', 'pop:pop_a', 'pop:pop_b']))
    expectAllInView()
    session.stop()
  })

  it('typing part of a label or of an id filters the list, and the entry left sets the focus from the keyboard', async () => {
    const { session, user } = await mount()
    await user.click(focusBox())
    await user.keyboard('lone pro')
    expect(within(list()).getAllByRole('option').map((option) => option.dataset.nodeKey)).toEqual(['product:p_lone'])
    await user.keyboard('{ArrowDown}{Enter}')
    expect(focusedNodes()).toEqual(['product:p_lone'])
    expect(nodeKeys()).toEqual(sorted(['product:p_lone', 'vendor:v_lone']))
    expectAllInView()

    // By id, whatever the case.
    await user.click(focusBox())
    await user.keyboard('POP_B')
    expect(within(list()).getAllByRole('option').map((option) => option.dataset.nodeKey)).toEqual(['pop:pop_b'])
    await user.keyboard('{ArrowDown}{Enter}')
    expect(focusedNodes()).toEqual(['pop:pop_b'])
    expect(flowsOf(session).focus).toEqual({ kind: 'pop', id: 'pop_b' })
    expect(nodeKeys()).toEqual(sorted(['pop:pop_b', 'product:p_card', 'mal:MAL_X']))
    session.stop()
  })

  it('on the default world a node outside the first neighborhood is chosen and drawn', async () => {
    const captured = defaultWorld()
    const { session, user } = await mount({ snapshot: captured.snapshot, records: captured.events })
    await user.click(focusBox())
    const listed = within(list()).getAllByRole('option').map((option) => option.dataset.nodeKey ?? '')
    // Every node of the snapshot is offered, shown or not.
    expect(sorted(listed)).toEqual(sorted([...flowsModule.buildGraph(captured.snapshot).nodes.keys()]))
    const shown = nodeKeys()
    const hidden = listed.filter((key) => !shown.includes(key))
    expect(hidden.length).toBeGreaterThan(0)
    const target = hidden[hidden.length - 1]
    await user.click(entry(target))
    expect(focusedNodes()).toEqual([target])
    expect(nodeKeys()).toContain(target)
    expectAllInView()
    expectCleanLayout()
    session.stop()
  })
})

describe('Flows: Open in Flows arrives on the named node (handoff 103 criterion 8, the Flows side)', () => {
  it('shows that node as the focus, fitted, with keyboard focus on its head, at the hop count Flows had', async () => {
    const { server, session, user } = await mountApp()
    await user.click(increase())
    const away = { x: -3000, y: 2000, zoom: 2.5 }
    act(() => session.setFlowView(away))
    await user.keyboard('1')
    expect(ui(session).section).toBe('world')
    const requests = server.calls.length
    let opened = false
    act(() => {
      opened = session.openInFlows({ kind: 'pop', id: 'pop_b' })
    })
    expect(opened).toBe(true)
    expect(ui(session).section).toBe('flows')
    expect(focusedNodes()).toEqual(['pop:pop_b'])
    expect(head('pop:pop_b')).toHaveFocus()
    // The hop count Flows already had in this session.
    expect(hopCount()).toBe('2')
    expect(viewOf(session)).not.toEqual(away)
    expectAllInView()
    expect(server.calls.length).toBe(requests)

    // A product id, from another section again.
    await user.keyboard('4')
    act(() => {
      session.openProductInFlows('p_rail')
    })
    expect(ui(session).section).toBe('flows')
    expect(focusedNodes()).toEqual(['product:p_rail'])
    expect(head('product:p_rail')).toHaveFocus()
    // From Flows itself the keyboard goes to the node as well.
    act(() => {
      session.openPartyInFlows('MAL_X')
    })
    expect(focusedNodes()).toEqual(['mal:MAL_X'])
    expect(head('mal:MAL_X')).toHaveFocus()
    session.stop()
  })

  it('uses the default hop count when Flows was not opened before, and stays put for an id the snapshot does not carry', async () => {
    const { session } = await serve({})
    render(<App session={session} />)
    await act(async () => {
      await settle()
    })
    expect(ui(session).section).toBe('world')
    let opened = true
    act(() => {
      opened = session.openPartyInFlows('nobody')
    })
    expect(opened).toBe(false)
    expect(ui(session).section).toBe('world')
    expect(screen.getByTestId('link-notice')).toHaveTextContent('nobody is not in the snapshot')

    act(() => {
      session.openInFlows({ kind: 'product', id: 'p_shop' })
    })
    expect(ui(session).section).toBe('flows')
    expect(hopCount()).toBe('1')
    expect(focusedNodes()).toEqual(['product:p_shop'])
    expect(head('product:p_shop')).toHaveFocus()
    expect(nodeKeys()).toEqual(sorted(['product:p_shop', 'vendor:v_acq', 'product:p_scheme', 'pop:pop_a']))
    expectAllInView()
    session.stop()
  })
})

describe('Flows: leaving and returning (spec 60 §Canvas)', () => {
  it('keeps the pan, the zoom, the gaps, the Motion choice and the dropped positions', async () => {
    const { session, user } = await mountApp()
    await user.click(increase())
    await user.click(motionButton())
    act(() => {
      session.setFlowGap('node', 100)
      session.setFlowGap('layer', 200)
    })
    drag(head('pop:pop_a'), [[140, -60]])
    drag(region(), [[-75, 33]])
    wheel(-300, [420, 260])
    const held = flowsOf(session)
    const drawn = HOP_2.map((key) => rectOf(nodeEl(key)))
    expect(Object.keys(held.dragged)).toEqual(['pop:pop_a'])

    await user.keyboard('2')
    expect(ui(session).section).toBe('pipeline')
    expect(screen.queryByRole('region', { name: 'Neighborhood diagram' })).toBeNull()
    await user.keyboard('8')
    expect(ui(session).section).toBe('flows')
    // Nothing was fitted or laid out again: the state is the one that was left.
    expect(flowsOf(session)).toBe(held)
    expectDrawnAt(held.view)
    expect(HOP_2.map((key) => rectOf(nodeEl(key)))).toEqual(drawn)
    expect(gapBox('Node gap')).toHaveValue(100)
    expect(gapBox('Layer gap')).toHaveValue(200)
    expect(motionButton()).toHaveAttribute('aria-pressed', 'false')
    expect(hopCount()).toBe('2')
    // Returning is not a commit: no mark.
    expect(marks()).toEqual([])
    session.stop()
  })
})

// ---------------------------------------------------------------- layout

interface Rect {
  left: number
  top: number
  right: number
  bottom: number
}

/** A node box or a label box, in diagram units, as its style places it. */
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
const labelBoxes = () => [...document.querySelectorAll<HTMLElement>('[data-edge-label]')]

/** No two node boxes overlap (spec 60 §Spacing and layout). */
function expectNoOverlap(): Rect[] {
  const drawn = nodes()
  const rects = drawn.map(rectOf)
  rects.forEach((a, i) =>
    rects.slice(i + 1).forEach((b, j) => {
      if (intersects(a, b)) throw new Error(`node ${drawn[i].dataset.node} overlaps node ${drawn[i + 1 + j].dataset.node}`)
    }),
  )
  return rects
}

/** No two node boxes overlap, no label box covers a node box, and no two
 *  label boxes overlap. */
function expectCleanLayout(): { nodeRects: Rect[]; labelRects: Rect[] } {
  const nodeRects = expectNoOverlap()
  const labels = labelBoxes()
  const labelRects = labels.map(rectOf)
  labelRects.forEach((a, i) =>
    labelRects.slice(i + 1).forEach((b, j) => {
      if (intersects(a, b)) throw new Error(`label ${labels[i].dataset.edgeLabel} overlaps label ${labels[i + 1 + j].dataset.edgeLabel}`)
    }),
  )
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

/** Every drawn node box, label box and line lies inside the viewport at the
 *  view the layer is drawn at: what `Fit` promises. */
function expectAllInView(size = FALLBACK): void {
  const view = drawnView()
  const drawn = [...nodes(), ...labelBoxes()]
  expect(drawn.length).toBeGreaterThan(0)
  const check = (where: string | undefined) => (value: number, low: number, high: number) => {
    if (value < low - 0.001 || value > high + 0.001) throw new Error(`${where} is outside the viewport: ${value} not in ${low}..${high}`)
  }
  for (const el of drawn) {
    const rect = rectOf(el)
    const on = check(el.dataset.node ?? el.dataset.edgeLabel)
    on(rect.left * view.zoom + view.x, 0, size.width)
    on(rect.right * view.zoom + view.x, 0, size.width)
    on(rect.top * view.zoom + view.y, 0, size.height)
    on(rect.bottom * view.zoom + view.y, 0, size.height)
  }
  // A line within one layer bulges beside its nodes, and a line led around a
  // box passes over or under it: those are shown whole as well.
  for (const path of document.querySelectorAll<SVGPathElement>('path[data-edge]')) {
    const on = check(`the line ${path.dataset.pair}`)
    for (const [x, y] of pointsOn(path, 16)) {
      on(x * view.zoom + view.x, 0, size.width)
      on(y * view.zoom + view.y, 0, size.height)
    }
  }
}

/** The two ends of the line of one pair: `M x y C …, x y`, with one `C`
 *  per curve of a line that is led around a box. */
function lineEnds(path: Element): { from: [number, number]; to: [number, number] } {
  const match = /^M (-?[\d.]+) (-?[\d.]+)(?: C -?[\d.]+ -?[\d.]+, -?[\d.]+ -?[\d.]+, (-?[\d.]+) (-?[\d.]+))+$/.exec(path.getAttribute('d') ?? '')
  if (!match) throw new Error(`not a line of the diagram: ${path.getAttribute('d')}`)
  return { from: [Number(match[1]), Number(match[2])], to: [Number(match[3]), Number(match[4])] }
}

/** The curves of one drawn line, each as its four points. */
function curvesOf(path: Element): [number, number][][] {
  const numbers = (path.getAttribute('d') ?? '').match(/-?[\d.]+/g)?.map(Number) ?? []
  // `M x y`, then three points for each curve.
  if (numbers.length < 8 || (numbers.length - 2) % 6 !== 0) throw new Error(`not a line of the diagram: ${path.getAttribute('d')}`)
  const points: [number, number][] = []
  for (let i = 0; i < numbers.length; i += 2) points.push([numbers[i], numbers[i + 1]])
  const curves: [number, number][][] = []
  for (let i = 0; i + 3 < points.length; i += 3) curves.push(points.slice(i, i + 4))
  return curves
}

/** Points along a drawn line, from its start to its end. */
function pointsOn(path: Element, perCurve = 80): [number, number][] {
  const out: [number, number][] = []
  for (const [p0, p1, p2, p3] of curvesOf(path)) {
    for (let i = 0; i <= perCurve; i++) {
      const t = i / perCurve
      const u = 1 - t
      const at = (axis: 0 | 1) => u * u * u * p0[axis] + 3 * u * u * t * p1[axis] + 3 * u * t * t * p2[axis] + t * t * t * p3[axis]
      out.push([at(0), at(1)])
    }
  }
  return out
}

const linePaths = () => [...document.querySelectorAll<SVGPathElement>('path[data-edge]')]
/** The line drawn for one pair of nodes, whichever end comes first. */
const lineOf = (x: string, y: string) => {
  const path = linePaths().find((el) => el.dataset.pair === `${x}|${y}` || el.dataset.pair === `${y}|${x}`)
  if (!path) throw new Error(`no line is drawn between ${x} and ${y}`)
  return path
}

/** No line runs behind the box of a node that is not one of its ends: a
 *  line can be followed from one end to the other. Returns how many lines
 *  were led around a box to make it so. */
function expectLinesClearOfNodes(): number {
  const boxes = nodes().map((el) => ({ key: el.dataset.node!, rect: rectOf(el) }))
  let led = 0
  for (const path of linePaths()) {
    const ends = (path.dataset.pair ?? '').split('|')
    expect(ends).toHaveLength(2)
    if (curvesOf(path).length > 1) led += 1
    for (const [x, y] of pointsOn(path)) {
      for (const { key, rect } of boxes) {
        if (ends.includes(key)) continue
        if (x > rect.left + 1 && x < rect.right - 1 && y > rect.top + 1 && y < rect.bottom - 1) {
          throw new Error(`the line between ${ends.join(' and ')} runs behind ${key} at ${Math.round(x)},${Math.round(y)}`)
        }
      }
    }
  }
  return led
}

describe('Flows: the layered layout (spec 60 §Spacing and layout)', () => {
  it('puts the hop-0 set in the left layer and each further hop in the next layer to the right, and sizes a node by its stock rows', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    const left = (key: string) => rectOf(nodeEl(key)).left
    // A layer is one node wide; between two layers lie the label lane and the layer gap.
    for (const key of HOP_2) expect(left(key) - left('vendor:v_zeta')).toBe(Number(nodeEl(key).dataset.distance) * (360 + 230 + 160))
    const heightOf = (key: string) => rectOf(nodeEl(key)).bottom - rectOf(nodeEl(key)).top
    expect(heightOf('vendor:v_zeta')).toBe(52)
    expect(heightOf('product:p_card')).toBe(52 + 4 * 20)
    expect(heightOf('pop:pop_a')).toBe(52 + 4 * 20)
    // Within a layer the boxes are stacked the node gap apart.
    for (const distance of ['0', '1', '2']) {
      const layer = nodes()
        .filter((el) => el.dataset.distance === distance)
        .map(rectOf)
        .sort((a, b) => a.top - b.top)
      layer.slice(1).forEach((rect, i) => expect(rect.top - layer[i].bottom).toBeGreaterThanOrEqual(48))
    }
    expectNoOverlap()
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

  it('draws each line from box to box on the facing sides, and sets its label on the middle of the line', async () => {
    const { session } = await mount()
    const ends = (x: string, y: string) => {
      const box = labelOf(x, y)!
      const [a, b] = box.dataset.edgeLabel!.split('|')
      return { box: rectOf(box), a: rectOf(nodeEl(a)), b: rectOf(nodeEl(b)), a_key: a }
    }
    // Two layers: the card (hop 0) and the scheme (hop 1). No other label is near.
    const across = ends('product:p_card', 'product:p_scheme')
    expect(across.a_key).toBe('product:p_card')
    const lines = [...document.querySelectorAll('path[data-edge]')].map(lineEnds)
    const mid = (rect: Rect) => (rect.top + rect.bottom) / 2
    // The line leaves the right side of the left box and enters the left side of the right box.
    expect(lines).toContainEqual({ from: [across.a.right, mid(across.a)], to: [across.b.left, mid(across.b)] })
    // Its label is centred on the middle of the line: in the lane between the layers.
    expect((across.box.left + across.box.right) / 2).toBe((across.a.right + across.b.left) / 2)
    expect(Math.abs(mid(across.box) - (mid(across.a) + mid(across.b)) / 2)).toBeLessThanOrEqual(1)
    expect(across.box.left).toBeGreaterThan(across.a.right)
    expect(across.box.right).toBeLessThan(across.b.left)
    expectCleanLayout()
    session.stop()
  })

  it('leads a line that spans two layers around the boxes of the layer between: its label sits on it and its mark runs along it', async () => {
    const { session, es, user } = await mount()
    await user.click(increase())
    // The card is in the left layer and the shop two layers to the right.
    expect(nodeEl('product:p_card').dataset.distance).toBe('0')
    expect(nodeEl('product:p_shop').dataset.distance).toBe('2')
    const card = rectOf(nodeEl('product:p_card'))
    const shop = rectOf(nodeEl('product:p_shop'))
    const mid = (rect: Rect) => (rect.top + rect.bottom) / 2
    const between = nodes()
      .filter((el) => el.dataset.distance === '1')
      .map(rectOf)
    expect(between).toHaveLength(5)
    // A straight run from the one to the other would pass behind a box of the layer between.
    const halfway: [number, number] = [(card.right + shop.left) / 2, (mid(card) + mid(shop)) / 2]
    expect(between.filter((node) => halfway[0] > node.left && halfway[0] < node.right && halfway[1] > node.top && halfway[1] < node.bottom)).toHaveLength(1)

    const path = lineOf('product:p_card', 'product:p_shop')
    // It still leaves and enters its two boxes on the facing sides.
    expect(lineEnds(path)).toEqual({ from: [card.right, mid(card)], to: [shop.left, mid(shop)] })
    // Three curves: to the way past the box, level along it, and on to the shop.
    const curves = curvesOf(path)
    expect(curves).toHaveLength(3)
    const stretch = curves[1]
    const y = stretch[0][1]
    for (const point of stretch) expect(point[1]).toBe(y)
    // It is level from before the layer between to after it, between two of
    // that layer's boxes and clear of each.
    expect(stretch[0][0]).toBeLessThan(between[0].left)
    expect(stretch[0][0]).toBeGreaterThan(card.right)
    expect(stretch[3][0]).toBeGreaterThan(between[0].right)
    expect(stretch[3][0]).toBeLessThan(shop.left)
    for (const node of between) expect(y <= node.top - 8 || y >= node.bottom + 8).toBe(true)
    expect(Math.min(...between.map((node) => node.top))).toBeLessThan(y)
    expect(Math.max(...between.map((node) => node.bottom))).toBeGreaterThan(y)
    // No line of the diagram runs behind a box, and this is the only one that had one in its way.
    expect(expectLinesClearOfNodes()).toBe(1)

    // Its label sits on the level stretch, in the middle of it.
    const box = labelOf('product:p_card', 'product:p_shop')!
    expect(within(box).getByRole('button')).toHaveAccessibleName(name.cardToShop)
    const label = rectOf(box)
    expect((label.left + label.right) / 2).toBe((stretch[0][0] + stretch[3][0]) / 2)
    expect(label.top).toBeLessThanOrEqual(y)
    expect(label.bottom).toBeGreaterThanOrEqual(y)
    expectCleanLayout()

    // A mark of a transfer from the card to the shop runs along that same line.
    const next = world({ tick_id: 6 })
    await emit(
      es,
      { event: 'tick_intake_window_opened', seq: LAST_SEQ + 1, data: { tick_id: 6, intake_window_ms: 0, tick_wall_clock_base_ms: 0 } },
      { event: 'value_transfer_event', seq: LAST_SEQ + 2, data: transfer(6, 'x6', { product: 'p_card' }, { product: 'p_shop' }, money('2.00')) },
      { event: 'tick_committed', seq: LAST_SEQ + 3, data: { tick_id: 6, inter_tick_wait_ms: 0 } },
      { event: 'state_snapshot', seq: LAST_SEQ + 4, data: { ...next, last_event_seq: LAST_SEQ + 3 } },
    )
    const travelling = marks().filter((el) => el.dataset.from === 'product:p_card' && el.dataset.to === 'product:p_shop')
    expect(travelling).toHaveLength(1)
    expect(travelling[0].style.getPropertyValue('--flow-mark-path')).toBe(`path('${lineOf('product:p_card', 'product:p_shop').getAttribute('d')}')`)
    session.stop()
  })

  it('a dropped node that stands in the way of a line is passed by too, and a line with no way around is left as it was', async () => {
    const { session } = await mount()
    // Hop 1: the card and the scheme are neighbours, and nothing is between them.
    const direct = lineOf('product:p_card', 'product:p_scheme').getAttribute('d')
    expect(curvesOf(lineOf('product:p_card', 'product:p_scheme'))).toHaveLength(1)
    expect(expectLinesClearOfNodes()).toBe(0)
    // Pop B is dropped on the middle of that line, in the lane between the layers.
    const card = rectOf(nodeEl('product:p_card'))
    const scheme = rectOf(nodeEl('product:p_scheme'))
    const popB = rectOf(nodeEl('pop:pop_b'))
    const centre = { x: (card.right + scheme.left) / 2, y: ((card.top + card.bottom) / 2 + (scheme.top + scheme.bottom) / 2) / 2 }
    act(() => session.setFlowNodePosition('pop:pop_b', { x: Math.round(centre.x - 180), y: Math.round(centre.y - (popB.bottom - popB.top) / 2) }))
    const moved = rectOf(nodeEl('pop:pop_b'))
    expect(centre.x).toBeGreaterThan(moved.left)
    expect(centre.x).toBeLessThan(moved.right)
    // The box reaches from the one layer to the other: the line has no room
    // to pass it, and stays the one curve it was. Nothing is thrown.
    expect(moved.left - card.right).toBeLessThan(40)
    expect(lineOf('product:p_card', 'product:p_scheme').getAttribute('d')).toBe(direct)

    // With room on both sides of the dropped box the line passes it.
    act(() => session.setFlowGap('layer', 320))
    const wideCard = rectOf(nodeEl('product:p_card'))
    const wideScheme = rectOf(nodeEl('product:p_scheme'))
    const middle = { x: (wideCard.right + wideScheme.left) / 2, y: ((wideCard.top + wideCard.bottom) / 2 + (wideScheme.top + wideScheme.bottom) / 2) / 2 }
    act(() => session.setFlowNodePosition('pop:pop_b', { x: Math.round(middle.x - 180), y: Math.round(middle.y - (popB.bottom - popB.top) / 2) }))
    const dropped = rectOf(nodeEl('pop:pop_b'))
    const behind = (path: Element) => pointsOn(path).filter(([x, y]) => x > dropped.left && x < dropped.right && y > dropped.top && y < dropped.bottom)
    const led = lineOf('product:p_card', 'product:p_scheme')
    expect(curvesOf(led)).toHaveLength(3)
    expect(behind(led)).toEqual([])
    // The line it was dropped on would have run behind it.
    const straight = document.createElementNS('http://www.w3.org/2000/svg', 'path')
    straight.setAttribute('d', `M ${wideCard.right} ${(wideCard.top + wideCard.bottom) / 2} C ${middle.x} ${(wideCard.top + wideCard.bottom) / 2}, ${middle.x} ${(wideScheme.top + wideScheme.bottom) / 2}, ${wideScheme.left} ${(wideScheme.top + wideScheme.bottom) / 2}`)
    expect(behind(straight).length).toBeGreaterThan(0)
    expect(lineEnds(led)).toEqual(lineEnds(straight))
    expectCleanLayout()
    // Reset layout puts the node back, and the line is the one curve again.
    act(() => session.resetFlowLayout())
    expect(curvesOf(lineOf('product:p_card', 'product:p_scheme'))).toHaveLength(1)
    session.stop()
  })

  it('a line within one layer bulges to the right and touches neither box', async () => {
    // The vendor pays its own product: both are in the hop-0 layer.
    const records = [rec(1, 5, 'settlement_resolution_event', resolution(5, 'inv_v', 'paid', money('1.00'), { debtor_agent_id: 'v_zeta', beneficiary_product_id: 'p_card' }))]
    const { session } = await mount({ records })
    const vendor = rectOf(nodeEl('vendor:v_zeta'))
    const card = rectOf(nodeEl('product:p_card'))
    expect(vendor.left).toBe(card.left)
    const path = document.querySelector('path[data-edge="settlement"]')!
    const line = lineEnds(path)
    // It leaves and enters on the right sides, and its control points lie to the right.
    expect(line.from[0]).toBe(vendor.right)
    expect(line.to[0]).toBe(card.right)
    const controls = /C (-?[\d.]+) -?[\d.]+, (-?[\d.]+) /.exec(path.getAttribute('d')!)!
    expect(Number(controls[1])).toBeGreaterThan(vendor.right)
    expect(Number(controls[2])).toBeGreaterThan(card.right)
    // Its label sits beside the layer, in the lane, and reads downwards.
    const box = labelOf('vendor:v_zeta', 'product:p_card')!
    expect(rectOf(box).left).toBeGreaterThan(vendor.right)
    expect(within(box).getByRole('button')).toHaveTextContent('↓ payment 1.00 USD')
    expectCleanLayout()
    session.stop()
  })

  it('moves the label of a flow that spans two layers off the layer between', async () => {
    const { session, user } = await mount()
    await user.click(increase())
    // The instrument is in layer 0 and the channel in layer 2.
    expect(nodeEl('product:p_card').dataset.distance).toBe('0')
    expect(nodeEl('product:p_shop').dataset.distance).toBe('2')
    const box = labelOf('product:p_card', 'product:p_shop')!
    expect(within(box).getByRole('button')).toHaveAccessibleName(name.cardToShop)
    // The middle of that line falls in the layer between; the label covers no node there.
    const middle = HOP_2.filter((key) => nodeEl(key).dataset.distance === '1').map((key) => rectOf(nodeEl(key)))
    expect(middle).toHaveLength(5)
    for (const node of middle) expect(intersects(rectOf(box), node)).toBe(false)
    expectCleanLayout()
    session.stop()
  })

  it('keeps tall label boxes apart, and Fit shows them with the nodes', async () => {
    // Eight currencies between the vendor (as debtor agent) and its product,
    // and as many between two products of layer 1: with Transfers off the
    // nodes are short, so the boxes are taller than what they lie between.
    const currencies = ['AED', 'CHF', 'EUR', 'GBP', 'JPY', 'NOK', 'SEK', 'USD']
    let seq = 0
    const records = currencies.flatMap((currency) => [
      rec(++seq, 5, 'settlement_resolution_event', resolution(5, `inv_v_${currency}`, 'paid', money('1.00', currency), { debtor_agent_id: 'v_zeta', beneficiary_product_id: 'p_card' })),
      rec(++seq, 5, 'settlement_resolution_event', resolution(5, `inv_s_${currency}`, 'paid', money('2.00', currency), { payer_product_id: 'p_scheme', beneficiary_product_id: 'p_rail' })),
      rec(++seq, 5, 'settlement_resolution_event', resolution(5, `inv_c_${currency}`, 'paid', money('3.00', currency), { payer_product_id: 'p_card', beneficiary_product_id: 'p_scheme' })),
    ])
    const { session, user } = await mount({ records })
    await user.click(layerButton('Transfers'))
    expect(flowButtons('settlement')).toHaveLength(24)
    const { labelRects } = expectCleanLayout()
    expect(labelRects).toHaveLength(3)
    // Every flow of a pair is in the one box of that pair.
    expect(within(labelOf('vendor:v_zeta', 'product:p_card')!).getAllByRole('button')).toHaveLength(8)
    expect(within(labelOf('product:p_scheme', 'product:p_rail')!).getAllByRole('button')).toHaveLength(8)
    expect(within(labelOf('product:p_card', 'product:p_scheme')!).getAllByRole('button')).toHaveLength(8)
    await user.click(canvasButton('Fit'))
    expectAllInView()
    session.stop()
  })

  it('draws one line per joined pair, ranked by the flows it carries', async () => {
    const { session, user } = await mount()
    // Structural edges at one hop: vendor–card, card–scheme, card–rail,
    // card–bank, card–pop_a, card–pop_b, bank–rail, bank–pop_a. One pair is
    // joined by flows only: pop_a–rail.
    expect(edgeRanks()).toHaveLength(9)
    const count = (rank: string) => edgeRanks().filter((r) => r === rank).length
    // Transfers: pop_a–rail, bank–card, card–pop_a. Payments alone: card–scheme.
    expect(count('money')).toBe(3)
    expect(count('settlement')).toBe(1)
    expect(count('structure')).toBe(5)
    await user.click(layerButton('Transfers'))
    // pop_a–rail still carries a payment.
    expect(count('money')).toBe(0)
    expect(count('settlement')).toBe(2)
    expect(count('structure')).toBe(7)
    await user.click(layerButton('Payments'))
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
    // The graph the section draws from: the one it sums the tick on. (The
    // session and the Focus control read the snapshot for themselves.)
    const sectionGraph = () => tickFlows.mock.calls[tickFlows.mock.calls.length - 1][0]
    const graph = sectionGraph()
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
    expect(sectionGraph()).toBe(graph)

    // A pan, a zoom and a gap are no reason to sum the tick or to read the
    // snapshot again: the figures are drawn as they were.
    tickFlows.mockClear()
    drag(layerEl(), [[40, 25]])
    wheel(-200, [300, 200])
    await user.click(canvasButton('Zoom in'))
    act(() => session.setFlowGap('node', 64))
    expect(tickFlows).not.toHaveBeenCalled()
    expect(buildGraph).not.toHaveBeenCalled()
    // A dropped node neither (the session checks the drop against the shown
    // set for itself; the section draws from the graph it has).
    drag(head('pop:pop_a'), [[90, 10]])
    expect(flowsOf(session).dragged).toHaveProperty(['pop:pop_a'])
    expect(tickFlows).not.toHaveBeenCalled()

    // The hop count, the focus and a layer walk the same graph.
    await user.click(increase())
    await user.click(head('product:p_card'))
    await user.click(layerButton('Messages'))
    expect(tickFlows).toHaveBeenCalled()
    for (const call of tickFlows.mock.calls) expect(call[0]).toBe(graph)

    // Only a new snapshot is a new graph.
    await emit(es, { event: 'state_snapshot', seq: LAST_SEQ + 5, data: world({ last_event_seq: LAST_SEQ + 4 }) })
    expect(sectionGraph()).not.toBe(graph)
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
    // Not colours: the line a mark travels along, and its size at the zoom.
    const geometry = new Set(['--flow-mark-path', '--flow-mark-scale'])
    for (const [selector, body] of rules) {
      for (const token of body.matchAll(/var\((--[\w-]+)/g)) {
        if (!allowed.has(token[1]) && !geometry.has(token[1])) throw new Error(`${selector} uses ${token[1]}`)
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

  it('draws nodes in panel and border, the focus node with the accent border, a Transfers edge in text, a Payments edge in muted and the traveling mark in accent', async () => {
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
    // Handoff 103: the traveling mark uses the accent colour, for both layers,
    // and it moves along the line: the path is the element's, the travel the rule's.
    expect(rule('.flow-mark-money')).toMatch(/background:\s*var\(--color-accent\)/)
    expect(rule('.flow-mark-settlement')).toMatch(/border:\s*3px solid var\(--color-accent\)/)
    expect(rule('.flow-mark')).toMatch(/offset-path:\s*var\(--flow-mark-path\)/)
    expect(rule('.flow-mark')).toMatch(/animation-name:\s*flow-mark-travel/)
    // The canvas clips and does not scroll; the layer is drawn from its corner.
    expect(rule('.flow-viewport')).toMatch(/overflow:\s*hidden/)
    expect(rule('.flow-viewport')).toMatch(/touch-action:\s*none/)
    expect(rule('.flow-layer')).toMatch(/transform-origin:\s*0 0/)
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
    expect(region()).toHaveClass('flow-viewport')
    expect(layerEl()).toHaveClass('flow-layer')
    expect(minimap()).toHaveClass('flow-minimap')
    // The alert tone is used nowhere in the section.
    expect(document.querySelector('.tone-alert')).toBeNull()
    await waitFor(() => expect(screen.getByTestId('flows-shown')).toBeInTheDocument())
    session.stop()
  })
})
