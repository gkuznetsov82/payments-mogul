// Shapes the web client reads from the simulation server (spec 51, 52).
// The snapshot is typed loosely on purpose: a field is shown when present and
// omitted when absent (ADR-0009 decision 11), so nothing here is required
// beyond what the session join needs.

export type Payload = Record<string, unknown>

export interface Money {
  amount: string | number
  currency?: string
}

export interface Envelope {
  event: string
  data: Payload
  seq?: number
}

export interface HistoryRecord {
  seq: number
  tick_id: number
  event: string
  data: Payload
}

export interface HistoryResponse {
  world_generation: number
  retained_from_tick: number | null
  retained_to_tick: number | null
  events: HistoryRecord[]
  next_after_seq: number | null
}

/** One `pipeline_role_bindings` entry that names a product (spec 52
 *  §Neighborhood flows, ADR-0011 decision 6). */
export interface BoundProduct {
  role?: string
  product_id?: string
}

export interface ProductSnap extends Payload {
  product_id?: string
  product_label?: string
  bound_products?: BoundProduct[]
}

export interface VendorSnap extends Payload {
  vendor_id?: string
  vendor_label?: string
  operational?: boolean
  products?: Record<string, ProductSnap>
}

export interface PopLinkSnap extends Payload {
  vendor_id?: string
  product_id?: string
  known?: boolean
}

export interface PopSnap extends Payload {
  pop_id?: string
  pop_label?: string
  product_links?: PopLinkSnap[]
}

export interface MalSnap extends Payload {
  mal_id?: string
  mal_label?: string
}

export interface ContainerRow extends Payload {
  agent_id?: string | null
  product_id?: string
  container_ref?: string
  /** The holder when the holder is a Pop; null otherwise (spec 52 §Money storage). */
  pop_id?: string | null
  /** The depositor of a `{ctx.holder}` row: a Pop id or an instrument product
   *  id. With `claim_ref` it is the claim identity (spec 52 §Money storage). */
  holder_id?: string | null
  /** The holder's reference of a claim at a custodian. */
  claim_ref?: string | null
  is_sink?: boolean
  path?: string
  currency?: string
  current_balance?: number | Money | null
  movement_net?: number | Money | null
  movement_count?: number
}

export interface LedgerRow extends Payload {
  product_id?: string
  ledger_ref?: string
  path?: string
  currency?: string
  net_amount?: number | Money | null
  posting_count?: number
}

export interface Obligation extends Payload {
  invoice_id: string
  invoice_category?: string
  settlement_demand_id?: string | null
  creditor_agent_id?: string | null
  debtor_agent_id?: string | null
  payable?: boolean
  on_hold?: boolean
  last_resolution?: Payload | null
}

export interface SnapshotConfig extends Payload {
  intake_window_ms?: number
  tick_wall_clock_base_ms?: number
  amount_scale_dp?: number
  debug_history_default_ticks?: number
  debug_history_max_ticks?: number
}

export interface Snapshot extends Payload {
  tick_id?: number
  run_mode?: string
  engine_state?: string
  intake_open?: boolean
  world_generation?: number
  simulation_date?: string
  scenario_start_date_resolved?: string
  default_currency?: string
  speed_multiplier?: number
  effective_intake_window_ms?: number
  effective_tick_wall_clock_base_ms?: number
  config?: SnapshotConfig
  last_event_seq?: number
  obligations?: Obligation[]
  ledgers?: LedgerRow[]
  containers?: ContainerRow[]
  vendors?: Record<string, VendorSnap>
  pops?: Record<string, PopSnap>
  mal?: MalSnap | null
}

// ---------------------------------------------------------------- client state

export type SectionId = 'world' | 'pipeline' | 'books' | 'accounts' | 'obligations' | 'messages' | 'logs' | 'flows'

/** The four windowed lists (spec 60 §Web client, Session and history). */
export type LogId = 'pipeline' | 'books' | 'accounts' | 'logs'

export type Tone = 'text' | 'muted' | 'accent' | 'ok' | 'warning' | 'alert'

export interface LogEntry {
  /** Client-local row key. Never sent to the server. */
  id: number
  /** Stream `seq`; null for a client notice. */
  seq: number | null
  /** The tick the line belongs to (spec 60 §Window). */
  tick: number
  /** Event name; null for a client notice with no stream payload. */
  event: string | null
  data: Payload | null
  text: string
  tone: Tone
  /** Wall-clock time the client wrote the line, `HH:MM:SS`. */
  ts: string
}

export interface Message extends Payload {
  message_id?: string
  severity?: string
  message_type?: string
  agent_id?: string | null
  invoice_id?: string | null
  settlement_demand_id?: string | null
  body?: string
  /** Client-local (spec 60 View F): mark read is never sent to the server. */
  read: boolean
}

export interface MessageEntry {
  /** Client-local row key. */
  id: number
  tick: number
  message: Message
}

/** What retained history holds for one `invoice_id` (spec 60 §Web client
 *  filters and World layout, Obligations). */
export interface InvoiceHistory {
  invoice: Payload
  /** `seq` of the latest retained `invoice_transaction_event`. */
  invoiceSeq: number
  /** Latest retained `settlement_resolution_event`, or null. */
  resolution: Payload | null
  /** `seq` of the latest retained resolution with `final_status = paid`; 0 when none. */
  paidSeq: number
}

export interface ClosedObligations {
  /**
   * `none`: not read yet in this world. `loading`: a read is in flight; the
   * entries of the last read stay in `records` meanwhile. `ok`: `records` is
   * what the server retained at the last read. `failed`: the last read
   * failed; `error` says why, and the entries read before it stay. The read
   * that follows a tick while the last one is `ok` leaves `ok` as it is, so
   * the view does not change once per tick.
   */
  status: 'none' | 'loading' | 'ok' | 'failed'
  /** One entry per invoice whose invoice event is retained, open or closed,
   *  in issue order. `closedObligations()` picks the closed ones. */
  records: InvoiceHistory[]
  /** `retained_from_tick` of the last successful read; null before one, and
   *  when the server's store was empty. */
  retainedFromTick: number | null
  /** Reason of the last failed read; null after a read that succeeded. */
  error: string | null
}

/** Where an in-app link asks keyboard focus to land (spec 60 §In-app links). */
export type FocusTarget =
  | 'obligations'
  | 'pipeline'
  | 'books-movements'
  | 'books-ledgers'
  | 'accounts-movements'
  | 'accounts-balances'
  | 'world-agents'
  | 'world-pops'
  | 'flows'

/** A node of the neighborhood diagram (spec 60 §Neighborhood flows). */
export type FlowNodeKind = 'vendor' | 'product' | 'pop' | 'mal'

export interface FlowNodeRef {
  kind: FlowNodeKind
  id: string
}

export type FlowLayer = 'money' | 'settlement' | 'population' | 'messages'

/** Client state of the Flows section. It is not a command and is never
 *  written to the world. */
export interface FlowsUi {
  /** The focused node; null means the first vendor in snapshot order. */
  focus: FlowNodeRef | null
  /** Hop count, `0` through `8`. */
  hops: number
  layers: Record<FlowLayer, boolean>
  /** `Node gap` and `Layer gap`, each `16` through `320` (handoff 103). */
  gaps: FlowGaps
  /** Whether a mark travels along the Transfers and Payments edges of a
   *  newly committed tick. */
  motion: boolean
  /** Where the operator dropped a node: its top-left corner in diagram
   *  units, by node key. Only nodes that are still shown are kept. */
  dragged: Record<string, FlowPoint>
  /** Pan and zoom of the canvas. */
  view: FlowView
  /** The view is to be fitted to the drawn nodes as soon as the canvas can
   *  measure itself: after a focus change, `Open in Flows`, a hop change
   *  that added a node, and a world reload. */
  fitPending: boolean
}

/** A point of the diagram, or of the viewport. */
export interface FlowPoint {
  x: number
  y: number
}

/** Where the diagram is drawn: a diagram point `p` is on screen at
 *  `p * zoom + (x, y)`. */
export interface FlowView {
  x: number
  y: number
  zoom: number
}

export interface FlowGaps {
  node: number
  layer: number
}

export type ConnState =
  | 'idle' // nothing attempted yet
  | 'connecting' // an attempt is in progress
  | 'live' // the event stream is open and joined
  | 'waiting' // between automatic retries
  | 'offline' // retries halted (spec 52 §Shutdown: will_restart = false)
  | 'exited' // the operator used Exit

export interface Banner {
  tone: 'accent' | 'warning' | 'alert'
  text: string
}

export interface Timing {
  inIntake: boolean
  intakeStartedAt: number | null
  intakeMs: number
  /** Set at intake close: the processing slice of the same tick budget. */
  processingStartedAt: number | null
  processingMs: number
  /** False between intake close and tick commit. */
  committed: boolean
}

export interface ControlResult {
  action: string
  accepted: boolean | null
  effect: string
  runMode: string
  reason: string
}

export interface OlderInfo {
  /** Lines at the top of the list that Older fetched. */
  fetchedLines: number
  /** The oldest tick Older has looked back to; null when none was fetched. */
  fetchedOldestTick: number | null
  busy: boolean
}

/** Web World sub-tabs (spec 60 §Web client filters and World layout): the
 *  gates live on the selected product of Agents; there is no Controls tab. */
export type WorldTab = 'summary' | 'agents' | 'pops'
export type BooksTab = 'ledgers' | 'movements'
export type AccountsTab = 'balances' | 'movements'

export interface UiState {
  section: SectionId
  subtab: { world: WorldTab; books: BooksTab; accounts: AccountsTab }
  /**
   * Scope selector and filter values, by key. An absent key means "the
   * default", which the section derives from the current snapshot
   * (spec 60 §Scope selectors). No world id is ever a default in code.
   * `accountsRow` is the Balances row a link asked to show (a `rowKey` of
   * `containers.ts`, handoff 96): set by `openBalancesRow`, removed when the
   * Balances product or Pop scope changes.
   */
  scope: Record<string, string | undefined>
  selected: {
    pipeline: number | null
    books: number | null
    accounts: number | null
    logs: number | null
    /** `invoice_id` of the selected obligation. */
    obligation: string | null
    /** Client row id of the selected message. */
    message: number | null
  }
}

export interface SessionState {
  conn: ConnState
  banner: Banner | null
  /** Wall-clock ms of the next automatic attempt; null when none is scheduled. */
  reconnectAt: number | null
  snapshot: Snapshot | null
  runMode: string
  intakeOpen: boolean
  tickId: number
  simulationDate: string
  defaultCurrency: string
  worldGeneration: number | null
  speed: number
  amountScaleDp: number
  timing: Timing
  /** Payload of the last `tick_committed` the client holds. */
  lastTickSummary: Payload | null
  lastControl: ControlResult | null
  lastAck: string | null
  /** Window depth N in ticks (spec 60 §Depth). */
  historyTicks: number
  historyMaxTicks: number | null
  lineCap: number
  logs: Record<LogId, LogEntry[]>
  older: Record<LogId, OlderInfo>
  /** Lowest tick the server said it retains; null when unknown. */
  retainedFromTick: number | null
  lastCommittedTick: number | null
  messages: MessageEntry[]
  /** Closed obligations as read from retained history (handoff 94). */
  closed: ClosedObligations
  /** Says why an in-app link did not navigate; null when there is nothing to say. */
  linkNotice: string | null
  /** Flows section: focus, hop count and layers (handoff 95). */
  flows: FlowsUi
  /**
   * The lowest tick whose events this client holds in full, as far as the
   * fill, the join and the stream go. Null when it cannot say: after a fill
   * and a join that both failed, until one tick has been seen from its
   * start; and while the snapshot is of a tick whose events are not in yet
   * (between the snapshot read of a connect and its fill, and after a read
   * that overtook the stream, until that tick's commit arrives). A held-tick
   * mark, not an accumulator. The line cap is judged apart, per list.
   */
  flowsHeldFrom: number | null
  ui: UiState
  /** Rises by one on every world reset. */
  resetCount: number
}
