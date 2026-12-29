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
//   - the commands, which only call the existing HTTP endpoints.
//
// It holds no vendor, product or Pop id: every id comes from the snapshot or
// from an event payload.

import { LOG_TITLES, SECTION_EVENTS, fmtMs, formatEventLine } from '../format'
import type {
  ConnState,
  Envelope,
  HistoryRecord,
  LogEntry,
  LogId,
  Message,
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
    ui: initialUi(),
    resetCount: 0,
  }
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

  /** One-shot request to move keyboard focus, set by a successful
   *  drill-through and taken by the section that owns the target. */
  private focusRequest: 'obligations' | null = null

  private refreshInFlight: Promise<void> | null = null
  private refreshAgain = false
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
    // The obligation a drill-through selected is gone with its world.
    this.focusRequest = null
    this.s.messages = []
    this.dirtyMessages = true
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
    s.snapshot = snap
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
    const selected = s.ui.selected.obligation
    if (selected !== null && !(snap.obligations ?? []).some((o) => o.invoice_id === selected)) {
      s.ui = { ...s.ui, selected: { ...s.ui.selected, obligation: null } }
    }
    this.changed()
    return true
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

  /** Every record of one query to GET /history/events, following
   *  `next_after_seq` until it is null (spec 51 §Event history query). */
  private async fetchHistory(q: {
    fromTick: number
    toTick?: number
    events?: readonly string[]
    afterSeq?: number
    generation: number | null
    /** Bound on each page request; set while a connect attempt waits on it. */
    timeoutMs?: number
  }): Promise<HistoryPage> {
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
      if (next === null) break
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
      return this.applySnapshot(snap, true)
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
        generation = this.s.worldGeneration
        const tick = this.s.tickId
        fromTick = Math.max(0, tick - this.s.historyTicks + 1)
        try {
          const page = await this.fetchHistory({ fromTick, generation, timeoutMs: timeout })
          if (epoch !== this.epoch) return
          this.noteRetention(page)
          const applied = this.applyRecords(page.records)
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
        const page = await this.fetchHistory({
          fromTick,
          afterSeq: this.maxAppliedSeq,
          generation: this.s.worldGeneration,
          timeoutMs: timeout,
        })
        if (gone()) return
        this.noteRetention(page)
        const applied = this.applyRecords(page.records)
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
          fromTick = Math.max(0, this.s.tickId - this.s.historyTicks + 1)
        } catch (inner) {
          if (gone()) return
          this.notice(`snapshot read failed: ${errText(inner)}`, 'alert')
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
    try {
      const oldest = oldestHeldTick(this.getState(), log)
      const toTick = oldest - 1
      const fromTick = Math.max(0, oldest - this.s.historyTicks)
      let page: HistoryPage
      try {
        page = await this.fetchHistory({
          fromTick,
          toTick,
          events: SECTION_EVENTS[log],
          generation,
          // Bounded, so a request that never answers cannot leave the list on "fetching".
          timeoutMs: this.deps.connectTimeoutMs ?? CONNECT_TIMEOUT_MS,
        })
      } catch (err) {
        if (err instanceof GenerationMismatch) {
          this.notice(
            `Older (${title}) discarded: the response is for world generation ${String(err.got)}, ` +
              `the snapshot for ${String(err.expected)}; reading the snapshot again`,
            'warning',
          )
          await this.refreshSnapshot()
        } else {
          // Spec 60: a failed fetch is logged with its reason; the list keeps
          // what it showed.
          this.notice(`Older failed (${title}): ${errText(err)}`, 'alert')
        }
        return
      }
      if (this.s.resetCount !== resetCount || this.s.worldGeneration !== generation) return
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
    // A focus request belongs to the drill-through that made it. Once the
    // operator switches section it is spent: opening Obligations later by
    // its tab or key must not take keyboard focus.
    this.focusRequest = null
    this.s.ui = { ...this.s.ui, section }
    this.changed()
    this.flush()
  }

  setSubtab<K extends keyof UiState['subtab']>(section: K, tab: UiState['subtab'][K]): void {
    if (this.s.ui.subtab[section] === tab) return
    this.s.ui = { ...this.s.ui, subtab: { ...this.s.ui.subtab, [section]: tab } }
    this.changed()
    this.flush()
  }

  /** Set one scope selector or filter. `undefined` returns it to its default. */
  setScope(key: string, value: string | undefined): void {
    if (this.s.ui.scope[key] === value) return
    this.s.ui = { ...this.s.ui, scope: { ...this.s.ui.scope, [key]: value } }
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
  consumeFocus(target: 'obligations'): boolean {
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

  /**
   * Drill-through from a message to Obligations with the correlated entity
   * selected (spec 60 View F). The Obligations scope moves to the creditor of
   * that obligation so the selected row is in the list. Returns false, and
   * stays in Messages, when no open obligation matches (for example the
   * invoice the message names has been paid).
   */
  drillToObligation(messageId: number): boolean {
    const entry = this.s.messages.find((m) => m.id === messageId)
    if (!entry) return false
    const invoiceId = entry.message.invoice_id
    const demandId = entry.message.settlement_demand_id
    const obligations = this.s.snapshot?.obligations ?? []
    // The demand id is consulted only when the message names no invoice, as
    // the TUI does: a demand id is shared by many invoices, so falling back to
    // it for an invoice that is no longer open would select another invoice.
    const target = invoiceId
      ? obligations.find((o) => o.invoice_id === invoiceId)
      : demandId
        ? obligations.find((o) => o.settlement_demand_id === demandId || o.invoice_id === demandId)
        : undefined
    if (!target) {
      this.notice(
        `message ${String(entry.message.message_id ?? '')}: no open obligation matches ` +
          `${String(invoiceId || demandId || '(no correlation id)')}`,
        'warning',
      )
      return false
    }
    const scope: UiState['scope'] = { ...this.s.ui.scope, obligationsRole: 'creditor', obligationsQueue: 'issued' }
    if (typeof target.creditor_agent_id === 'string' && target.creditor_agent_id) {
      scope.obligationsAgent = target.creditor_agent_id
    }
    this.s.ui = {
      ...this.s.ui,
      section: 'obligations',
      scope,
      selected: { ...this.s.ui.selected, obligation: target.invoice_id },
    }
    // Spec 60 §Web client, Sections: a successful drill-through moves
    // keyboard focus to the Obligations list.
    this.focusRequest = 'obligations'
    this.changed()
    this.flush()
    return true
  }
}

function newCommandId(): string {
  const c = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto
  if (c && typeof c.randomUUID === 'function') return c.randomUUID()
  return `cmd-${Date.now().toString(16)}-${Math.floor(Math.random() * 1e9).toString(16)}`
}
