// The web client session (ADR-0009 decision 13; spec 52 §Event history,
// §Shutdown and reconnect, §Manual reconnect; spec 60 §Web client).
//
// One object owns everything the page shows:
//   - the connection: GET /snapshot, fill from GET /history/events, SSE /events,
//     joined by `seq` so an event is applied once and none is skipped;
//   - current state: always the latest snapshot. Balances, obligations and
//     ledger totals are never accumulated from events;
//   - the windowed lists (Pipeline, Books, Accounts, Logs) and Messages;
//   - Older / Live;
//   - closed obligations, read from retained history (handoff 94);
//   - view state: section, sub-tabs, scopes, filters, selections, and the
//     in-app links that set them (spec 60 §In-app links);
//   - the Flows view state (focus, hop count, layers) and the mark of the
//     lowest tick whose events are held in full (handoff 95; spec 60
//     §Neighborhood flows). Flow figures are not held here: the section sums
//     the held lines of the snapshot's tick when it draws;
//   - how the Flows diagram is drawn (handoff 103; spec 60 §Flows navigation,
//     layout and layer names): the gaps, the Motion choice, where the
//     operator dropped a node, pan and zoom, and whether the view is still
//     to be fitted; and `Open in Flows`, the link that sets the focus;
//   - the commands, which only call the existing HTTP endpoints.
//
// It holds no vendor, product or Pop id: every id comes from the snapshot or
// from an event payload.

import { filterKey, filterKeys } from '../filters'
import type { FilterView } from '../filters'
import {
  HOPS_DEFAULT,
  buildGraph,
  clampGap,
  clampHops,
  clampZoom,
  defaultGaps,
  defaultLayers,
  defaultView,
  focusInSnapshot,
  neighborhood,
  resolveFocus,
} from '../flows'
import { LOG_TITLES, SECTION_EVENTS, fmtMs, formatEventLine } from '../format'
import { partyKind, productVendor } from '../scope'
import type {
  ClosedObligations,
  ConnState,
  Envelope,
  FlowLayer,
  FlowNodeRef,
  FlowPoint,
  FlowView,
  FocusTarget,
  HistoryRecord,
  InvoiceHistory,
  LogEntry,
  LogId,
  Message,
  Obligation,
  OlderInfo,
  Payload,
  SectionId,
  SessionState,
  Snapshot,
  Timing,
  Tone,
  UiState,
} from '../types'

export const LOG_IDS: readonly LogId[] = ['pipeline', 'books', 'accounts', 'logs']

/** Spec 60 §Web client: line cap per windowed list. */
export const LINE_CAP = 2000
/** Records per page of GET /history/events (spec 51: `limit` is 1..5000). */
export const HISTORY_PAGE_LIMIT = 2000
/** Depth used only when the snapshot carries no `debug_history_default_ticks`. */
const FALLBACK_HISTORY_TICKS = 7
/** Spec 52 §Manual reconnect: bounded connect timeout, at most 10 seconds. */
const CONNECT_TIMEOUT_MS = 10_000
const BACKOFF_START_MS = 1000
const BACKOFF_MAX_MS = 30_000

/** Never recorded by the server (spec 52 §History store), so never a duplicate. */
const LIFECYCLE_EVENTS = new Set(['world_restarting', 'world_restarted', 'world_restart_failed', 'server_shutdown'])

export type ControlAction = 'pause' | 'resume' | 'next_day' | 'reload_config' | 'shutdown'
export type GateCommand =
  | 'OpenOnboarding'
  | 'CloseOnboarding'
  | 'OpenTransacting'
  | 'CloseTransacting'
  | 'DisableTx'
  | 'EnableTx'
export type ObligationAction = 'pay_now' | 'hold' | 'release_hold'

export interface EventSourceLike {
  onopen: ((ev: unknown) => void) | null
  onmessage: ((ev: { data: string }) => void) | null
  onerror: ((ev: unknown) => void) | null
  close(): void
}

export interface SessionDeps {
  fetch?: typeof fetch
  EventSource?: new (url: string) => EventSourceLike
  now?: () => number
  connectTimeoutMs?: number
  /** Retries after `server_shutdown` with `will_restart = false` before "offline". */
  maxAttemptsNoRestart?: number
  /** Listeners are told of changes at most once per this many ms. */
  notifyDelayMs?: number
}

class GenerationMismatch extends Error {
  constructor(
    readonly expected: unknown,
    readonly got: unknown,
  ) {
    super(`history is for world generation ${String(got)}, snapshot for ${String(expected)}`)
  }
}

interface HistoryPage {
  records: HistoryRecord[]
  retainedFrom: number | null
  retainedTo: number | null
}

function int(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null
}

function errText(err: unknown): string {
  // An aborted request rejects with a DOMException named AbortError. It is
  // recognised by name: not every runtime makes it an instance of Error.
  if (typeof err === 'object' && err !== null && (err as { name?: unknown }).name === 'AbortError') return 'timed out'
  if (err instanceof Error) return err.message
  return String(err)
}

function clock(): string {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

function freshOlder(): Record<LogId, OlderInfo> {
  const one = (): OlderInfo => ({ fetchedLines: 0, fetchedOldestTick: null, busy: false })
  return { pipeline: one(), books: one(), accounts: one(), logs: one() }
}

/** No tick phase is known: the countdown shows nothing until the stream
 *  reports one. */
function freshTiming(): Timing {
  return {
    inIntake: false,
    intakeStartedAt: null,
    intakeMs: 0,
    processingStartedAt: null,
    processingMs: 0,
    committed: true,
  }
}

/** Spec 60 §Sub-tabs: a world reset returns every section to its first sub-tab
 *  and clears every scope selector. The primary section stays. */
export function initialUi(section: SectionId = 'world'): UiState {
  return {
    section,
    subtab: { world: 'summary', books: 'ledgers', accounts: 'balances' },
    scope: {},
    selected: { pipeline: null, books: null, accounts: null, logs: null, obligation: null, message: null },
  }
}

/** The shown set of a diagram with no node. */
const NO_NODES: ReadonlySet<string> = new Set()

function initialState(): SessionState {
  return {
    conn: 'idle',
    banner: null,
    reconnectAt: null,
    snapshot: null,
    runMode: 'idle',
    intakeOpen: false,
    tickId: 0,
    simulationDate: '',
    defaultCurrency: '',
    worldGeneration: null,
    speed: 1,
    amountScaleDp: 2,
    timing: freshTiming(),
    lastTickSummary: null,
    lastControl: null,
    lastAck: null,
    historyTicks: FALLBACK_HISTORY_TICKS,
    historyMaxTicks: null,
    lineCap: LINE_CAP,
    logs: { pipeline: [], books: [], accounts: [], logs: [] },
    older: freshOlder(),
    retainedFromTick: null,
    lastCommittedTick: null,
    messages: [],
    closed: freshClosed(),
    linkNotice: null,
    flows: {
      focus: null,
      hops: HOPS_DEFAULT,
      layers: defaultLayers(),
      gaps: defaultGaps(),
      motion: !prefersReducedMotion(),
      dragged: {},
      view: defaultView(),
      fitPending: true,
    },
    flowsHeldFrom: null,
    ui: initialUi(),
    resetCount: 0,
  }
}

function freshClosed(): ClosedObligations {
  return { status: 'none', records: [], retainedFromTick: null, error: null }
}

/** Event names the closed-obligation read asks for (spec 60 §Web client
 *  filters and World layout, Obligations). */
const CLOSED_OBLIGATION_EVENTS = ['invoice_transaction_event', 'settlement_resolution_event'] as const

/** Obligations status switch values; `open` is the default. */
export type ObligationStatus = 'open' | 'closed' | 'all'

export function obligationStatus(st: Pick<SessionState, 'ui'>): ObligationStatus {
  const value = st.ui.scope.obligationsStatus
  return value === 'closed' || value === 'all' ? value : 'open'
}

/**
 * What retained history holds per `invoice_id` (spec 60 §Web client filters
 * and World layout, Obligations): the records are applied in `seq` order,
 * whatever order they were read in, and the latest invoice payload and the
 * latest resolution are kept. A resolution whose invoice event is not
 * retained makes no entry. The entries are in issue order.
 */
function invoiceHistory(records: readonly HistoryRecord[]): InvoiceHistory[] {
  const byInvoice = new Map<string, InvoiceHistory>()
  const ordered = [...records].sort((a, b) => (int(a.seq) ?? 0) - (int(b.seq) ?? 0))
  for (const rec of ordered) {
    const data: Payload | null = rec.data && typeof rec.data === 'object' ? rec.data : null
    const id = data?.invoice_id
    const seq = int(rec.seq)
    // `seq` starts at 1 (spec 52 §Sequence numbers): a record without one
    // cannot be ordered against the others.
    if (data === null || typeof id !== 'string' || id === '' || seq === null || seq < 1) continue
    const held = byInvoice.get(id)
    if (rec.event === 'invoice_transaction_event') {
      byInvoice.set(id, {
        invoice: data,
        invoiceSeq: seq,
        resolution: held?.resolution ?? null,
        paidSeq: held?.paidSeq ?? 0,
      })
    } else if (rec.event === 'settlement_resolution_event') {
      // Kept without an invoice (`invoiceSeq` 0) until the end: the invoice
      // event of this id may follow it in `seq` order.
      byInvoice.set(id, {
        invoice: held?.invoice ?? {},
        invoiceSeq: held?.invoiceSeq ?? 0,
        resolution: data,
        paidSeq: data.final_status === 'paid' ? seq : (held?.paidSeq ?? 0),
      })
    }
  }
  return [...byInvoice.values()].filter((r) => r.invoiceSeq > 0).sort((a, b) => a.invoiceSeq - b.invoiceSeq)
}

/**
 * Closed obligations, from what retained history holds (spec 60 §Web client
 * filters and World layout, Obligations). An invoice is closed when it is not
 * in `obligations[]`, its invoice event is retained, and either that event is
 * not payable or a later resolution is `paid`. A paid resolution with no
 * retained invoice event makes no row. A closed row is never held.
 */
export function closedObligations(st: Pick<SessionState, 'closed' | 'snapshot'>): Obligation[] {
  const open = new Set((st.snapshot?.obligations ?? []).map((o) => o.invoice_id))
  const out: Obligation[] = []
  for (const rec of st.closed.records) {
    const id = rec.invoice.invoice_id
    if (typeof id !== 'string' || id === '' || open.has(id)) continue
    if (rec.invoice.payable !== false && !(rec.paidSeq > rec.invoiceSeq)) continue
    out.push({ ...rec.invoice, invoice_id: id, on_hold: false, last_resolution: rec.resolution })
  }
  return out
}

/** The first obligation that matches: an open row of the snapshot first
 *  (current state), then a closed row of retained history, the latest issued
 *  first. */
function matchObligation(
  st: Pick<SessionState, 'closed' | 'snapshot'>,
  match: (row: Obligation) => boolean,
): { row: Obligation; closed: boolean } | null {
  const open = (st.snapshot?.obligations ?? []).find(match)
  if (open) return { row: open, closed: false }
  const closed = closedObligations(st)
  for (let i = closed.length - 1; i >= 0; i--) {
    if (match(closed[i])) return { row: closed[i], closed: true }
  }
  return null
}

/** One obligation by `invoice_id`: an open row of the snapshot first, then a
 *  closed row of retained history. */
export function findObligation(
  st: Pick<SessionState, 'closed' | 'snapshot'>,
  invoiceId: string,
): { row: Obligation; closed: boolean } | null {
  return matchObligation(st, (o) => o.invoice_id === invoiceId)
}

// ---------------------------------------------------------------- pure selectors

/** The oldest tick a windowed list holds: the oldest tick fetched by Older,
 *  else the oldest tick among its lines, else the start of the window. */
export function oldestHeldTick(st: SessionState, log: LogId): number {
  const fetched = st.older[log].fetchedOldestTick
  if (fetched !== null) return fetched
  const entries = st.logs[log]
  if (entries.length) return entries.reduce((min, e) => (e.tick < min ? e.tick : min), entries[0].tick)
  const base = st.lastCommittedTick ?? st.tickId
  return Math.max(0, base - st.historyTicks + 1)
}

/** The lowest tick the server still retains: what its last history response
 *  said, moved forward by its retention depth as ticks commit (spec 52
 *  §History store: records of ticks `<= T - max` are removed). */
export function retainedFromEstimate(st: SessionState): number | null {
  let known = st.retainedFromTick
  if (st.historyMaxTicks !== null && st.lastCommittedTick !== null) {
    const estimate = Math.max(0, st.lastCommittedTick - st.historyMaxTicks + 1)
    known = known === null ? estimate : Math.max(known, estimate)
  }
  return known
}

/** Whether Older is enabled for a list, and the note shown beside it: the
 *  reason when disabled (criterion 13), else the block it would fetch. */
export function olderState(st: SessionState, log: LogId): { enabled: boolean; note: string } {
  const info = st.older[log]
  const held = info.fetchedLines ? ` · holding ${info.fetchedLines} older lines` : ''
  if (st.snapshot === null) return { enabled: false, note: `Older disabled: not connected${held}` }
  // Spec 60 §Web client, Shell: Older is disabled while no stream is live.
  if (!commandsEnabled(st)) return { enabled: false, note: `Older disabled: no live stream${held}` }
  if (info.busy) return { enabled: false, note: `Older: fetching…${held}` }
  if (st.logs[log].length >= st.lineCap) {
    return { enabled: false, note: `Older disabled: line cap ${st.lineCap} reached · Live returns to the window${held}` }
  }
  const oldest = oldestHeldTick(st, log)
  if (oldest <= 0) return { enabled: false, note: `Older disabled: tick 0 is held, nothing older exists${held}` }
  const retained = retainedFromEstimate(st)
  if (retained !== null && oldest <= retained) {
    return { enabled: false, note: `Older disabled: the server retains nothing before tick ${retained}${held}` }
  }
  return { enabled: true, note: `Older fetches ticks ${Math.max(0, oldest - st.historyTicks)}–${oldest - 1}${held}` }
}

/** Whether the browser asks for reduced motion: the Motion toggle of Flows
 *  then starts off (spec 60 §Motion). False where it cannot be asked. It is
 *  read once, when a session is made: the toggle is the operator's after. */
export function prefersReducedMotion(): boolean {
  try {
    return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches === true
      : false
  } catch {
    return false
  }
}

/**
 * Commands are sent only while the stream is live (spec 60 §Web client,
 * Shell; spec 12 §Web client): run-strip commands, gate commands, obligation
 * actions and Older. After Exit, between retries and while offline they are
 * disabled; Exit and Reconnect stay available.
 */
export function commandsEnabled(st: Pick<SessionState, 'conn'>): boolean {
  return st.conn === 'live'
}

/** Reconnect is offered whenever no stream is live and no attempt is running
 *  (spec 52 §Manual reconnect). */
export function canReconnect(conn: ConnState): boolean {
  return conn !== 'live' && conn !== 'connecting'
}

/** The single-budget countdown (spec 12 §Tick countdown interpretation):
 *  intake phase, then the processing slice of the same tick. */
export function countdownText(st: SessionState, now: number): string {
  if (st.conn === 'connecting') return 'Connecting…'
  if (st.conn === 'offline' || st.conn === 'exited') return ''
  if (st.reconnectAt !== null) return `Reconnect in: ${fmtMs(Math.max(0, st.reconnectAt - now))}`
  if (st.conn !== 'live' || st.runMode === 'paused') return ''
  const t = st.timing
  if (t.inIntake) {
    if (t.intakeStartedAt === null || t.intakeMs <= 0) return ''
    // A clock reading older than the phase start must not show more than the budget.
    return `Intake closes: ${fmtMs(Math.max(0, t.intakeMs - Math.max(0, now - t.intakeStartedAt)))}`
  }
  if (t.processingStartedAt === null || t.processingMs <= 0) return ''
  const remaining = t.processingMs - Math.max(0, now - t.processingStartedAt)
  if (remaining > 0) return `Processing: ${fmtMs(remaining)}`
  // The budget is spent. Before the commit that is an overrun; after it the
  // next tick is about to open.
  return t.committed ? '' : 'Processing: overrun'
}

// ---------------------------------------------------------------- the session

export class Session {
  private s: SessionState = initialState()
  private view: SessionState = this.s
  // Everything starts dirty, so the first `getState()` already returns copies
  // of the lists: a state object handed out is never changed in place.
  private dirty = true
  private dirtyLogs = new Set<LogId>(LOG_IDS)
  private dirtyMessages = true
  private listeners = new Set<() => void>()
  private notifyTimer: ReturnType<typeof setTimeout> | null = null

  private readonly deps: SessionDeps
  private epoch = 0
  private es: EventSourceLike | null = null
  private buffering = false
  private buffer: Envelope[] = []
  private retryTimer: ReturnType<typeof setTimeout> | null = null
  private connectTimer: ReturnType<typeof setTimeout> | null = null

  // Retry policy (spec 52 §Shutdown and reconnect).
  private shutdownReceived = false
  private willRestart = false
  private reconnectAfterMs = 2000
  private attemptsSinceShutdown = 0
  private backoffMs = BACKOFF_START_MS
  /** A `server_shutdown` was received: the next successful connect is a new
   *  session and clears accumulated world state first (spec 52 §Manual reconnect). */
  private resetOnConnect = false

  // The join (spec 52 §Client use of history).
  private maxAppliedSeq = 0
  private lastSnapshotSeq = 0
  private lastTickId: number | null = null
  private currentTick = 0
  private nextId = 1

  /** Per list: the oldest held tick an Older that placed nothing started
   *  from; null when no such look-back is pending. */
  private emptyLookBackFrom: Record<LogId, number | null> = { pipeline: null, books: null, accounts: null, logs: null }
  /** A Next Day this client asked for whose tick has not opened yet. */
  private nextDayPending = false

  /** One-shot request to move keyboard focus, set by an in-app link that
   *  navigated and taken by the view that owns the target. */
  private focusRequest: FocusTarget | null = null
  /** Rises with each move the operator makes themselves: a section or
   *  sub-tab change, or a link that navigates at once. A link that waits for
   *  a read compares it, so a late answer does not move an operator who has
   *  moved on (spec 60 §In-app links). */
  private moves = 0

  // The closed-obligation read (handoff 94). One is in flight at most.
  // `closedToken` names it: an answer that arrives after the stream ended,
  // after Exit or after a world reset belongs to no read and is not written.
  private closedInFlight: Promise<void> | null = null
  private closedRelease: (() => void) | null = null
  private closedToken = 0
  /** A snapshot arrived while a read was in flight: read once more after it. */
  private closedAgain = false
  /** `closed.status` before the read in flight set it to `loading`. */
  private closedBefore: ClosedObligations['status'] = 'none'

  private refreshInFlight: Promise<void> | null = null
  private refreshAgain = false

  /**
   * Flows section (handoff 95): the snapshot shown is of a tick whose events
   * the lists may not hold yet. That is so between the snapshot read of a
   * connect and its fill, and after a read made while the stream is live
   * overtook the stream. While it is so, `flowsHeldFrom` is given out as
   * null: the mark itself (`s.flowsHeldFrom`) is kept, because it is still
   * true of the events applied so far.
   */
  private frameAhead = false
  /** The last answer of `flowShown`, and what it was the answer for. */
  private flowShownHeld: { snapshot: Snapshot; kind: FlowNodeRef['kind']; id: string; hops: number; shown: ReadonlySet<string> } | null = null
  /** Rises with each Live, so an Older answer that arrives after it is not placed. */
  private liveCount: Record<LogId, number> = { pipeline: 0, books: 0, accounts: 0, logs: 0 }

  constructor(deps: SessionDeps = {}) {
    this.deps = deps
  }

  // ---- store plumbing

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  /** The current state. The object is replaced only when something changed,
   *  so it is safe as a `useSyncExternalStore` snapshot. */
  getState = (): SessionState => {
    if (this.dirty) {
      const logs = { ...this.view.logs }
      for (const id of this.dirtyLogs) logs[id] = this.s.logs[id].slice()
      this.view = {
        ...this.s,
        flowsHeldFrom: this.frameAhead ? null : this.s.flowsHeldFrom,
        logs,
        messages: this.dirtyMessages ? this.s.messages.slice() : this.view.messages,
      }
      this.dirty = false
      this.dirtyLogs.clear()
      this.dirtyMessages = false
    }
    return this.view
  }

  /** Tell listeners now instead of at the next coalesced notification. */
  flush(): void {
    if (this.notifyTimer !== null) {
      clearTimeout(this.notifyTimer)
      this.notifyTimer = null
    }
    for (const listener of [...this.listeners]) listener()
  }

  private changed(log?: LogId): void {
    this.dirty = true
    if (log) this.dirtyLogs.add(log)
    if (this.notifyTimer === null) {
      this.notifyTimer = setTimeout(() => {
        this.notifyTimer = null
        for (const listener of [...this.listeners]) listener()
      }, this.deps.notifyDelayMs ?? 16)
    }
  }

  private now(): number {
    return this.deps.now ? this.deps.now() : Date.now()
  }

  private http(path: string, init?: RequestInit): Promise<Response> {
    const impl = this.deps.fetch ?? globalThis.fetch
    return impl(path, init)
  }

  // ---- lines

  private append(log: LogId, entry: Omit<LogEntry, 'id' | 'ts'>): void {
    const list = this.s.logs[log]
    list.push({ ...entry, id: this.nextId++, ts: clock() })
    const excess = list.length - this.s.lineCap
    if (excess > 0) this.dropOldest(log, excess)
    this.changed(log)
  }

  /** A client notice: a Logs line with no stream payload. It belongs to the
   *  tick that was current when it was written (spec 60 §Window). */
  private notice(text: string, tone: Tone = 'muted'): void {
    this.append('logs', { seq: null, tick: this.currentTick, event: null, data: null, text, tone })
  }

  /** Drop the oldest `count` lines of a list. Fetched (Older) lines sit at the
   *  top, so they go first. A dropped selected line clears its selection
   *  (spec 60 §Selection follows the line). */
  private dropOldest(log: LogId, count: number): void {
    if (count <= 0) return
    const dropped = this.s.logs[log].splice(0, count)
    if (!dropped.length) return
    const info = this.s.older[log]
    if (info.fetchedLines) {
      const left = Math.max(0, info.fetchedLines - dropped.length)
      // The look-back mark describes the fetched block. Once the cap has
      // dropped every fetched line the list is the plain window again, and
      // the next Older must start before the oldest line actually held.
      this.s.older = {
        ...this.s.older,
        [log]: { ...info, fetchedLines: left, fetchedOldestTick: left === 0 ? null : info.fetchedOldestTick },
      }
    }
    const selected = this.s.ui.selected[log]
    if (selected !== null && dropped.some((e) => e.id === selected)) {
      this.s.ui = { ...this.s.ui, selected: { ...this.s.ui.selected, [log]: null } }
    }
    this.changed(log)
  }

  /** Drop every line of a tick `<= cutoff`. Only for a list that holds no
   *  fetched block. */
  private trimLog(log: LogId, cutoff: number): void {
    const list = this.s.logs[log]
    let n = 0
    while (n < list.length && list[n].tick <= cutoff) n++
    this.dropOldest(log, n)
    // A line can sit above lines of an older tick: the reset notice is of the
    // new world's tick, and the fill that follows it starts N ticks earlier.
    // Those lines leave with their own tick, wherever they sit.
    if (!list.some((e) => e.tick <= cutoff)) return
    const kept = list.filter((e) => e.tick > cutoff)
    const selected = this.s.ui.selected[log]
    if (selected !== null && !kept.some((e) => e.id === selected)) {
      this.s.ui = { ...this.s.ui, selected: { ...this.s.ui.selected, [log]: null } }
    }
    list.splice(0, list.length, ...kept)
    this.changed(log)
  }

  /** Trim one list to the window, and drop the mark of a look-back that
   *  placed no line once the tick it started from has left the window: the
   *  mark is then no longer next to the list, and a block counted from it
   *  would leave a hole of ticks below it. */
  private trimToWindow(log: LogId, cutoff: number): void {
    this.trimLog(log, cutoff)
    const anchor = this.emptyLookBackFrom[log]
    if (anchor !== null && cutoff >= anchor) {
      this.emptyLookBackFrom[log] = null
      this.s.older = { ...this.s.older, [log]: { ...this.s.older[log], fetchedOldestTick: null } }
      this.changed()
    }
  }

  /** Spec 60 §Window: when tick T commits, drop every windowed entry of a
   *  tick `<= T - N`. A list holding blocks fetched by Older is not trimmed by
   *  the window, only by the line cap. Neither is a list whose Older fetch is
   *  in flight: its block is the N ticks before the oldest tick held when it
   *  was asked for, so that tick must still be held when the block is placed.
   *  Unread messages are exempt. */
  private trimWindow(committedTick: number): void {
    const cutoff = committedTick - this.s.historyTicks
    for (const log of LOG_IDS) {
      const info = this.s.older[log]
      if (info.fetchedLines > 0 || info.busy) continue
      this.trimToWindow(log, cutoff)
    }
    const kept = this.s.messages.filter((m) => !(m.message.read && m.tick <= cutoff))
    if (kept.length !== this.s.messages.length) {
      this.s.messages = kept
      this.dirtyMessages = true
      const selected = this.s.ui.selected.message
      if (selected !== null && !kept.some((m) => m.id === selected)) {
        this.s.ui = { ...this.s.ui, selected: { ...this.s.ui.selected, message: null } }
      }
      this.changed()
    }
  }

  // ---- world reset

  /** Clear sections, selectors, fetched blocks and message read state
   *  (criterion 15). The primary section stays where the operator left it. */
  private resetWorld(reason: string, newTick = 0): void {
    for (const log of LOG_IDS) {
      this.s.logs[log].length = 0
      this.dirtyLogs.add(log)
    }
    this.s.older = freshOlder()
    this.emptyLookBackFrom = { pipeline: null, books: null, accounts: null, logs: null }
    this.nextDayPending = false
    // What a link selected is gone with its world.
    this.focusRequest = null
    this.s.messages = []
    this.dirtyMessages = true
    // A read in flight is of the old world: its answer is not written.
    this.cancelClosedRead()
    this.s.closed = freshClosed()
    this.s.linkNotice = null
    // Spec 60 §Neighborhood flows: a world reload keeps the focus and the hop
    // count (the focus is checked against the new snapshot when it arrives).
    // The layer toggles return to their defaults like every other selector.
    // Handoff 103: the gaps and the Motion choice are kept, the dragged
    // positions are cleared, and pan and zoom return to `Fit`.
    this.s.flows = { ...this.s.flows, layers: defaultLayers(), dragged: {}, fitPending: true }
    this.s.flowsHeldFrom = null
    this.frameAhead = false
    this.s.snapshot = null
    this.s.lastTickSummary = null
    this.s.retainedFromTick = null
    this.s.lastCommittedTick = null
    this.s.worldGeneration = null
    this.s.lastAck = null
    // The tick the old world was in never commits in the new one.
    this.s.timing = freshTiming()
    this.s.ui = initialUi(this.s.ui.section)
    this.s.resetCount += 1
    this.maxAppliedSeq = 0
    this.lastSnapshotSeq = 0
    this.lastTickId = null
    // The notice belongs to the tick of the world it announces, so the
    // window does not drop it at once when that world is past tick N.
    this.currentTick = newTick
    this.notice(`world_state_reset reason=${reason}`, 'warning')
  }

  // ---- snapshot

  /**
   * Replace current state with a snapshot. `authoritative` is true for a
   * snapshot from the stream and for the read that starts a connect: a changed
   * generation or a tick that moved backwards then means a new world. A read
   * made while the stream is live is not authoritative: when the stream has
   * already delivered a newer snapshot, the read is dropped. That includes a
   * read answered by a world the stream has since replaced: within one server
   * process `world_generation` only rises, so a lower one is the older world.
   */
  private applySnapshot(snap: Snapshot, authoritative: boolean): boolean {
    const gen = typeof snap.world_generation === 'number' ? snap.world_generation : 0
    const tick = int(snap.tick_id) ?? 0
    const last = int(snap.last_event_seq)
    const genChanged = this.s.worldGeneration !== null && gen !== this.s.worldGeneration
    const tickRegressed = this.lastTickId !== null && tick < this.lastTickId
    if (!authoritative) {
      if (genChanged && gen < (this.s.worldGeneration ?? 0)) return false
      if (!genChanged && (tickRegressed || (last !== null && last < this.lastSnapshotSeq))) return false
    }
    if (genChanged || tickRegressed) {
      this.resetWorld(
        `snapshot mismatch: gen ${String(this.s.worldGeneration)}->${gen}, tick ${String(this.lastTickId)}->${tick}`,
        tick,
      )
    }
    const s = this.s
    // Handoff 95: a snapshot from the stream follows every event of its tick.
    // A read made while the stream is live can overtake the stream: it is of
    // a later tick whose commit the stream has not delivered yet, so that
    // tick's events are still arriving. Its flows are not held until the
    // commit has been applied (`applyEnvelope`).
    if (authoritative) this.frameAhead = false
    else if (tick > s.tickId && (s.lastCommittedTick === null || tick > s.lastCommittedTick)) this.frameAhead = true
    s.snapshot = snap
    // A focus the snapshot no longer carries returns to the first vendor
    // (spec 60 §Neighborhood flows); the hop count stays.
    // The diagram is then another neighborhood, so the view is fitted to it.
    if (s.flows.focus !== null && !focusInSnapshot(snap, s.flows.focus)) s.flows = { ...s.flows, focus: null, fitPending: true }
    // A dropped node keeps its place only while it is still shown.
    this.pruneFlowDragged()
    s.worldGeneration = gen
    this.lastTickId = tick
    this.currentTick = Math.max(this.currentTick, tick)
    s.tickId = tick
    s.runMode = String(snap.run_mode ?? snap.engine_state ?? 'idle')
    s.intakeOpen = Boolean(snap.intake_open)
    s.simulationDate = typeof snap.simulation_date === 'string' ? snap.simulation_date : ''
    s.defaultCurrency = typeof snap.default_currency === 'string' ? snap.default_currency : ''
    if (typeof snap.speed_multiplier === 'number') s.speed = snap.speed_multiplier

    const cfg = snap.config ?? {}
    const dp = int(cfg.amount_scale_dp)
    if (dp !== null && dp >= 0) s.amountScaleDp = dp
    // Spec 60 §Web client: depth is `debug_history_default_ticks`, clamped to
    // `debug_history_max_ticks`.
    const max = int(cfg.debug_history_max_ticks)
    const def = int(cfg.debug_history_default_ticks)
    let depth = def !== null && def >= 1 ? def : FALLBACK_HISTORY_TICKS
    if (max !== null && max >= 1 && depth > max) depth = max
    s.historyTicks = depth
    s.historyMaxTicks = max !== null && max >= 1 ? max : null

    this.lastSnapshotSeq = last ?? 0

    // Spec 60 §Selected-row detail: when the selected row leaves the list,
    // the selection clears.
    this.dropLostObligationSelection()
    this.changed()
    return true
  }

  /** Spec 60 §Selected-row detail: a row removed by a snapshot or by the
   *  window clears for real. An invoice that left `obligations[]` is still a
   *  row while retained history holds its invoice event: it is, or is about
   *  to be read as, a closed obligation. */
  private dropLostObligationSelection(): void {
    const s = this.s
    const selected = s.ui.selected.obligation
    if (selected === null) return
    if ((s.snapshot?.obligations ?? []).some((o) => o.invoice_id === selected)) return
    if (s.closed.records.some((r) => r.invoice.invoice_id === selected)) return
    s.ui = { ...s.ui, selected: { ...s.ui.selected, obligation: null } }
    this.changed()
  }

  /** Run one request, aborted after `timeoutMs` when a bound is given
   *  (spec 52 §Manual reconnect: a connect attempt has a bounded timeout). */
  private async bounded<T>(timeoutMs: number | undefined, run: (signal?: AbortSignal) => Promise<T>): Promise<T> {
    if (timeoutMs === undefined || typeof AbortController === 'undefined') return run()
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), timeoutMs)
    try {
      return await run(controller.signal)
    } finally {
      clearTimeout(timer)
    }
  }

  private readSnapshot(timeoutMs?: number): Promise<Snapshot> {
    return this.bounded(timeoutMs, async (signal) => {
      const r = await this.http('/snapshot', { signal })
      if (!r.ok) throw new Error(`GET /snapshot returned HTTP ${r.status}`)
      const body: unknown = await r.json()
      if (typeof body !== 'object' || body === null) throw new Error('GET /snapshot returned no object')
      return body as Snapshot
    })
  }

  /** Read GET /snapshot while the session runs (after an operator action).
   *  Calls made while one read is in flight are folded into one more read. */
  refreshSnapshot(): Promise<void> {
    if (this.refreshInFlight) {
      this.refreshAgain = true
      return this.refreshInFlight
    }
    const epoch = this.epoch
    const run = async (): Promise<void> => {
      try {
        do {
          this.refreshAgain = false
          const snap = await this.readSnapshot()
          if (epoch !== this.epoch) return
          this.applySnapshot(snap, false)
        } while (this.refreshAgain)
      } catch (err) {
        this.notice(`snapshot read failed: ${errText(err)}`, 'alert')
      } finally {
        this.refreshInFlight = null
      }
    }
    this.refreshInFlight = run()
    return this.refreshInFlight
  }

  // ---- history

  /**
   * Every record of one query to GET /history/events, following
   * `next_after_seq` until it is null (spec 51 §Event history query).
   *
   * Null when the read was given up between two pages: `cancelled` is asked
   * before each further page, and once it says so no request follows (spec 12
   * §Web client: after Exit, and while no stream is live, nothing is sent).
   * The pages already read are no whole answer, so none is returned.
   */
  private async fetchHistory(q: {
    fromTick: number
    toTick?: number
    events?: readonly string[]
    afterSeq?: number
    generation: number | null
    /** Bound on each page request; set while a connect attempt waits on it. */
    timeoutMs?: number
    /** True once whoever asked no longer waits for the answer. */
    cancelled?: () => boolean
  }): Promise<HistoryPage | null> {
    const records: HistoryRecord[] = []
    let retainedFrom: number | null = null
    let retainedTo: number | null = null
    let afterSeq: number | null = q.afterSeq ?? null
    for (;;) {
      const params = new URLSearchParams()
      params.append('from_tick', String(q.fromTick))
      params.append('limit', String(HISTORY_PAGE_LIMIT))
      if (q.toTick !== undefined) params.append('to_tick', String(q.toTick))
      for (const name of q.events ?? []) params.append('event', name)
      if (afterSeq !== null) params.append('after_seq', String(afterSeq))
      const body = await this.bounded(q.timeoutMs, async (signal) => {
        const r = await this.http(`/history/events?${params.toString()}`, { signal })
        if (!r.ok) {
          let reason = ''
          try {
            const rejected = (await r.json()) as { detail?: { rejection_reason?: unknown } }
            if (rejected.detail && typeof rejected.detail === 'object') {
              reason = String(rejected.detail.rejection_reason ?? '')
            }
          } catch {
            // no JSON body: the status alone is the reason
          }
          throw new Error(`GET /history/events returned HTTP ${r.status}${reason ? ` (${reason})` : ''}`)
        }
        return (await r.json()) as Partial<{
          world_generation: number
          retained_from_tick: number | null
          retained_to_tick: number | null
          events: HistoryRecord[]
          next_after_seq: number | null
        }>
      })
      if (typeof body !== 'object' || body === null) throw new Error('GET /history/events returned no object')
      if (q.generation !== null && body.world_generation !== q.generation) {
        throw new GenerationMismatch(q.generation, body.world_generation)
      }
      retainedFrom = int(body.retained_from_tick)
      retainedTo = int(body.retained_to_tick)
      for (const rec of body.events ?? []) {
        if (rec && typeof rec === 'object') records.push(rec)
      }
      const next = int(body.next_after_seq)
      // A cursor that does not advance would ask for the same page for ever.
      if (next === null || (afterSeq !== null && next <= afterSeq)) break
      if (q.cancelled?.()) return null
      afterSeq = next
    }
    return { records, retainedFrom, retainedTo }
  }

  private noteRetention(page: HistoryPage): void {
    if (page.retainedFrom === null) return
    const known = this.s.retainedFromTick
    this.s.retainedFromTick = known === null ? page.retainedFrom : Math.max(known, page.retainedFrom)
    this.changed()
  }

  private applyRecords(records: HistoryRecord[]): number {
    let applied = 0
    for (const rec of records) {
      const env: Envelope = { event: String(rec.event ?? ''), data: rec.data, seq: rec.seq }
      if (this.applyEnvelope(env, false, int(rec.tick_id))) applied += 1
    }
    return applied
  }

  /**
   * Flows section (handoff 95). The fill or the join has just applied every
   * record of the ticks from `fromTick` on that this client had not applied:
   * those with a `seq` above `before`, the highest `seq` applied until then.
   *
   * - `before` is 0: nothing of this world had been applied, so every event
   *   of those ticks is now held.
   * - Otherwise the events up to `before` are the ones this client applied
   *   itself, and they are whole only from the mark it held: a record with a
   *   `seq` at or below `before` is skipped by the join, also when this
   *   client never saw it (an earlier fill and join failed). The mark stays
   *   where it was, or moves up to `fromTick`. With no mark, the first tick
   *   that opens on the stream sets one.
   */
  private eventsHeld(fromTick: number, before: number): void {
    const held = this.s.flowsHeldFrom
    if (before === 0) this.s.flowsHeldFrom = fromTick
    else if (held !== null) this.s.flowsHeldFrom = Math.max(held, fromTick)
    this.frameAhead = false
    this.changed()
  }

  /** Events may be missing from here on: no tick is held in full until one
   *  has been seen from its start. */
  private eventsNotHeld(): void {
    this.s.flowsHeldFrom = null
    this.frameAhead = false
    this.changed()
  }

  // ---- events

  /**
   * Apply one envelope: the state it carries, then its line. `live` is false
   * for a record read from history: its line and message are applied; run
   * mode, intake flags, countdown, banner and speed are not, because they
   * describe the server now and the snapshot already said that.
   *
   * This is the single place the `seq` join is enforced (spec 52 §Client use
   * of history): an event whose `seq` was already applied is skipped.
   */
  private applyEnvelope(env: Envelope, live: boolean, recordTick: number | null = null): boolean {
    const event = typeof env.event === 'string' ? env.event : ''
    const data: Payload = env.data && typeof env.data === 'object' ? env.data : {}
    const seq = int(env.seq)

    if (event === 'state_snapshot') {
      if (!live) return false
      const snap = data as Snapshot
      // A stream snapshot can arrive after a newer one was applied: while it
      // waited during the join, or behind a GET /snapshot that travelled on
      // another connection. Within one world generation `last_event_seq`
      // never falls, so a lower one is the older snapshot. It adds nothing
      // and is not a new world.
      const last = int(snap.last_event_seq)
      const sameWorld = this.s.worldGeneration !== null && snap.world_generation === this.s.worldGeneration
      if (sameWorld && last !== null && last < this.lastSnapshotSeq) return false
      const applied = this.applySnapshot(snap, true)
      // While Closed or All is shown, an invoice that has just left
      // `obligations[]` must appear as closed, not vanish: its closing is in
      // retained history, so that is read again. A read already in flight may
      // have been answered before this tick's events: one more follows it.
      if (applied && obligationStatus(this.s) !== 'open' && commandsEnabled(this.s)) {
        if (this.closedInFlight) this.closedAgain = true
        else void this.startClosedRead(true)
      }
      return applied
    }
    if (seq !== null && seq <= this.maxAppliedSeq && !LIFECYCLE_EVENTS.has(event)) return false

    const s = this.s
    const payloadTick = int(data.tick_id)
    if (live && payloadTick !== null && (event === 'tick_intake_window_opened' || event === 'tick_committed')) {
      this.currentTick = payloadTick
    } else if (!live) {
      // A filled record of a tick above the snapshot's: that tick is in
      // progress, so the notices written next belong to it (spec 60 §Window)
      // and each list stays in tick order for the window trim.
      const filledTick = recordTick ?? payloadTick
      if (filledTick !== null && filledTick > this.currentTick) this.currentTick = filledTick
    }

    // ---- the state the event carries, before its line
    switch (event) {
      case 'tick_intake_window_opened':
        if (live) {
          // A tick whose first event arrives on the stream is seen in full.
          if (s.flowsHeldFrom === null && payloadTick !== null) s.flowsHeldFrom = payloadTick
          const intakeMs = Number(data.intake_window_ms)
          const tickMs = Number(data.tick_wall_clock_base_ms)
          s.timing = {
            inIntake: true,
            intakeStartedAt: this.now(),
            intakeMs: Number.isFinite(intakeMs) ? intakeMs : Number(s.snapshot?.effective_intake_window_ms ?? 0),
            processingStartedAt: null,
            // The processing slice of the same budget (spec 60 §Tick timing
            // display contract): total minus intake, both speed-adjusted.
            processingMs: Number.isFinite(intakeMs) && Number.isFinite(tickMs) ? Math.max(0, tickMs - intakeMs) : 0,
            committed: false,
          }
          s.intakeOpen = true
          // A server that opens intake windows is running, even when the
          // snapshot after a Resume has not arrived yet. A Next Day this
          // client asked for is the exception: the server stays paused (spec
          // 12 §Simulation controls), and showing "running" for the length of
          // the tick would disable the Next Day button under the operator.
          // The tick that opens takes the request, as the server does: a
          // Next Day pressed while this tick runs is for the tick after it.
          const singleStep = this.nextDayPending
          this.nextDayPending = false
          if (s.runMode === 'idle' || (s.runMode === 'paused' && !singleStep)) s.runMode = 'running'
        }
        break
      case 'tick_intake_window_closed':
        if (live) {
          s.timing = { ...s.timing, inIntake: false, processingStartedAt: this.now(), committed: false }
          s.intakeOpen = false
        }
        break
      case 'tick_committed':
        if (live) {
          const wait = Number(data.inter_tick_wait_ms)
          s.timing = {
            ...s.timing,
            inIntake: false,
            processingStartedAt: this.now(),
            processingMs: Number.isFinite(wait) ? Math.max(0, wait) : 0,
            committed: true,
          }
          s.intakeOpen = false
          if (typeof data.simulation_date === 'string' && data.simulation_date) s.simulationDate = data.simulation_date
          // Every event of a tick precedes its commit on the stream: the
          // events of the tick of a snapshot that overtook the stream are in.
          if (payloadTick !== null && payloadTick >= s.tickId) this.frameAhead = false
        }
        if (payloadTick !== null) {
          if (s.lastCommittedTick === null || payloadTick >= s.lastCommittedTick) {
            s.lastCommittedTick = payloadTick
            s.lastTickSummary = data
          }
        } else if (live) {
          s.lastTickSummary = data
        }
        break
      case 'pause_requested':
        if (live) s.runMode = 'pause_pending'
        break
      case 'pause_cancelled':
        // Spec 52: return to the running presentation on receipt, without
        // waiting for the next snapshot.
        if (live) s.runMode = 'running'
        break
      case 'command_ack':
        if (live) {
          s.lastAck =
            `ACK: ${data.accepted ? 'OK' : 'REJECTED'} T${String(data.target_tick ?? '-')}` +
            (data.rejection_reason ? ` (${String(data.rejection_reason)})` : '')
        }
        break
      case 'speed_changed':
        if (live && typeof data.speed_multiplier === 'number') s.speed = data.speed_multiplier
        break
      case 'operator_message_event': {
        const message: Message = { ...data, read: false }
        s.messages.push({ id: this.nextId++, tick: recordTick ?? payloadTick ?? this.currentTick, message })
        // Spec 60 §Unread message: bounded by the line cap only, oldest first.
        const excess = s.messages.length - s.lineCap
        if (excess > 0) {
          const dropped = s.messages.splice(0, excess)
          const selected = s.ui.selected.message
          if (selected !== null && dropped.some((m) => m.id === selected)) {
            s.ui = { ...s.ui, selected: { ...s.ui.selected, message: null } }
          }
        }
        this.dirtyMessages = true
        break
      }
      case 'world_restarting':
        if (live) {
          s.banner = {
            tone: 'warning',
            text: `World restarting (generation ${String(data.world_generation)}, reason: ${String(data.reason ?? 'unknown')})…`,
          }
          s.runMode = 'restarting'
        }
        break
      case 'world_restarted':
        if (live) {
          // The reload finished inside this stream: the shutdown notice that
          // announced it no longer describes a pending close.
          s.banner = null
          this.shutdownReceived = false
          this.resetOnConnect = false
          this.attemptsSinceShutdown = 0
          this.resetWorld(
            `world_restarted gen=${String(data.world_generation)}`,
            int((data.snapshot as Snapshot | undefined)?.tick_id) ?? int(data.tick_id) ?? 0,
          )
        }
        break
      case 'world_restart_failed':
        if (live) {
          s.banner = null
          this.shutdownReceived = false
          this.resetOnConnect = false
        }
        break
      case 'server_shutdown':
        if (live) {
          this.shutdownReceived = true
          this.resetOnConnect = true
          this.willRestart = Boolean(data.will_restart)
          const hint = Number(data.reconnect_after_ms)
          this.reconnectAfterMs = Number.isFinite(hint) && hint >= 0 ? hint : 2000
          this.attemptsSinceShutdown = 0
          s.runMode = 'shutting_down'
          // A lifecycle notice, not an error (spec 12 §Realtime robustness).
          s.banner = {
            tone: 'warning',
            text:
              `Server ${this.willRestart ? 'restarting' : 'shutting down'}: ${String(data.reason ?? 'unknown')}. ` +
              `will_restart=${this.willRestart}. Reconnect hint: ${fmtMs(this.reconnectAfterMs)}`,
          }
        }
        break
      default:
        break
    }

    // ---- the line
    const line = formatEventLine(event, data, s.amountScaleDp)
    if (line) {
      this.append(line.log, {
        seq,
        tick: recordTick ?? payloadTick ?? this.currentTick,
        event,
        data,
        text: line.text,
        tone: line.tone,
      })
    }
    // Lifecycle events are never recorded (spec 52 §History store), so their
    // `seq` is no part of the join: taking it as the mark would make recorded
    // events below it look applied.
    if (seq !== null && seq > this.maxAppliedSeq && !LIFECYCLE_EVENTS.has(event)) this.maxAppliedSeq = seq

    // ---- after the line
    if (event === 'tick_committed') {
      if (payloadTick !== null) this.trimWindow(payloadTick)
    } else if (event === 'operator_action_ack_event') {
      // Held state is snapshot state (`obligations[].on_hold`): read it again
      // so an accepted action shows at once, not at the next tick.
      if (live && data.accepted) void this.refreshSnapshot()
    } else if (event === 'world_restarted') {
      const embedded = data.snapshot
      if (live && embedded && typeof embedded === 'object') this.applySnapshot(embedded as Snapshot, true)
    }
    this.changed()
    return true
  }

  private onStreamEnvelope(env: Envelope): void {
    if (this.buffering) {
      this.buffer.push(env)
      return
    }
    this.applyEnvelope(env, true)
  }

  /** Apply the live envelopes that waited during the join, each once. */
  private flushBuffer(): void {
    if (!this.buffering) return
    this.buffering = false
    const waiting = this.buffer
    this.buffer = []
    // `applyEnvelope` skips an event already applied and a snapshot older
    // than the one applied.
    for (const env of waiting) this.applyEnvelope(env, true)
  }

  // ---- connection

  /** Connect when the page opens. */
  start(): void {
    if (this.s.conn === 'idle') void this.runConnect(false)
  }

  /**
   * Manual reconnect (spec 52 §Manual reconnect). A client-session action: it
   * sends no control command. A no-op while the stream is live or an attempt
   * is in progress, so the session never holds two streams or retry loops.
   */
  reconnect(): void {
    if (!canReconnect(this.s.conn)) return
    this.clearRetryTimer()
    this.backoffMs = BACKOFF_START_MS
    this.attemptsSinceShutdown = 0
    this.notice('manual reconnect requested', 'accent')
    void this.runConnect(true)
  }

  /**
   * Exit (ADR-0009 decision 14): disconnect this browser session. Sends no
   * reload and no shutdown; the server may keep running. Reconnect stays
   * available.
   */
  exit(): void {
    this.epoch += 1
    this.closeStream()
    this.clearRetryTimer()
    this.s.conn = 'exited'
    this.s.reconnectAt = null
    this.s.banner = {
      tone: 'accent',
      text: 'Session closed by Exit. No command was sent; the server may still be running. Press Reconnect to connect again.',
    }
    this.notice('exit: this browser session disconnected (no server command sent)', 'accent')
    this.changed()
  }

  /** Stop without a notice and return to the not-started state (page unload,
   *  React effect cleanup, tests). `start()` connects again. */
  stop(): void {
    this.epoch += 1
    this.closeStream()
    this.clearRetryTimer()
    this.s.conn = 'idle'
    this.s.reconnectAt = null
    this.s.banner = null
    this.changed()
  }

  private clearRetryTimer(): void {
    if (this.retryTimer !== null) {
      clearTimeout(this.retryTimer)
      this.retryTimer = null
    }
  }

  private closeStream(): void {
    this.nextDayPending = false
    if (this.connectTimer !== null) {
      clearTimeout(this.connectTimer)
      this.connectTimer = null
    }
    const es = this.es
    this.es = null
    if (es) {
      es.onopen = null
      es.onmessage = null
      es.onerror = null
      es.close()
    }
    this.buffering = false
    this.buffer = []
    // The closed-obligation read belongs to the stream it was sent on. The
    // next join reads again.
    this.cancelClosedRead()
  }

  /**
   * One connect attempt, in the order of spec 60 §Session and history:
   * GET /snapshot, fill the window from GET /history/events, then SSE /events.
   * The stream cannot be opened at the same instant as the fill, so when it
   * opens the session reads the records newer than the fill once more and
   * only then applies the live envelopes that waited (`openStream`).
   */
  private async runConnect(manual: boolean): Promise<void> {
    const epoch = ++this.epoch
    this.closeStream()
    this.clearRetryTimer()
    this.s.conn = 'connecting'
    this.s.reconnectAt = null
    this.s.banner = { tone: 'accent', text: 'Connecting to the simulation server…' }
    this.changed()

    const timeout = this.deps.connectTimeoutMs ?? CONNECT_TIMEOUT_MS
    let fromTick = 0
    let generation: number | null = null
    try {
      for (let attempt = 0; ; attempt++) {
        const snap = await this.readSnapshot(timeout)
        if (epoch !== this.epoch) return
        if (this.resetOnConnect) {
          // After `server_shutdown` the server is a new session, even when
          // tick id and world generation show no change.
          this.resetOnConnect = false
          this.resetWorld('reconnected_after_server_shutdown', int(snap.tick_id) ?? 0)
        } else {
          // `seq` only rises within a world generation (spec 52 §Sequence
          // numbers). A server whose last `seq` is below one this client has
          // applied is another world, even when generation and tick do not
          // show it (a replaced server process that was not announced).
          // Keeping the old `seq` mark would drop that world's events.
          const last = int(snap.last_event_seq)
          if (last !== null && last < this.maxAppliedSeq) {
            this.resetWorld(`event sequence moved backwards: seq ${this.maxAppliedSeq}->${last}`, int(snap.tick_id) ?? 0)
          }
        }
        this.applySnapshot(snap, true)
        // The lists do not hold this snapshot's tick until the fill, or the
        // join after a failed fill, has been applied.
        this.frameAhead = true
        generation = this.s.worldGeneration
        const tick = this.s.tickId
        fromTick = Math.max(0, tick - this.s.historyTicks + 1)
        try {
          const page = await this.fetchHistory({
            fromTick,
            generation,
            timeoutMs: timeout,
            // Exit, stop or another attempt: this one asks for no further page.
            cancelled: () => epoch !== this.epoch,
          })
          if (page === null || epoch !== this.epoch) return
          this.noteRetention(page)
          const before = this.maxAppliedSeq
          const applied = this.applyRecords(page.records)
          this.eventsHeld(fromTick, before)
          // Lines held from before a reconnect that are now outside the
          // window leave at once, not at the next commit.
          this.trimWindow(this.s.lastCommittedTick ?? tick)
          this.notice(
            `history filled ticks ${fromTick}–${tick}: ${applied} events from the server` +
              (page.retainedFrom !== null ? `; the server retains ticks from ${page.retainedFrom}` : ''),
            'ok',
          )
          break
        } catch (err) {
          if (epoch !== this.epoch) return
          if (err instanceof GenerationMismatch && attempt < 2) {
            // Spec 52 §Client use of history: discard and read the snapshot again.
            this.notice(
              `history fill discarded: the response is for world generation ${String(err.got)}, ` +
                `the snapshot for ${String(err.expected)}; reading the snapshot again`,
              'warning',
            )
            continue
          }
          this.notice(`history fill failed: ${errText(err)}; showing live events only`, 'alert')
          // The events of the snapshot's tick are not held (`frameAhead`
          // stays): the Flows section says so until the join has read them,
          // or one tick has been seen from its start.
          break
        }
      }
    } catch (err) {
      if (epoch !== this.epoch) return
      this.connectFailed(`snapshot read failed: ${errText(err)}`, manual)
      return
    }
    this.openStream(epoch, fromTick, manual)
  }

  private openStream(epoch: number, fromTick: number, manual: boolean): void {
    const Ctor =
      this.deps.EventSource ?? (globalThis as { EventSource?: new (url: string) => EventSourceLike }).EventSource
    if (!Ctor) {
      this.connectFailed('this browser has no EventSource', manual)
      return
    }
    let es: EventSourceLike
    try {
      es = new Ctor('/events')
    } catch (err) {
      this.connectFailed(`event stream could not be opened: ${errText(err)}`, manual)
      return
    }
    this.es = es
    this.buffering = true
    this.buffer = []
    let opened = false

    this.connectTimer = setTimeout(() => {
      this.connectTimer = null
      if (opened || this.es !== es) return
      this.closeStream()
      this.connectFailed('event stream did not open in time', manual)
    }, this.deps.connectTimeoutMs ?? CONNECT_TIMEOUT_MS)

    es.onopen = () => {
      if (opened || this.es !== es) return
      opened = true
      if (this.connectTimer !== null) {
        clearTimeout(this.connectTimer)
        this.connectTimer = null
      }
      void this.joinStream(es, epoch, fromTick, manual)
    }
    es.onmessage = (ev) => {
      if (this.es !== es) return
      let env: unknown
      try {
        env = JSON.parse(ev.data)
      } catch {
        return
      }
      if (!env || typeof env !== 'object') return
      this.onStreamEnvelope(env as Envelope)
    }
    es.onerror = () => {
      if (this.es !== es) return
      // The session, not the browser, decides when to connect again.
      if (!opened) {
        this.closeStream()
        this.connectFailed('event stream could not be opened', manual)
        return
      }
      this.streamClosed()
    }
  }

  /**
   * The stream is open and its envelopes are waiting. Read the records that
   * were emitted between the fill and the stream opening, then apply the
   * waiting envelopes. Every path through `applyEnvelope` skips a `seq` that
   * was already applied, so nothing is shown twice and nothing is skipped.
   */
  private async joinStream(es: EventSourceLike, epoch: number, fromTick: number, manual: boolean): Promise<void> {
    // The session is not live until the join ends, so its requests are part
    // of the connect attempt and share its bounded timeout.
    const timeout = this.deps.connectTimeoutMs ?? CONNECT_TIMEOUT_MS
    const gone = () => epoch !== this.epoch || this.es !== es
    for (let attempt = 0; ; attempt++) {
      try {
        const before = this.maxAppliedSeq
        const page = await this.fetchHistory({
          fromTick,
          afterSeq: before,
          generation: this.s.worldGeneration,
          timeoutMs: timeout,
          // Exit or a stream lost during the join: no further page is asked for.
          cancelled: gone,
        })
        if (page === null || gone()) return
        this.noteRetention(page)
        const applied = this.applyRecords(page.records)
        this.eventsHeld(fromTick, before)
        // Spec 52 §Client use of history: a recorded event with a `seq` above
        // `last_event_seq` is not yet in that snapshot. When the fill or the
        // gap held such events, the snapshot read before them is stale, and
        // the `state_snapshot` that followed them was emitted before this
        // stream opened: read the snapshot again.
        if (applied > 0 || this.maxAppliedSeq > this.lastSnapshotSeq) {
          const snap = await this.readSnapshot(timeout)
          if (gone()) return
          this.applySnapshot(snap, true)
        }
        break
      } catch (err) {
        if (gone()) return
        if (!(err instanceof GenerationMismatch) || attempt >= 2) {
          this.notice(`history join failed: ${errText(err)}; continuing with the live stream`, 'alert')
          // Events between the fill and the stream may be missing.
          this.eventsNotHeld()
          break
        }
        // Spec 52 §Client use of history: discard and read the snapshot
        // again. A snapshot of a new world resets the lists and the applied
        // `seq`, so the next pass reads that world's window from its start.
        this.notice(
          `history join discarded: the response is for world generation ${String(err.got)}, ` +
            `the snapshot for ${String(err.expected)}; reading the snapshot again`,
          'warning',
        )
        try {
          const snap = await this.readSnapshot(timeout)
          if (gone()) return
          this.applySnapshot(snap, true)
          // As in `runConnect`: not held until the next pass has read it.
          this.frameAhead = true
          fromTick = Math.max(0, this.s.tickId - this.s.historyTicks + 1)
        } catch (inner) {
          if (gone()) return
          this.notice(`snapshot read failed: ${errText(inner)}`, 'alert')
          // The join did not complete.
          this.eventsNotHeld()
          break
        }
      }
    }
    this.s.conn = 'live'
    // The answer to a control sent on an earlier stream describes a world
    // that may have been replaced or paused since (spec 60 §Web client,
    // Shell: no stale run mode). The new stream starts with none.
    this.s.lastControl = null
    this.s.banner = null
    this.s.reconnectAt = null
    // The phase held from before the stream was lost belongs to another
    // tick. The envelopes that waited, applied below, give the current one.
    this.s.timing = freshTiming()
    this.backoffMs = BACKOFF_START_MS
    this.attemptsSinceShutdown = 0
    this.shutdownReceived = false
    this.willRestart = false
    this.notice(`event stream connected${manual ? ' after manual reconnect' : ''}`, 'ok')
    this.flushBuffer()
    this.changed()
    // Spec 60 §Web client filters and World layout: the closed-obligation
    // read runs on connect and on reconnect.
    void this.readClosedObligations()
  }

  /** The open stream ended. Expected after `server_shutdown`; otherwise an
   *  unexpected transport failure (spec 52 §Shutdown and reconnect). */
  private streamClosed(): void {
    if (this.buffering) {
      // The stream ended before the join finished. Only a lifecycle event
      // that was waiting is applied, so a `server_shutdown` is seen before the
      // retry policy is chosen. The other waiting envelopes are left to the
      // next connect: its fill reads every record above the last applied
      // `seq`, so applying them now would skip the records of the gap.
      const waiting = this.buffer
      this.buffering = false
      this.buffer = []
      for (const env of waiting) {
        if (LIFECYCLE_EVENTS.has(env.event)) this.applyEnvelope(env, true)
      }
    }
    this.closeStream()
    this.scheduleRetry(null, false)
  }

  private connectFailed(reason: string, manual: boolean): void {
    this.scheduleRetry(reason, manual)
  }

  /** Choose what follows a lost stream or a failed attempt. Displayed state
   *  and lists are kept (spec 52 §Manual reconnect, Failure). */
  private scheduleRetry(failure: string | null, manual: boolean): void {
    const s = this.s
    if (failure !== null) {
      if (manual) this.notice(`reconnect failed: ${failure}`, 'alert')
      else if (!this.shutdownReceived) this.notice(`connection failed: ${failure}`, 'alert')
      // After `server_shutdown` a failed attempt is the expected wait for the
      // server to come back, not a transport error.
    }
    let delay: number
    if (this.shutdownReceived) {
      this.attemptsSinceShutdown += 1
      const limit = this.deps.maxAttemptsNoRestart ?? 5
      if (!this.willRestart && this.attemptsSinceShutdown > limit) {
        s.conn = 'offline'
        s.runMode = 'offline'
        s.reconnectAt = null
        // The halt follows an announced shutdown: a lifecycle state, not a
        // transport error (spec 52 §Shutdown and reconnect).
        s.banner = { tone: 'warning', text: 'Server offline (will not restart). Press Reconnect to try again.' }
        this.notice(`reconnect halted: will_restart=false and the retry limit (${limit}) was reached`, 'warning')
        this.changed()
        return
      }
      delay = this.reconnectAfterMs
      s.banner = {
        tone: 'warning',
        text:
          `Server shut down (will_restart=${this.willRestart}). Retrying in ${fmtMs(delay)}. ` +
          'Press Reconnect to try now.',
      }
      this.notice(
        `reconnect attempt ${this.attemptsSinceShutdown} in ${fmtMs(delay)} (will_restart=${this.willRestart})`,
        'warning',
      )
    } else {
      delay = this.backoffMs
      this.backoffMs = Math.min(this.backoffMs * 2, BACKOFF_MAX_MS)
      if (failure === null) this.notice(`unexpected stream close; retry in ${fmtMs(delay)}`, 'alert')
      s.banner = {
        tone: 'alert',
        text: `Event stream unavailable. Retrying in ${fmtMs(delay)}. Press Reconnect to try now.`,
      }
    }
    s.conn = 'waiting'
    s.reconnectAt = this.now() + delay
    this.clearRetryTimer()
    this.retryTimer = setTimeout(() => {
      this.retryTimer = null
      void this.runConnect(false)
    }, delay)
    this.changed()
  }

  // ---- Older / Live (spec 60 §TUI history window, Stage 3)

  /** Fetch the block of N ticks before the oldest tick the list holds, with
   *  that list's event names only, and place it above. */
  async older(log: LogId): Promise<void> {
    const title = LOG_TITLES[log]
    const state = olderState(this.getState(), log)
    if (!state.enabled) {
      this.notice(`Older (${title}) not available: ${state.note}`)
      return
    }
    const setBusy = (busy: boolean) => {
      this.s.older = { ...this.s.older, [log]: { ...this.s.older[log], busy } }
      this.changed()
    }
    setBusy(true)
    const resetCount = this.s.resetCount
    const generation = this.s.worldGeneration
    const liveCount = this.liveCount[log]
    // The stream the block was asked on has ended: Exit, a lost stream, or
    // another connect since. Nothing more is sent for it then.
    const epoch = this.epoch
    const streamGone = () => epoch !== this.epoch || !commandsEnabled(this.s)
    try {
      const oldest = oldestHeldTick(this.getState(), log)
      const toTick = oldest - 1
      const fromTick = Math.max(0, oldest - this.s.historyTicks)
      let page: HistoryPage | null
      try {
        page = await this.fetchHistory({
          fromTick,
          toTick,
          events: SECTION_EVENTS[log],
          generation,
          // Bounded, so a request that never answers cannot leave the list on "fetching".
          timeoutMs: this.deps.connectTimeoutMs ?? CONNECT_TIMEOUT_MS,
          cancelled: streamGone,
        })
      } catch (err) {
        if (err instanceof GenerationMismatch) {
          // The snapshot is read again only on the stream that asked: the
          // next connect reads it anyway.
          const again = !streamGone()
          this.notice(
            `Older (${title}) discarded: the response is for world generation ${String(err.got)}, ` +
              `the snapshot for ${String(err.expected)}${again ? '; reading the snapshot again' : ''}`,
            'warning',
          )
          if (again) await this.refreshSnapshot()
        } else {
          // Spec 60: a failed fetch is logged with its reason; the list keeps
          // what it showed.
          this.notice(`Older failed (${title}): ${errText(err)}`, 'alert')
        }
        return
      }
      if (this.s.resetCount !== resetCount || this.s.worldGeneration !== generation) return
      if (page === null) {
        // Given up between two pages: part of a block is no block.
        this.notice(`Older (${title}): the stream ended while fetching; nothing placed`)
        return
      }
      this.noteRetention(page)
      if (this.liveCount[log] !== liveCount) {
        // Live was used while the fetch was in flight. The list is back in
        // the window; the block belongs above lines it no longer holds.
        this.notice(`Older (${title}): Live was used while fetching; nothing placed`)
        return
      }
      this.placeOlderBlock(log, page, fromTick, toTick)
    } finally {
      if (this.s.resetCount === resetCount) {
        setBusy(false)
        // The window did not trim this list while the fetch was in flight.
        // With no block held, the ticks that left the window leave now, and
        // with them the mark of a look-back that started from one of them.
        if (this.s.older[log].fetchedLines === 0 && this.s.lastCommittedTick !== null) {
          this.trimToWindow(log, this.s.lastCommittedTick - this.s.historyTicks)
        }
      }
    }
  }

  private placeOlderBlock(log: LogId, page: HistoryPage, fromTick: number, toTick: number): void {
    const title = LOG_TITLES[log]
    const s = this.s
    let block: LogEntry[] = []
    for (const rec of page.records) {
      const data: Payload = rec.data && typeof rec.data === 'object' ? rec.data : {}
      const event = String(rec.event ?? '')
      const line = formatEventLine(event, data, s.amountScaleDp)
      if (!line || line.log !== log) continue
      block.push({
        id: this.nextId++,
        seq: int(rec.seq),
        tick: int(rec.tick_id) ?? int(data.tick_id) ?? fromTick,
        event,
        data,
        text: line.text,
        tone: line.tone,
        ts: clock(),
      })
    }
    // Whatever the block holds, the list has now looked back to `fromTick`.
    let info = { ...s.older[log], fetchedOldestTick: fromTick }
    s.older = { ...s.older, [log]: info }
    this.changed()
    const room = s.lineCap - s.logs[log].length
    if (!block.length || room <= 0) {
      // Nothing is placed, so the window keeps trimming this list. Remember
      // the tick the look-back started from (`trimWindow` drops the mark once
      // that tick has left the window).
      if (info.fetchedLines === 0 && this.emptyLookBackFrom[log] === null) this.emptyLookBackFrom[log] = toTick + 1
      this.notice(
        block.length
          ? `Older (${title}): line cap ${s.lineCap} reached; nothing placed`
          : `Older (${title}): no events of this section in ticks ${fromTick}–${toTick}`,
      )
      return
    }
    this.emptyLookBackFrom[log] = null
    // The cap takes the oldest lines first: the block's own oldest are left out.
    if (block.length > room) block = block.slice(block.length - room)
    s.logs[log].unshift(...block)
    info = { ...info, fetchedLines: info.fetchedLines + block.length }
    s.older = { ...s.older, [log]: info }
    this.changed(log)
    this.notice(`Older (${title}): ${block.length} lines of ticks ${fromTick}–${toTick} placed above the window`, 'accent')
  }

  /** Drop what Older fetched and return the list to the window. */
  live(log: LogId): void {
    this.liveCount[log] += 1
    const fetched = this.s.older[log].fetchedLines
    if (fetched) this.dropOldest(log, fetched)
    this.s.older = { ...this.s.older, [log]: { fetchedLines: 0, fetchedOldestTick: null, busy: this.s.older[log].busy } }
    this.emptyLookBackFrom[log] = null
    if (this.s.lastCommittedTick !== null) this.trimLog(log, this.s.lastCommittedTick - this.s.historyTicks)
    this.changed(log)
  }

  // ---- commands: the existing HTTP endpoints, nothing else

  private async postJson(path: string, body?: unknown): Promise<{ status: number; body: Payload }> {
    const init: RequestInit = { method: 'POST' }
    if (body !== undefined) {
      init.headers = { 'Content-Type': 'application/json' }
      init.body = JSON.stringify(body)
    }
    const r = await this.http(path, init)
    let parsed: unknown = {}
    try {
      parsed = await r.json()
    } catch {
      parsed = {}
    }
    return { status: r.status, body: parsed && typeof parsed === 'object' ? (parsed as Payload) : {} }
  }

  private recordControl(action: string, status: number, body: Payload): void {
    const codes = Array.isArray(body.error_codes) && body.error_codes.length ? ` [${body.error_codes.join(', ')}]` : ''
    let reason = body.rejection_reason ? `${String(body.rejection_reason)}${codes}` : codes.trim()
    if (!reason && status >= 400) reason = `HTTP ${status}`
    const accepted = typeof body.accepted === 'boolean' ? body.accepted : status >= 400 ? false : null
    const effect = typeof body.effect === 'string' ? body.effect : ''
    const runMode = typeof body.run_mode === 'string' ? body.run_mode : ''
    this.s.lastControl = { action, accepted, effect, runMode, reason }
    // Criterion 4: reflect the returned run mode.
    if (runMode) this.s.runMode = runMode
    this.notice(
      `${action}: accepted=${String(accepted)}` +
        (effect ? ` effect=${effect}` : '') +
        (runMode ? ` run_mode=${runMode}` : '') +
        (reason ? ` reason=${reason}` : ''),
      reason || accepted === false ? 'alert' : 'ok',
    )
    this.changed()
  }

  private recordControlFailure(action: string, err: unknown): void {
    const reason = errText(err)
    this.s.lastControl = { action, accepted: false, effect: '', runMode: '', reason }
    this.notice(`${action} failed: ${reason}`, 'alert')
    this.changed()
  }

  /** The buttons are disabled while no stream is live; this is the same rule
   *  for a caller that is not a button. Nothing is sent. */
  private refuseWithoutStream(what: string): boolean {
    if (commandsEnabled(this.s)) return false
    this.notice(`${what} not sent: no live stream. Reconnect first.`, 'warning')
    return true
  }

  /** Pause, Resume, Next Day, Reload, Shutdown: POST /control/<action>. */
  async control(action: ControlAction): Promise<void> {
    if (this.refuseWithoutStream(action)) return
    // Set before the request: the tick's events can arrive before its answer.
    if (action === 'next_day') this.nextDayPending = true
    try {
      const { status, body } = await this.postJson(`/control/${action}`)
      if (action === 'next_day' && body.accepted !== true) this.nextDayPending = false
      // Resume ends the single step: continuous play starts. A Pause sent
      // while paused changes nothing, so it leaves the pending step alone.
      if (action === 'resume' && body.accepted !== false) this.nextDayPending = false
      this.recordControl(action, status, body)
    } catch (err) {
      if (action === 'next_day') this.nextDayPending = false
      this.recordControlFailure(action, err)
    }
  }

  /** Speed 1× / 2× / 3×: POST /control/speed. */
  async setSpeed(multiplier: number): Promise<void> {
    if (this.refuseWithoutStream('speed')) return
    try {
      const { status, body } = await this.postJson('/control/speed', { multiplier })
      if (typeof body.speed_multiplier === 'number') this.s.speed = body.speed_multiplier
      this.recordControl('speed', status, body)
    } catch (err) {
      this.recordControlFailure('speed', err)
    }
  }

  /** A gate command for one product (spec 51 §Agent controls): POST /command.
   *  `DisableTx` / `EnableTx` also name one counterparty. */
  async command(type: GateCommand, vendorId: string, productId: string, counterpartyId?: string): Promise<void> {
    if (this.refuseWithoutStream(type)) return
    const body: Payload = {
      command_id: newCommandId(),
      command_type: type,
      vendor_id: vendorId,
      product_id: productId,
    }
    if (counterpartyId !== undefined) body.counterparty_id = counterpartyId
    try {
      const res = await this.postJson('/command', body)
      if (res.status >= 400) {
        this.s.lastAck = `${type}: REJECTED (HTTP ${res.status})`
        this.notice(`${type} rejected: HTTP ${res.status}`, 'alert')
      } else {
        this.s.lastAck =
          `${type}: ${res.body.accepted ? 'OK' : 'REJECTED'} T${String(res.body.target_tick ?? '-')}` +
          (res.body.rejection_reason ? ` (${String(res.body.rejection_reason)})` : '')
      }
    } catch (err) {
      this.s.lastAck = `${type}: failed (${errText(err)})`
      this.notice(`${type} failed: ${errText(err)}`, 'alert')
    }
    this.changed()
  }

  /**
   * Pay now, hold, release hold on the selected obligation: POST
   * /actions/<action> with `entity_type` and `entity_id`. The obligation is
   * addressed by its `invoice_id`, as the TUI does: a `settlement_demand_id`
   * can be shared by several open invoices, an `invoice_id` cannot.
   */
  async obligationAction(action: ObligationAction, invoiceId: string): Promise<void> {
    if (this.refuseWithoutStream(action)) return
    try {
      const { status, body } = await this.postJson(`/actions/${action}`, {
        entity_type: 'invoice',
        entity_id: invoiceId,
      })
      if (!body.accepted) {
        const reason = body.rejection_reason ? String(body.rejection_reason) : `HTTP ${status}`
        this.notice(`${action} rejected for ${invoiceId}: ${reason}`, 'alert')
      }
    } catch (err) {
      this.notice(`${action} failed: ${errText(err)}`, 'alert')
    }
    this.changed()
    // The stream may have gone while the request was in flight (Exit, a lost
    // stream): then nothing more is sent, and the next connect reads the snapshot.
    if (commandsEnabled(this.s)) await this.refreshSnapshot()
  }

  // ---- client-local view state
  // These notify listeners at once (spec 60 §Display rules: a filter change,
  // a selection and an operator action refresh the affected block at once), so
  // a second key press never steps from a stale selection. Stream events keep
  // the coalesced notification.

  setSection(section: SectionId): void {
    if (this.s.ui.section === section) return
    // A focus request belongs to the link that made it. Once the operator
    // switches section it is spent: opening Obligations later by its tab or
    // key must not take keyboard focus.
    this.focusRequest = null
    this.moves += 1
    this.s.linkNotice = null
    this.s.ui = { ...this.s.ui, section }
    this.changed()
    this.flush()
  }

  setSubtab<K extends keyof UiState['subtab']>(section: K, tab: UiState['subtab'][K]): void {
    if (this.s.ui.subtab[section] === tab) return
    // As for a section: a request nobody took does not wait for a later
    // sub-tab change of the operator's own.
    this.focusRequest = null
    this.moves += 1
    this.s.ui = { ...this.s.ui, subtab: { ...this.s.ui.subtab, [section]: tab } }
    this.changed()
    this.flush()
  }

  /** Set one scope selector or filter. `undefined` returns it to its default. */
  setScope(key: string, value: string | undefined): void {
    if (this.s.ui.scope[key] === value) return
    const scope = { ...this.s.ui.scope }
    if (value === undefined) delete scope[key]
    else scope[key] = value
    // Spec 60 §World / Agents on the web client: changing the vendor clears
    // the product selection and the counterparty. A counterparty is chosen
    // for one gate target, so another product clears it too. Kept here so no
    // caller can change one without the other.
    if (key === 'worldAgent') {
      delete scope.worldProduct
      delete scope.worldCounterparty
    } else if (key === 'worldProduct') {
      delete scope.worldCounterparty
    } else if (key === 'accountsProduct' || key === 'accountsPop') {
      // Handoff 96: the row a link asked Balances to show is marked until
      // the Balances product or Pop selector changes.
      delete scope.accountsRow
    }
    this.s.ui = { ...this.s.ui, scope }
    this.changed()
    this.flush()
  }

  select<K extends keyof UiState['selected']>(list: K, id: UiState['selected'][K]): void {
    if (this.s.ui.selected[list] === id) return
    this.s.ui = { ...this.s.ui, selected: { ...this.s.ui.selected, [list]: id } }
    this.changed()
    this.flush()
  }

  /** Take a pending focus request for `target`. True once per request. */
  consumeFocus(target: FocusTarget): boolean {
    if (this.focusRequest !== target) return false
    this.focusRequest = null
    return true
  }

  /** Mark one message read. Client-local: nothing is sent (spec 60 View F). */
  markRead(id: number): void {
    const index = this.s.messages.findIndex((m) => m.id === id)
    if (index < 0 || this.s.messages[index].message.read) return
    const entry = this.s.messages[index]
    this.s.messages[index] = { ...entry, message: { ...entry.message, read: true } }
    this.dirtyMessages = true
    this.changed()
    this.flush()
  }

  // ---- closed obligations (handoff 94)

  /**
   * Read closed obligations from retained history: every retained
   * `invoice_transaction_event` and `settlement_resolution_event`, with no
   * product filter and no client-window tick limit, paged to the end (spec 60
   * §Web client filters and World layout, Obligations). A failed read is
   * logged; the open rows of the snapshot and the closed rows already read
   * stay. It is a read of the live server, so it is sent only while the
   * stream is live. Calls made while one read is in flight share that read.
   */
  readClosedObligations(): Promise<void> {
    return this.startClosedRead(false)
  }

  /** `quiet` is the read that follows a tick: while the rows of the last read
   *  are good it refreshes them without showing `loading`, so the view does
   *  not change once per tick (spec 60 §Display rules, Stable lists). */
  private startClosedRead(quiet: boolean): Promise<void> {
    if (!commandsEnabled(this.s)) return Promise.resolve()
    if (this.closedInFlight) return this.closedInFlight
    const token = ++this.closedToken
    this.closedBefore = this.s.closed.status
    if (!(quiet && this.s.closed.status === 'ok')) {
      this.s.closed = { ...this.s.closed, status: 'loading' }
      this.changed()
    }
    const done = new Promise<void>((resolve) => {
      this.closedRelease = resolve
    })
    this.closedInFlight = done
    void this.runClosedRead(token)
    return done
  }

  private async runClosedRead(token: number): Promise<void> {
    let page: HistoryPage | null = null
    let failure: unknown = null
    try {
      page = await this.fetchHistory({
        fromTick: 0,
        events: CLOSED_OBLIGATION_EVENTS,
        generation: this.s.worldGeneration,
        // Bounded, so a request that never answers cannot leave the view on "reading".
        timeoutMs: this.deps.connectTimeoutMs ?? CONNECT_TIMEOUT_MS,
        // Given up (`cancelClosedRead`): no further page is asked for.
        cancelled: () => token !== this.closedToken,
      })
    } catch (err) {
      failure = err
    }
    // Cancelled while in flight (`cancelClosedRead`): nothing is written. A
    // read given up between two pages ends here too, with no page.
    if (token !== this.closedToken) return
    if (page !== null) {
      this.s.closed = {
        status: 'ok',
        records: invoiceHistory(page.records),
        retainedFromTick: page.retainedFrom,
        error: null,
      }
      this.noteRetention(page)
      // A closed row the server no longer retains has left the list.
      this.dropLostObligationSelection()
    } else {
      const reason = errText(failure)
      this.s.closed = { ...this.s.closed, status: 'failed', error: reason }
      const otherWorld = failure instanceof GenerationMismatch
      this.notice(
        `closed obligations could not be read: ${reason}${otherWorld ? '; reading the snapshot again' : ''}`,
        'alert',
      )
      // Spec 52 §Client use of history: a response for another world
      // generation is discarded and the snapshot read again.
      if (otherWorld) void this.refreshSnapshot()
    }
    const release = this.closedRelease
    this.closedInFlight = null
    this.closedRelease = null
    this.changed()
    release?.()
    if (this.closedAgain) {
      this.closedAgain = false
      // The follow-up is owed to the Closed / All view. Once the operator is
      // back on Open nothing is read per tick.
      if (obligationStatus(this.s) !== 'open') void this.startClosedRead(true)
    }
  }

  /** Give up the read in flight: the stream it was sent on ended, or its
   *  world was replaced. Its answer is not written, the state it left on
   *  `loading` returns to what it was, and whoever waits for it goes on. */
  private cancelClosedRead(): void {
    this.closedAgain = false
    if (!this.closedInFlight) return
    this.closedToken += 1
    const release = this.closedRelease
    this.closedInFlight = null
    this.closedRelease = null
    if (this.s.closed.status === 'loading') {
      this.s.closed = { ...this.s.closed, status: this.closedBefore }
      this.changed()
    }
    release?.()
  }

  /** The Obligations status switch. Selecting Closed or All reads the closed
   *  obligations again. */
  setObligationStatus(status: ObligationStatus): void {
    this.setScope('obligationsStatus', status === 'open' ? undefined : status)
    if (status !== 'open') void this.readClosedObligations()
  }

  // ---- filters and in-app links (handoff 94)

  /** Set one filter of a view. `undefined` returns it to `All` (or empty). */
  setFilter(view: FilterView, key: string, value: string | undefined): void {
    this.setScope(filterKey(view, key), value === '' ? undefined : value)
  }

  /** Clear filters: every selector of the view back to `All`, the text box
   *  and the tick bounds emptied. */
  clearFilters(view: FilterView): void {
    const scope = { ...this.s.ui.scope }
    let changed = false
    for (const key of filterKeys(view)) {
      if (scope[key] !== undefined) changed = true
      delete scope[key]
    }
    if (!changed) return
    this.s.ui = { ...this.s.ui, scope }
    this.changed()
    this.flush()
  }

  /** One in-app navigation: section, sub-tab, scopes, selection, and where
   *  keyboard focus lands (spec 60 §In-app links). `late` is the navigation
   *  of a link that waited for a read: the others are the operator moving
   *  now, and count as a move. */
  private navigate(
    to: {
      section: SectionId
      subtab?: Partial<UiState['subtab']>
      /** `undefined` values remove the key. */
      scope?: Record<string, string | undefined>
      /** Views whose filters are first set to `All`. */
      clear?: FilterView[]
      selected?: Partial<UiState['selected']>
      focus: FocusTarget
    },
    late = false,
  ): void {
    if (!late) this.moves += 1
    const scope = { ...this.s.ui.scope }
    for (const view of to.clear ?? []) for (const key of filterKeys(view)) delete scope[key]
    for (const [key, value] of Object.entries(to.scope ?? {})) {
      if (value === undefined || value === '') delete scope[key]
      else scope[key] = value
    }
    this.s.ui = {
      section: to.section,
      subtab: { ...this.s.ui.subtab, ...to.subtab },
      scope,
      selected: { ...this.s.ui.selected, ...to.selected },
    }
    this.s.linkNotice = null
    this.focusRequest = to.focus
    this.changed()
    this.flush()
  }

  /** A link that leads nowhere: stay, and say so. */
  private linkMiss(text: string): false {
    this.s.linkNotice = text
    this.notice(text, 'warning')
    this.changed()
    this.flush()
    return false
  }

  dismissLinkNotice(): void {
    if (this.s.linkNotice === null) return
    this.s.linkNotice = null
    this.changed()
    this.flush()
  }

  /** World / Agents: choose the vendor or `MAL`. Changing it clears the
   *  selected product and the counterparty (`setScope`). */
  setWorldAgent(id: string): void {
    this.setScope('worldAgent', id)
  }

  /** World / Agents: select the product that is the gate target, or none.
   *  Selecting another product clears the counterparty (`setScope`). */
  selectWorldProduct(productId: string | null): void {
    this.setScope('worldProduct', productId ?? undefined)
  }

  /** A vendor id, the `MAL` id or a Pop id opens that party's World view. */
  openParty(id: string): boolean {
    const kind = partyKind(this.s.snapshot, id)
    if (kind === 'vendor' || kind === 'mal') return this.openAgent(id)
    if (kind === 'pop') {
      this.navigate({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: id }, focus: 'world-pops' })
      return true
    }
    return this.linkMiss(`${id} is not in the snapshot: no party has that id.`)
  }

  private openAgent(id: string, productId?: string): true {
    this.navigate({
      section: 'world',
      subtab: { world: 'agents' },
      scope: { worldAgent: id, worldProduct: productId, worldCounterparty: undefined },
      focus: 'world-agents',
    })
    return true
  }

  /** A vendor product id opens Agents with its vendor and that product
   *  selected. A built-in container product is its party: the `product_id`
   *  of a Pop's or of `MAL`'s container is that party's id. */
  openProduct(id: string): boolean {
    const vendorId = productVendor(this.s.snapshot, id)
    if (vendorId !== null) return this.openAgent(vendorId, id)
    if (partyKind(this.s.snapshot, id) !== null) return this.openParty(id)
    return this.linkMiss(`${id} is not in the snapshot: no party or product has that id.`)
  }

  /** An id that may be a party or a product (a holder id). */
  openId(id: string): boolean {
    return partyKind(this.s.snapshot, id) !== null ? this.openParty(id) : this.openProduct(id)
  }

  /**
   * The holder a Balances row names (spec 60 §Container kinds, Links): a Pop
   * opens that Pop's World view; a product opens Agents with that product
   * selected. A holder is a Pop or an instrument product, never a vendor or
   * `MAL` (spec 52 §Money storage), so an id that is a product and also a
   * vendor's or `MAL`'s id opens the product, where `openId` would open the
   * party. An id that is neither a Pop nor a product resolves as a party
   * (`openProduct` does that), and one the snapshot does not carry stays and
   * says so.
   */
  openHolder(id: string): boolean {
    // The Pop map is read directly: `openParty` resolves a vendor before a
    // Pop, and a holder that is a Pop opens that Pop also when a vendor
    // carries the same id.
    const pops = this.s.snapshot?.pops
    if (pops != null && Object.prototype.hasOwnProperty.call(pops, id)) {
      this.navigate({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: id }, focus: 'world-pops' })
      return true
    }
    return this.openProduct(id)
  }

  /** Books / Movements with the given filters; every other filter is `All`. */
  openBooksMovements(f: { product?: string; ledger?: string }): void {
    this.navigate({
      section: 'books',
      subtab: { books: 'movements' },
      clear: ['books'],
      scope: { [filterKey('books', 'product')]: f.product, [filterKey('books', 'ledger')]: f.ledger },
      focus: 'books-movements',
    })
  }

  /** Accounts / Movements with the given filters; every other filter is `All`. */
  openAccountsMovements(f: { product?: string; container?: string; holder?: string; claim?: string }): void {
    this.navigate({
      section: 'accounts',
      subtab: { accounts: 'movements' },
      clear: ['accounts'],
      scope: {
        [filterKey('accounts', 'product')]: f.product,
        [filterKey('accounts', 'container')]: f.container,
        [filterKey('accounts', 'holder')]: f.holder,
        [filterKey('accounts', 'claim')]: f.claim,
      },
      focus: 'accounts-movements',
    })
  }

  // ---- Flows section (handoffs 95 and 103): client state, never a command

  /** The keys of the nodes the diagram shows now: the neighborhood of the
   *  focus in force at the hop count. Empty with no snapshot or no vendor.
   *  The answer for one snapshot, focus and hop count is kept: a drag asks
   *  for it with every move of the pointer. */
  private flowShown(hops = this.s.flows.hops): ReadonlySet<string> {
    const snapshot = this.s.snapshot
    const focus = resolveFocus(snapshot, this.s.flows.focus)
    if (!snapshot || !focus) return NO_NODES
    const held = this.flowShownHeld
    if (held && held.snapshot === snapshot && held.kind === focus.kind && held.id === focus.id && held.hops === hops) return held.shown
    const shown = neighborhood(buildGraph(snapshot), focus, hops)?.shown ?? NO_NODES
    this.flowShownHeld = { snapshot, kind: focus.kind, id: focus.id, hops, shown }
    return shown
  }

  /** Drops the dropped positions of nodes that are no longer shown (spec 60
   *  §Canvas: the drop stays while that node remains in the shown set). */
  private pruneFlowDragged(): void {
    const dragged = this.s.flows.dragged
    const keys = Object.keys(dragged)
    if (keys.length === 0) return
    const shown = this.flowShown()
    if (keys.every((key) => shown.has(key))) return
    const kept: Record<string, FlowPoint> = {}
    for (const key of keys) if (shown.has(key)) kept[key] = dragged[key]
    this.s.flows = { ...this.s.flows, dragged: kept }
  }

  /** Focus one node of the diagram and fit the view (spec 60 §Flows
   *  navigation, Focus and Canvas: from the `Focus` control and from a click
   *  on a shown node). The hop count stays. Choosing the node that is
   *  already the focus fits the view again. */
  setFlowFocus(focus: FlowNodeRef): void {
    // Only a node of the snapshot can be the focus: a stored focus is always
    // in the snapshot it was last checked against (`applySnapshot`).
    if (!focusInSnapshot(this.s.snapshot, focus)) return
    if (!this.focusFlowNode(focus)) return
    this.changed()
    this.flush()
  }

  /** Stores the focus and asks for a fit. False when both already hold. A
   *  node the operator chose is stored also when it is the first vendor the
   *  diagram already shows: it is then kept by a world reload whose first
   *  vendor is another one. */
  private focusFlowNode(focus: FlowNodeRef): boolean {
    const held = this.s.flows.focus
    const same = held !== null && held.kind === focus.kind && held.id === focus.id
    if (same && this.s.flows.fitPending) return false
    this.s.flows = { ...this.s.flows, focus: same ? held : { kind: focus.kind, id: focus.id }, fitPending: true }
    this.pruneFlowDragged()
    return true
  }

  /** Set the hop count, kept within `0` through `8`. The focus stays. A
   *  change that adds a node fits the view, so the added node is on screen;
   *  any other change keeps the pan and the zoom. */
  setFlowHops(hops: number): void {
    // A value that is no number changes nothing.
    if (typeof hops !== 'number' || Number.isNaN(hops)) return
    const next = clampHops(hops)
    if (next === this.s.flows.hops) return
    const before = this.flowShown().size
    const after = this.flowShown(next).size
    this.s.flows = { ...this.s.flows, hops: next, fitPending: this.s.flows.fitPending || after > before }
    this.pruneFlowDragged()
    this.changed()
    this.flush()
  }

  /** `Node gap` or `Layer gap`: an integer kept within `16` through `320`.
   *  A value that is no number changes nothing. */
  setFlowGap(which: 'node' | 'layer', value: number): void {
    const next = clampGap(value)
    if (next === null || next === this.s.flows.gaps[which]) return
    this.s.flows = { ...this.s.flows, gaps: { ...this.s.flows.gaps, [which]: next } }
    this.changed()
    this.flush()
  }

  /** Turn the traveling mark on or off. */
  setFlowMotion(on: boolean): void {
    if (typeof on !== 'boolean' || this.s.flows.motion === on) return
    this.s.flows = { ...this.s.flows, motion: on }
    this.changed()
    this.flush()
  }

  /** Pan and zoom of the canvas. The zoom is kept within `0.1` through
   *  `2.5`; a view that is no set of numbers changes nothing. Setting the
   *  view answers a pending fit. */
  setFlowView(view: FlowView): void {
    if (![view.x, view.y, view.zoom].every((part) => typeof part === 'number' && Number.isFinite(part))) return
    const next = { x: view.x, y: view.y, zoom: clampZoom(view.zoom) }
    const held = this.s.flows.view
    if (!this.s.flows.fitPending && held.x === next.x && held.y === next.y && held.zoom === next.zoom) return
    this.s.flows = { ...this.s.flows, view: next, fitPending: false }
    this.changed()
    this.flush()
  }

  /** Ask the canvas to fit the view to the drawn nodes (`Fit`). The canvas
   *  answers with `setFlowView` once it has measured itself. */
  requestFlowFit(): void {
    if (this.s.flows.fitPending) return
    this.s.flows = { ...this.s.flows, fitPending: true }
    this.changed()
    this.flush()
  }

  /** Where a dragged node lies now: its top-left corner in diagram units.
   *  Only a node that is shown can be placed. */
  setFlowNodePosition(key: string, at: FlowPoint): void {
    if (![at.x, at.y].every((part) => typeof part === 'number' && Number.isFinite(part))) return
    if (!this.flowShown().has(key)) return
    const held = Object.prototype.hasOwnProperty.call(this.s.flows.dragged, key) ? this.s.flows.dragged[key] : undefined
    if (held && held.x === at.x && held.y === at.y) return
    this.s.flows = { ...this.s.flows, dragged: { ...this.s.flows.dragged, [key]: { x: at.x, y: at.y } } }
    this.changed()
    this.flush()
  }

  /** `Reset layout`: clears every dragged position, so every shown node is
   *  placed by the layout again. Pan and zoom stay. */
  resetFlowLayout(): void {
    if (Object.keys(this.s.flows.dragged).length === 0) return
    this.s.flows = { ...this.s.flows, dragged: {} }
    this.changed()
    this.flush()
  }

  /**
   * `Open in Flows` (spec 60 §Open in Flows): switch to Flows with that node
   * as the focus and fit the view. The hop count stays as it is: it is the
   * default until the operator changes it in Flows. A node the snapshot does
   * not carry leaves the operator where they are and says so.
   */
  openInFlows(node: FlowNodeRef): boolean {
    if (!focusInSnapshot(this.s.snapshot, node)) {
      return this.linkMiss(`${node.id} is not in the snapshot: no party or product has that id.`)
    }
    this.focusFlowNode(node)
    this.navigate({ section: 'flows', focus: 'flows' })
    return true
  }

  /** `Open in Flows` for a party id: a vendor, `MAL` or a Pop. */
  openPartyInFlows(id: string): boolean {
    const kind = partyKind(this.s.snapshot, id)
    if (kind === null) return this.linkMiss(`${id} is not in the snapshot: no party has that id.`)
    return this.openInFlows({ kind, id })
  }

  /** `Open in Flows` for a product id. A product id that is a Pop is that
   *  Pop, and one that is the `MAL` id is `MAL` (spec 60 §Layers). */
  openProductInFlows(id: string): boolean {
    const snapshot = this.s.snapshot
    const own = (map: object | null | undefined) => map != null && Object.prototype.hasOwnProperty.call(map, id)
    if (own(snapshot?.pops)) return this.openInFlows({ kind: 'pop', id })
    if (snapshot?.mal?.mal_id === id) return this.openInFlows({ kind: 'mal', id })
    const listed = Object.values(snapshot?.vendors ?? {}).some((vendor) => own(vendor?.products))
    if (!listed) return this.linkMiss(`${id} is not in the snapshot: no product has that id.`)
    return this.openInFlows({ kind: 'product', id })
  }

  /** `Open in Flows` for an id that names a holder or any party or product:
   *  a Pop first, then a product, then a vendor or `MAL`. */
  openIdInFlows(id: string): boolean {
    const snapshot = this.s.snapshot
    const own = (map: object | null | undefined) => map != null && Object.prototype.hasOwnProperty.call(map, id)
    if (own(snapshot?.pops)) return this.openInFlows({ kind: 'pop', id })
    if (Object.values(snapshot?.vendors ?? {}).some((vendor) => own(vendor?.products))) return this.openInFlows({ kind: 'product', id })
    const kind = partyKind(snapshot, id)
    if (kind === null) return this.linkMiss(`${id} is not in the snapshot: no party or product has that id.`)
    return this.openInFlows({ kind, id })
  }

  /** Turn one layer on or off. The focus and the hop count stay. */
  setFlowLayer(layer: FlowLayer, on: boolean): void {
    if (this.s.flows.layers[layer] === on) return
    this.s.flows = { ...this.s.flows, layers: { ...this.s.flows.layers, [layer]: on } }
    this.changed()
    this.flush()
  }

  /**
   * A flow of the diagram opens the list that holds its events, with the
   * tick range set to that tick and every other filter `All` (spec 60
   * §Neighborhood flows, Clicks): a money edge opens Accounts / Movements
   * (with `product` when the focus is a product end of the edge), a
   * settlement edge Books / Movements, a message edge Pipeline with the text
   * set to its `intent_id`.
   */
  openFlow(layer: 'money' | 'settlement' | 'messages', tick: number, opts: { product?: string; intentId?: string } = {}): void {
    // A tick bound is a whole tick id; anything else is no flow of a tick.
    if (!Number.isInteger(tick) || tick < 0) return
    const bound = String(tick)
    if (layer === 'money') {
      this.navigate({
        section: 'accounts',
        subtab: { accounts: 'movements' },
        clear: ['accounts'],
        scope: {
          [filterKey('accounts', 'tickFrom')]: bound,
          [filterKey('accounts', 'tickTo')]: bound,
          [filterKey('accounts', 'product')]: opts.product,
        },
        focus: 'accounts-movements',
      })
    } else if (layer === 'settlement') {
      this.navigate({
        section: 'books',
        subtab: { books: 'movements' },
        clear: ['books'],
        scope: { [filterKey('books', 'tickFrom')]: bound, [filterKey('books', 'tickTo')]: bound },
        focus: 'books-movements',
      })
    } else {
      this.navigate({
        section: 'pipeline',
        clear: ['pipeline'],
        scope: {
          [filterKey('pipeline', 'tickFrom')]: bound,
          [filterKey('pipeline', 'tickTo')]: bound,
          [filterKey('pipeline', 'text')]: opts.intentId,
        },
        focus: 'pipeline',
      })
    }
  }

  /** Pipeline with product set to one product; every other filter is `All`. */
  openPipelineForProduct(productId: string): void {
    this.navigate({
      section: 'pipeline',
      clear: ['pipeline'],
      scope: { [filterKey('pipeline', 'product')]: productId },
      focus: 'pipeline',
    })
  }

  /** Books / Ledgers scoped to one product. */
  openBooksLedgers(productId: string): void {
    this.navigate({ section: 'books', subtab: { books: 'ledgers' }, scope: { booksProduct: productId }, focus: 'books-ledgers' })
  }

  /** Accounts / Balances scoped to one product. The Pop selector returns to
   *  its default for that product. */
  openAccountsBalances(productId: string): void {
    this.navigate({
      section: 'accounts',
      subtab: { accounts: 'balances' },
      scope: { accountsProduct: productId, accountsPop: undefined, accountsRow: undefined },
      focus: 'accounts-balances',
    })
  }

  /**
   * Accounts / Balances on one product, with the Pop selector set when the
   * link names a Pop, and one row shown when exactly one row answers the link
   * (spec 60 §Container kinds: backing cash, a Pop's cash in hand, bank claim
   * and instrument balance). `row` is a `rowKey` of `containers.ts`. The row
   * is marked until the Balances product or Pop scope changes (`setScope`),
   * and a link that names no row removes the mark. The filters of Accounts /
   * Movements stay as they are.
   */
  openBalancesRow(target: { productId: string; popId?: string; row?: string }): void {
    this.navigate({
      section: 'accounts',
      subtab: { accounts: 'balances' },
      scope: { accountsProduct: target.productId, accountsPop: target.popId, accountsRow: target.row },
      focus: 'accounts-balances',
    })
  }

  /** Obligations with one row selected. The scope moves to that row's
   *  creditor so it is in the list, the further filters are `All`, and the
   *  status switch moves only as far as needed to show the row. */
  private showObligation(row: Obligation, closed: boolean, late: boolean): void {
    const current = obligationStatus(this.s)
    let status: ObligationStatus = current
    if (closed && current === 'open') status = 'closed'
    if (!closed && current === 'closed') status = 'open'
    this.navigate(
      {
        section: 'obligations',
        clear: ['obligations'],
        scope: {
          obligationsRole: 'creditor',
          obligationsQueue: 'issued',
          obligationsStatus: status === 'open' ? undefined : status,
          ...(typeof row.creditor_agent_id === 'string' && row.creditor_agent_id
            ? { obligationsAgent: row.creditor_agent_id }
            : {}),
        },
        selected: { obligation: row.invoice_id },
        focus: 'obligations',
      },
      late,
    )
  }

  /**
   * Open Obligations on the obligation that matches: an open row of the
   * snapshot, or a closed row of retained history. `miss` starts the sentence
   * said when nothing matches; the operator then stays where they are. `link`
   * names the link in Logs.
   *
   * The closed rows are read once before the link decides, in two cases:
   *   - the rows held have no match;
   *   - the match is a closed row and the switch is on Open. The rows held
   *     are then those of the connect read, however old, and the server may
   *     have pruned the invoice since: a closed row outside retention is not
   *     shown (spec 60 §Web client filters and World layout, Obligations).
   *     While Closed or All is shown the rows follow every tick, and the link
   *     asks for nothing.
   * A read that was already in flight was sent before the link was pressed:
   * when it has no match, one more follows before a miss. A read that fails
   * keeps the rows held, and the view says that it failed. Without a live
   * stream nothing is read: the rows held decide.
   *
   * The answer of that read does not move an operator who has moved on
   * meanwhile (spec 60 §In-app links: a link moves the operator, a late
   * answer does not): the link is dropped, and Logs says so.
   */
  private async goToObligation(match: (row: Obligation) => boolean, miss: string, link: string): Promise<boolean> {
    const resetCount = this.s.resetCount
    const moves = this.moves
    let found = matchObligation(this.s, match)
    let read = false
    const unverified = found !== null && found.closed && obligationStatus(this.s) === 'open'
    if ((!found || unverified) && commandsEnabled(this.s)) {
      let reads = this.closedInFlight !== null ? 2 : 1
      do {
        await this.readClosedObligations()
        // The world was replaced meanwhile: the link was of the old one.
        if (resetCount !== this.s.resetCount) return false
        if (moves !== this.moves) {
          this.notice(`${link} dropped: the section or sub-tab was changed while closed obligations were read`)
          return false
        }
        read = true
        found = matchObligation(this.s, match)
      } while (!found && --reads > 0 && commandsEnabled(this.s))
    }
    if (!found) {
      const closed = this.s.closed
      let why = 'it is not open and retained history does not hold it'
      if (!commandsEnabled(this.s)) why = 'it is not open, and closed obligations are not read while no stream is live'
      else if (closed.status === 'failed') why = `it is not open, and closed obligations could not be read (${String(closed.error)})`
      return this.linkMiss(`${miss}: ${why}.`)
    }
    this.showObligation(found.row, found.closed, read)
    return true
  }

  /**
   * Open Obligations on one invoice: an open obligation of the snapshot, or
   * a closed obligation of retained history (spec 60 §In-app links, Detail
   * panes). Returns false, and stays, when nothing matches.
   */
  openInvoice(invoiceId: string): Promise<boolean> {
    return this.goToObligation(
      (o) => o.invoice_id === invoiceId,
      `No obligation matches ${invoiceId}`,
      `link to ${invoiceId}`,
    )
  }

  /**
   * Drill-through from a message to Obligations with the correlated entity
   * selected (spec 60 View F; §Web client, Sections). The message's
   * `invoice_id` is used; the `settlement_demand_id` only when the message
   * names no invoice, because a demand id is shared by many invoices. A
   * closed retained obligation is a match. Returns false, and stays in
   * Messages, when nothing matches.
   */
  async drillToObligation(messageId: number): Promise<boolean> {
    const entry = this.s.messages.find((m) => m.id === messageId)
    if (!entry) return false
    const invoiceId = entry.message.invoice_id
    const demandId = entry.message.settlement_demand_id
    const from = `message ${String(entry.message.message_id ?? '')}`
    const miss = `${from}: no obligation matches`
    if (invoiceId) {
      return this.goToObligation(
        (o) => o.invoice_id === invoiceId,
        `${miss} ${String(invoiceId)}`,
        `${from}: link to ${String(invoiceId)}`,
      )
    }
    if (demandId) {
      return this.goToObligation(
        (o) => o.settlement_demand_id === demandId || o.invoice_id === demandId,
        `${miss} ${String(demandId)}`,
        `${from}: link to ${String(demandId)}`,
      )
    }
    return this.linkMiss(`${miss} (no correlation id)`)
  }
}

function newCommandId(): string {
  const c = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto
  if (c && typeof c.randomUUID === 'function') return c.randomUUID()
  return `cmd-${Date.now().toString(16)}-${Math.floor(Math.random() * 1e9).toString(16)}`
}
