// Test doubles for the simulation server: a mocked `fetch` and a mocked
// `EventSource` (spec 70 §Web client). The ids below are fixture data of an
// invented world. Client code holds no id of its own.

import { Session } from '../session/session'
import type { EventSourceLike, SessionDeps } from '../session/session'
import type { Envelope, HistoryRecord, Payload, Snapshot } from '../types'

export class MockEventSource implements EventSourceLike {
  static instances: MockEventSource[] = []
  onopen: ((ev: unknown) => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null
  onerror: ((ev: unknown) => void) | null = null
  closed = false
  readonly url: string

  constructor(url: string) {
    this.url = url
    MockEventSource.instances.push(this)
  }

  /** The server accepted the stream. */
  open(): void {
    this.onopen?.({})
  }

  /** Deliver one stream envelope `{event, data, seq}`. */
  emit(envelope: Envelope): void {
    this.onmessage?.({ data: JSON.stringify(envelope) })
  }

  /** The transport failed or the server closed the stream. */
  fail(): void {
    this.onerror?.({})
  }

  close(): void {
    this.closed = true
  }

  static reset(): void {
    MockEventSource.instances = []
  }

  static get last(): MockEventSource {
    const es = MockEventSource.instances[MockEventSource.instances.length - 1]
    if (!es) throw new Error('no EventSource was opened')
    return es
  }
}

export interface Call {
  method: string
  /** Path with query string. */
  url: string
  path: string
  query: URLSearchParams
  body: Payload | null
}

type Handler = (call: Call) => { status?: number; body: unknown } | Promise<{ status?: number; body: unknown }>

export interface MockServer {
  /** What GET /snapshot returns. Replace or mutate it between steps. */
  snapshot: Snapshot
  /** What GET /history/events serves, filtered as the real endpoint does. */
  records: HistoryRecord[]
  /** `world_generation` of history responses; defaults to the snapshot's. */
  historyGeneration: number | null
  /** Overrides `retained_from_tick`; default is the lowest recorded tick. */
  retainedFrom: number | null
  /** Every request made, in order. */
  calls: Call[]
  /** Per-route overrides, keyed `"METHOD /path"`. */
  handlers: Record<string, Handler>
  /** When set, every request rejects with this error (server unreachable). */
  down: Error | null
  fetch: typeof fetch
  /** Requests to one route, e.g. `callsTo('POST', '/control/pause')`. */
  callsTo(method: string, path: string): Call[]
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

export function createServer(init: { snapshot?: Snapshot; records?: HistoryRecord[] } = {}): MockServer {
  const server: MockServer = {
    snapshot: init.snapshot ?? makeSnapshot(),
    records: init.records ?? [],
    historyGeneration: null,
    retainedFrom: null,
    calls: [],
    handlers: {},
    down: null,
    fetch: (async (input: RequestInfo | URL, reqInit?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const method = (reqInit?.method ?? 'GET').toUpperCase()
      const [path, queryString = ''] = url.split('?')
      const call: Call = {
        method,
        url,
        path,
        query: new URLSearchParams(queryString),
        body: typeof reqInit?.body === 'string' ? (JSON.parse(reqInit.body) as Payload) : null,
      }
      server.calls.push(call)
      if (server.down) throw server.down
      const override = server.handlers[`${method} ${path}`]
      if (override) {
        const res = await override(call)
        return json(res.status ?? 200, res.body)
      }
      if (method === 'GET' && path === '/snapshot') return json(200, server.snapshot)
      if (method === 'GET' && path === '/history/events') return json(200, historyResponse(server, call.query))
      if (method === 'POST' && path === '/control/pause') {
        return json(200, { ok: true, accepted: true, effect: 'pause_immediate', run_mode: 'paused', command_scope: 'world' })
      }
      if (method === 'POST' && path === '/control/resume') {
        return json(200, { ok: true, accepted: true, effect: 'immediate', run_mode: 'running', command_scope: 'world' })
      }
      if (method === 'POST' && path === '/control/next_day') {
        return json(200, { ok: true, accepted: true, effect: 'advance_one_tick', run_mode: 'paused', command_scope: 'world' })
      }
      if (method === 'POST' && path === '/control/speed') {
        const multiplier = Number(call.body?.multiplier ?? 1)
        return json(200, {
          ok: true,
          accepted: true,
          effect: 'speed_changed',
          run_mode: String(server.snapshot.run_mode ?? 'paused'),
          command_scope: 'world',
          speed_multiplier: multiplier,
        })
      }
      if (method === 'POST' && path === '/control/reload_config') {
        return json(200, { ok: true, accepted: true, reloaded: true, run_mode: 'paused', command_scope: 'world' })
      }
      if (method === 'POST' && path === '/control/shutdown') {
        return json(200, {
          ok: true,
          accepted: true,
          run_mode: 'shutting_down',
          grace_period_ms: 500,
          reconnect_after_ms: 2000,
          will_restart: false,
          command_scope: 'world',
        })
      }
      if (method === 'POST' && path === '/command') {
        return json(200, {
          command_id: call.body?.command_id,
          accepted: true,
          target_tick: Number(server.snapshot.tick_id ?? 0) + 1,
          processed_in_tick: null,
          rejection_reason: null,
          command_scope: 'agent',
        })
      }
      if (method === 'POST' && path.startsWith('/actions/')) {
        return json(200, {
          ok: true,
          accepted: true,
          action: path.slice('/actions/'.length),
          entity_type: call.body?.entity_type,
          entity_id: call.body?.entity_id,
          rejection_reason: null,
          command_scope: 'world',
        })
      }
      return json(404, { detail: 'Not Found' })
    }) as typeof fetch,
    callsTo(method, path) {
      return server.calls.filter((c) => c.method === method && c.path === path)
    },
  }
  return server
}

/** GET /history/events as spec 51 §Event history query defines it. */
export function historyResponse(server: MockServer, query: URLSearchParams) {
  const num = (name: string): number | null => (query.has(name) ? Number(query.get(name)) : null)
  const fromTick = num('from_tick')
  const toTick = num('to_tick')
  const afterSeq = num('after_seq')
  const limit = num('limit') ?? 500
  const names = query.getAll('event')
  const all = [...server.records].sort((a, b) => a.seq - b.seq)
  const matching = all.filter(
    (r) =>
      (fromTick === null || r.tick_id >= fromTick) &&
      (toTick === null || r.tick_id <= toTick) &&
      (afterSeq === null || r.seq > afterSeq) &&
      (names.length === 0 || names.includes(r.event)),
  )
  const page = matching.slice(0, limit)
  const ticks = all.map((r) => r.tick_id)
  return {
    world_generation: server.historyGeneration ?? Number(server.snapshot.world_generation ?? 0),
    retained_from_tick: server.retainedFrom ?? (ticks.length ? Math.min(...ticks) : null),
    retained_to_tick: ticks.length ? Math.max(...ticks) : null,
    events: page,
    next_after_seq: matching.length > page.length ? page[page.length - 1].seq : null,
  }
}

export function rec(seq: number, tick: number, event: string, data: Payload = {}): HistoryRecord {
  return { seq, tick_id: tick, event, data: { tick_id: tick, ...data } }
}

const money = (amount: string, currency = 'USD') => ({ amount, currency })

/** One `invoice_transaction_event` record: a payable fee invoice of the
 *  invented world unless `extra` says otherwise (spec 52). */
export function invoiceRec(seq: number, tick: number, invoiceId: string, extra: Payload = {}): HistoryRecord {
  return rec(seq, tick, 'invoice_transaction_event', {
    product_id: 'p_scheme',
    invoice_id: invoiceId,
    invoice_category: 'fee',
    fee_id: 'fee_scheme',
    settlement_demand_id: null,
    payment_due_date: '2030-03-09',
    creditor_agent_id: 'v_scheme',
    debtor_agent_id: 'v_issuer',
    amount: money('42.10'),
    status: 'invoiced',
    payable: true,
    ...extra,
  })
}

/** One `settlement_resolution_event` record of an invoice; `paid` unless
 *  another `final_status` is given. */
export function resolutionRec(
  seq: number,
  tick: number,
  invoiceId: string,
  finalStatus = 'paid',
  extra: Payload = {},
): HistoryRecord {
  return rec(seq, tick, 'settlement_resolution_event', {
    product_id: 'p_scheme',
    invoice_id: invoiceId,
    invoice_category: 'fee',
    creditor_agent_id: 'v_scheme',
    debtor_agent_id: 'v_issuer',
    settled_amount: money(finalStatus === 'paid' ? '42.10' : '0.00'),
    residual_amount: money(finalStatus === 'paid' ? '0.00' : '42.10'),
    mode: 'autopay',
    final_status: finalStatus,
    ...extra,
  })
}

/** A small invented world: two vendors, one Pop, `MAL`. */
export function makeSnapshot(overrides: Partial<Snapshot> = {}): Snapshot {
  return {
    tick_id: 5,
    engine_state: 'paused',
    run_mode: 'paused',
    intake_open: false,
    world_generation: 0,
    simulation_date: '2030-03-06',
    scenario_start_date_resolved: '2030-03-01',
    default_currency: 'USD',
    speed_multiplier: 1,
    effective_intake_window_ms: 900,
    effective_tick_wall_clock_base_ms: 1000,
    config: {
      intake_window_ms: 900,
      tick_wall_clock_base_ms: 1000,
      amount_scale_dp: 2,
      amount_rounding_mode: 'half_up',
      count_rounding_mode: 'half_up',
      debug_history_default_ticks: 3,
      debug_history_max_ticks: 10,
    },
    last_event_seq: 0,
    vendors: {
      v_issuer: {
        vendor_id: 'v_issuer',
        vendor_label: 'Issuer One',
        operational: true,
        products: {
          p_card: {
            product_id: 'p_card',
            product_label: 'Card One',
            product_class: 'RetailPayment-Card-Prepaid',
            pipeline_profile_id: 'card_profile',
            accepting_onboard: true,
            accepting_transact: false,
            onboarded_pop_count: 420,
            successful_transact_count: 31,
            successful_transact_amount: money('1234.50'),
            authorized_transact_count: 40,
            authorized_transact_amount: money('1500.00'),
            disabled_counterparties: ['pop_a'],
            customer_balance_amount: money('9000.00'),
            held_amount: money('265.50'),
          },
        },
      },
      v_scheme: {
        vendor_id: 'v_scheme',
        vendor_label: 'Scheme One',
        operational: true,
        products: {
          p_scheme: {
            product_id: 'p_scheme',
            product_label: 'Scheme Access',
            product_class: 'SinkChannelProduct',
            accepting_onboard: true,
            accepting_transact: true,
            onboarded_pop_count: 0,
            successful_transact_count: 31,
            successful_transact_amount: money('1234.50'),
            authorized_transact_count: 40,
            authorized_transact_amount: money('1500.00'),
            disabled_counterparties: [],
            message_pattern: 'dual_message',
            open_authorization_count: 9,
            open_authorization_amount: money('265.50'),
            open_refund_authorization_count: 1,
            open_refund_authorization_amount: money('5.00'),
          },
        },
      },
    },
    pops: {
      pop_a: {
        pop_id: 'pop_a',
        pop_label: 'Pop A',
        pop_count: 1000,
        own_funds: money('50000.00'),
        wallet_funds_total: money('59000.00'),
        mal_wallet_share: 0.8475,
        product_links: [
          {
            vendor_id: 'v_issuer',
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
      },
    },
    mal: {
      mal_id: 'MAL_X',
      mal_label: 'Market At Large',
      absorbed_txn_count: 700,
      absorbed_amount: money('14000.00'),
      tick_absorbed_txn_count: 70,
      tick_absorbed_amount: money('1400.00'),
      container_balance: money('14000.00'),
    },
    containers: [
      {
        agent_id: 'v_issuer',
        product_id: 'p_card',
        container_ref: 'customer_funds',
        pop_id: 'pop_a',
        path: '[Container][p_card][Customer][pop_a]',
        currency: 'USD',
        current_balance: 9000,
        movement_net: money('8800.00'),
        movement_count: 12,
      },
      {
        agent_id: 'v_issuer',
        product_id: 'p_card',
        container_ref: 'own_funds',
        pop_id: null,
        path: '[Container][Own-Funds][v_issuer]',
        currency: 'USD',
        current_balance: 15100.25,
        movement_net: money('100.25'),
        movement_count: 4,
      },
      {
        agent_id: 'v_scheme',
        product_id: 'p_scheme',
        container_ref: 'scheme_vault',
        pop_id: null,
        path: '[Vault][p_scheme]',
        currency: 'USD',
        current_balance: 777,
        movement_net: money('777.00'),
        movement_count: 3,
      },
    ],
    ledgers: [
      {
        product_id: 'p_card',
        ledger_ref: 'fee_payable',
        path: '[Payables][p_card][To-p_scheme]',
        currency: 'USD',
        net_amount: money('42.10'),
        posting_count: 6,
      },
      {
        product_id: 'p_scheme',
        ledger_ref: 'fee_receivable',
        path: '[Receivables][p_scheme][From-p_card]',
        currency: 'USD',
        net_amount: money('42.10'),
        posting_count: 6,
      },
    ],
    obligations: [
      {
        tick_id: 5,
        simulation_date: '2030-03-06',
        product_id: 'p_scheme',
        invoice_id: 'inv_fee_1',
        invoice_category: 'fee',
        fee_id: 'fee_scheme',
        settlement_demand_id: null,
        accrual_date: '2030-03-05',
        invoice_issue_date: '2030-03-06',
        payment_due_date: '2030-03-09',
        creditor_agent_id: 'v_scheme',
        debtor_agent_id: 'v_issuer',
        amount: money('42.10'),
        status: 'invoiced',
        payable: true,
        settlement_status: 'pending',
        on_hold: false,
        last_resolution: null,
      },
      {
        tick_id: 4,
        simulation_date: '2030-03-05',
        product_id: 'p_scheme',
        invoice_id: 'inv_sd_1',
        invoice_category: 'settlement_demand',
        fee_id: null,
        settlement_demand_id: 'sd_clearing',
        accrual_date: '2030-03-05',
        invoice_issue_date: '2030-03-05',
        payment_due_date: '2030-03-05',
        creditor_agent_id: 'v_scheme',
        debtor_agent_id: 'v_issuer',
        amount: money('1234.50'),
        status: 'invoiced',
        payable: true,
        settlement_status: 'pending',
        on_hold: true,
        last_resolution: {
          tick_id: 5,
          invoice_id: 'inv_sd_1',
          settled_amount: money('0.00'),
          residual_amount: money('1234.50'),
          mode: 'autopay_skipped_hold',
          final_status: 'failed',
        },
      },
    ],
    ...overrides,
  }
}

/** The event names of the closed-obligation read (spec 60 §Web client
 *  filters and World layout, Obligations). */
export const CLOSED_READ_EVENTS = ['invoice_transaction_event', 'settlement_resolution_event']

/** Whether a request is the closed-obligation read: those two event names
 *  and no upper tick bound (an Older block always has one). */
export function isClosedRead(call: Call): boolean {
  return (
    call.method === 'GET' &&
    call.path === '/history/events' &&
    !call.query.has('to_tick') &&
    call.query.getAll('event').join() === CLOSED_READ_EVENTS.join()
  )
}

export function closedReads(server: MockServer): Call[] {
  return server.calls.filter(isClosedRead)
}

export interface HeldRead {
  call: Call
  /** Answer it: with what the server holds now, or with the given response. */
  answer(response?: { status?: number; body: unknown }): void
}

/**
 * Hold every closed-obligation read from now on until the test answers it.
 * Other history requests are served as usual. Returns the reads held, in the
 * order they were made.
 */
export function holdClosedReads(server: MockServer): HeldRead[] {
  const held: HeldRead[] = []
  server.handlers['GET /history/events'] = (call) => {
    if (!isClosedRead(call)) return { body: historyResponse(server, call.query) }
    return new Promise((resolve) => {
      held.push({ call, answer: (response) => resolve(response ?? { body: historyResponse(server, call.query) }) })
    })
  }
  return held
}

/** Let pending promise chains and zero-delay timers run. */
export async function settle(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await new Promise<void>((resolve) => setTimeout(resolve, 0))
  }
}

/**
 * A session on the mocked server, connected and joined: snapshot read, window
 * filled, stream open. Returns the session and its stream. The join is
 * followed by the closed-obligation read (handoff 94): one more
 * GET /history/events, which `closedReads` picks out.
 */
export async function connect(
  server: MockServer,
  deps: Partial<SessionDeps> = {},
): Promise<{ session: Session; es: MockEventSource }> {
  const session = newSession(server, deps)
  session.start()
  await settle()
  const es = MockEventSource.last
  es.open()
  await settle()
  return { session, es }
}

/** A session on the mocked server that has not started. */
export function newSession(server: MockServer, deps: Partial<SessionDeps> = {}): Session {
  return new Session({ fetch: server.fetch, EventSource: MockEventSource, notifyDelayMs: 0, ...deps })
}
