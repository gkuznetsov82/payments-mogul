// Presentation helpers. Payload text is returned as plain strings and is only
// ever rendered as React text, so brackets and other characters in ids and
// paths are never treated as markup (spec 60 §Display rules, Literal text).

import type { LogId, Payload, Tone } from './types'

/** Counts render as integers (spec 60 §Numeric presentation rule). */
export function fmtCount(value: unknown): string {
  const n = typeof value === 'number' ? value : Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(n)) return String(value ?? 0)
  return Math.trunc(n).toLocaleString('en-US')
}

function isMoney(value: unknown): value is { amount: unknown; currency?: unknown } {
  return typeof value === 'object' && value !== null && 'amount' in value
}

/** The numeric part of a money object or a bare number; null when it has none. */
export function amountNumber(value: unknown): number | null {
  const raw = isMoney(value) ? value.amount : value
  if (raw === null || raw === undefined || raw === '') return null
  const n = typeof raw === 'number' ? raw : Number(raw)
  return Number.isFinite(n) ? n : null
}

/**
 * Amounts render with currency and `amount_scale_dp` (criterion 17). A money
 * object carries its own currency; a bare number takes `currency` when given.
 */
export function fmtAmount(value: unknown, dp: number, currency?: string | null): string {
  const ccy = isMoney(value) && typeof value.currency === 'string' && value.currency ? value.currency : currency || ''
  const n = amountNumber(value)
  if (n === null) {
    const raw = isMoney(value) ? value.amount : value
    return `${raw === null || raw === undefined ? '?' : String(raw)}${ccy ? ` ${ccy}` : ''}`
  }
  const text = n.toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp })
  return ccy ? `${text} ${ccy}` : text
}

/** A share in `[0, 1]` as a percentage with one decimal. */
export function fmtShare(value: unknown): string {
  const n = Number(value)
  return `${(Number.isFinite(n) ? n * 100 : 0).toFixed(1)}%`
}

export function fmtMs(ms: unknown): string {
  const n = Number(ms)
  if (!Number.isFinite(n) || n <= 0) return '0s'
  if (n < 60_000) return `${(n / 1000).toFixed(1)}s`
  const m = Math.floor(n / 60_000)
  const s = Math.floor((n % 60_000) / 1000)
  return `${m}:${String(s).padStart(2, '0')}`
}

export function fmtSpeed(value: unknown): string {
  const n = Number(value)
  if (!Number.isFinite(n)) return '1×'
  return `${Number.isInteger(n) ? n : Number(n.toFixed(2))}×`
}

function stableStringify(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value) ?? String(value)
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(', ')}]`
  const obj = value as Record<string, unknown>
  return `{${Object.keys(obj)
    .sort()
    .map((key) => `${JSON.stringify(key)}: ${stableStringify(obj[key])}`)
    .join(', ')}}`
}

/** One detail-pane value; nested values in full (spec 60 §Selected-row detail). */
export function fmtValue(value: unknown): string {
  if (value === null || value === undefined) return 'null'
  if (typeof value === 'object') return stableStringify(value)
  return String(value)
}

/** `key: value` lines in a stable (sorted) order, one field per line. */
export function detailLines(record: Payload | null | undefined): string[] {
  if (!record) return []
  return Object.keys(record)
    .sort()
    .map((key) => `${key}: ${fmtValue(record[key])}`)
}

/** One end of a transfer: its path, or `-` when the event names none. */
function end(value: unknown): string {
  return value === null || value === undefined || value === '' ? '-' : String(value)
}

function s(value: unknown): string {
  return value === null || value === undefined ? 'None' : String(value)
}

export interface EventLine {
  log: LogId
  text: string
  tone: Tone
}

/**
 * The list a stream event is written to and its line text, from the payload
 * alone, so a live event, a filled record and an Older record render the same
 * line (spec 60 §TUI history window, Stage 3). Null when the event writes no
 * line. The mapping is the one of spec 60 §Web client, Windowed event names;
 * any other event is shown in Logs with its payload in the detail pane.
 */
export function formatEventLine(event: string, data: Payload, dp: number): EventLine | null {
  const amt = (value: unknown) => fmtAmount(value, dp)
  const tick = `T${s(data.tick_id)}`
  switch (event) {
    case 'state_snapshot':
      return null
    case 'tick_committed': {
      const date = data.simulation_date ? ` [${s(data.simulation_date)}]` : ''
      let text =
        `tick_committed ${tick}${date} ob_acc=${fmtCount(data.onboard_accepted ?? 0)} ` +
        `tx_ok=${fmtCount(data.transact_succeeded ?? 0)} amt=${amt(data.transact_amount ?? 0)} `
      if ('income_amount' in data) {
        text +=
          `income=${amt(data.income_amount)} loaded=${amt(data.loaded_amount ?? 0)} ` +
          `withdrawn=${amt(data.withdrawn_amount ?? 0)} `
      }
      if ('absorbed_amount' in data) {
        text += `absorbed=${fmtCount(data.absorbed_txn_count ?? 0)}/${amt(data.absorbed_amount)} `
      }
      text += `proc_remaining=${fmtMs(data.inter_tick_wait_ms ?? 0)}`
      return { log: 'logs', text, tone: 'accent' }
    }
    case 'tick_intake_window_opened':
      return { log: 'logs', text: `intake_opened ${tick}`, tone: 'muted' }
    case 'tick_intake_window_closed':
      return { log: 'logs', text: `intake_closed ${tick}`, tone: 'muted' }
    case 'tick_user_inputs_processed':
      if (!data.command_count) return null
      return { log: 'logs', text: `inputs_processed ${tick} commands=${s(data.command_count)}`, tone: 'accent' }
    case 'pause_requested':
      return { log: 'logs', text: `pause_requested ${tick} (pause after commit)`, tone: 'warning' }
    case 'pause_cancelled':
      return { log: 'logs', text: `pause_cancelled ${tick} (resumed continuous play)`, tone: 'ok' }
    case 'command_ack': {
      const reason = data.rejection_reason ? ` reason=${s(data.rejection_reason)}` : ''
      return {
        log: 'logs',
        text:
          `command_ack ${String(data.command_id ?? '').slice(0, 8)}... accepted=${s(data.accepted)} ` +
          `target_tick=${s(data.target_tick)}${reason}`,
        tone: data.accepted ? 'ok' : 'alert',
      }
    }
    case 'action_outcome': {
      const kind = data.intent_kind || data.action_type
      const ok = data.status === 'accepted' || data.status === 'success'
      const detail =
        data.action_type === 'Onboard'
          ? `acc=${fmtCount(data.accepted_pop_count ?? 0)}`
          : `txn=${fmtCount(data.successful_txn_count ?? 0)} amt=${amt(data.successful_total_amount ?? 0)}`
      const target = data.product_id ? ` at=${s(data.vendor_id)}/${s(data.product_id)}` : ''
      const need = data.category ? ` need=${s(data.category)}/${s(data.presence)}/${s(data.geography)}` : ''
      return {
        log: 'logs',
        text: `${s(kind)} ${tick} pop=${s(data.pop_id)}${target}${need} ${detail} [${s(data.reason_code)}]`,
        tone: ok ? 'ok' : 'warning',
      }
    }
    case 'operator_message_event': {
      const severity = s(data.severity ?? 'info')
      return {
        log: 'logs',
        text:
          `msg/${severity} ${s(data.message_type)} agent=${s(data.agent_id)} ` +
          `entity=${s(data.invoice_id || data.settlement_demand_id || '-')}`,
        tone: severity === 'critical' ? 'alert' : severity === 'warning' ? 'warning' : 'accent',
      }
    }
    case 'operator_action_ack_event':
      return {
        log: 'logs',
        text:
          `action_ack ${s(data.action)} ${s(data.entity_type)}=${s(data.entity_id)} accepted=${s(data.accepted)}` +
          (data.rejection_reason ? ` reason=${s(data.rejection_reason)}` : ''),
        tone: data.accepted ? 'accent' : 'alert',
      }
    case 'speed_changed':
      return {
        log: 'logs',
        text:
          `speed_changed ${fmtSpeed(data.previous_multiplier ?? data.speed_multiplier)} → ` +
          `${fmtSpeed(data.speed_multiplier)} (intake=${fmtMs(data.effective_intake_window_ms)}, ` +
          `tick=${fmtMs(data.effective_tick_wall_clock_base_ms)})`,
        tone: 'accent',
      }
    case 'world_restarting':
      return {
        log: 'logs',
        text: `world_restarting gen=${s(data.world_generation)} reason=${s(data.reason ?? 'unknown')}`,
        tone: 'warning',
      }
    case 'world_restarted':
      return { log: 'logs', text: `world_restarted gen=${s(data.world_generation)} tick=${s(data.tick_id)}`, tone: 'ok' }
    case 'world_restart_failed':
      return {
        log: 'logs',
        text:
          `world_restart_failed gen=${s(data.world_generation)} codes=${fmtValue(data.error_codes ?? [])} ` +
          `reason=${s(data.rejection_reason ?? 'unknown')}`,
        tone: 'alert',
      }
    case 'server_shutdown':
      return {
        log: 'logs',
        text:
          `server_shutdown reason=${s(data.reason ?? 'unknown')} grace=${fmtMs(data.grace_period_ms ?? 0)} ` +
          `reconnect_after=${fmtMs(data.reconnect_after_ms ?? 2000)} will_restart=${Boolean(data.will_restart)}`,
        tone: 'warning',
      }

    // ---- Pipeline (spec 60 View B)
    case 'transaction_intent_event': {
      const root = data.root_intent_id ?? data.intent_id
      let tags = data.message_kind ? ` kind=${s(data.message_kind)}` : ''
      if (data.category) tags += ` need=${s(data.category)}/${s(data.presence)}/${s(data.geography)}`
      if (data.mcc) tags += ` mcc=${s(data.mcc)} 3ds=${s(data.threeds_rate)}`
      const head = `prof=${s(data.pipeline_profile_id)} id=${s(data.intent_id)}${tags} root=${s(root)}`
      if ((data.intent_stage ?? 'routed_outgoing') === 'original_incoming') {
        return {
          log: 'pipeline',
          text: `intent[original] ${tick} ${head} src=${s(data.product_id)} n=${s(data.txn_count)} amt=${amt(data.amount)}`,
          tone: 'accent',
        }
      }
      const status = s(data.status ?? 'executed')
      return {
        log: 'pipeline',
        text:
          `intent[routed/${status}] ${tick} ${head} src=${s(data.product_id)} -> ${s(data.destination_role)} ` +
          `(${s(data.destination_product_id)}) n=${s(data.txn_count)} amt=${amt(data.amount)} ` +
          `vd=${s(data.value_date_policy)}=${s(data.resolved_value_date)} reason=${s(data.reason_code ?? 'OK')}`,
        tone: status === 'executed' ? 'text' : status === 'pending' ? 'warning' : 'alert',
      }
    }
    case 'fee_accrual_event':
      return {
        log: 'pipeline',
        text:
          `fee ${tick} prof=${s(data.pipeline_profile_id)} id=${s(data.fee_id)} trig=${s(data.trigger_id)} ` +
          `prod=${s(data.product_id)} bene=${s(data.beneficiary_role)}/${s(data.beneficiary_product_id)} ` +
          `fixed=${amt(data.fixed_component)} pct=${amt(data.percent_component)} total=${amt(data.fee_amount)} ` +
          `due=${s(data.settlement_due_date)} status=${s(data.status)}`,
        tone: 'warning',
      }
    case 'invoice_transaction_event':
      return {
        log: 'pipeline',
        text:
          `invoice ${tick} date=${s(data.simulation_date)} id=${s(data.invoice_id)} ` +
          `category=${s(data.invoice_category ?? 'fee')} amt=${amt(data.amount)} ` +
          `payable=${s(data.payable ?? true)} status=${s(data.status)}`,
        tone: 'warning',
      }
    case 'settlement_demand_event':
      return {
        log: 'pipeline',
        text:
          `demand ${tick} ${s(data.settlement_demand_id)} ${s(data.creditor_agent_id)} <- ` +
          `${s(data.debtor_agent_id)} amt=${amt(data.amount)}`,
        tone: 'accent',
      }

    // ---- Books / Movements (spec 60 View C)
    case 'posting_entry_event':
      return {
        log: 'books',
        text:
          `post ${tick} prof=${s(data.pipeline_profile_id)} id=${s(data.posting_id)} trig=${s(data.trigger_id)} ` +
          `${s(data.source_ledger_path)} -> ${s(data.destination_ledger_path)} amt=${amt(data.amount)} ` +
          `vd=${s(data.value_date_policy)}=${s(data.resolved_value_date)}`,
        tone: 'text',
      }
    case 'settlement_resolution_event': {
      const final = s(data.final_status)
      return {
        log: 'books',
        text:
          `settle ${tick} inv=${s(data.invoice_id)} category=${s(data.invoice_category ?? 'fee')} ` +
          `mode=${s(data.mode)} settled=${amt(data.settled_amount)} residual=${amt(data.residual_amount)} final=${final}`,
        tone: final === 'paid' ? 'ok' : 'alert',
      }
    }

    // ---- Accounts / Movements (spec 60 View D)
    case 'value_transfer_event': {
      const status = s(data.status)
      return {
        log: 'accounts',
        text:
          `xfer ${tick} prof=${s(data.pipeline_profile_id)} id=${s(data.transfer_id)} trig=${s(data.trigger_id)} ` +
          // A backing-cash movement names only the side whose cash moved
          // (spec 52 §Money storage); the other side is shown as `-`.
          `${end(data.source_container_path)} -> ${end(data.destination_container_path)} amt=${amt(data.amount)} ` +
          `status=${status}` +
          (data.reason_code ? ` reason=${s(data.reason_code)}` : ''),
        tone: status === 'failed' ? 'alert' : 'ok',
      }
    }
    default:
      return { log: 'logs', text: event || 'event', tone: 'muted' }
  }
}

/** Event names each windowed list is written from (spec 60 §Web client). */
export const SECTION_EVENTS: Record<LogId, readonly string[]> = {
  pipeline: ['transaction_intent_event', 'fee_accrual_event', 'invoice_transaction_event', 'settlement_demand_event'],
  books: ['posting_entry_event', 'settlement_resolution_event'],
  accounts: ['value_transfer_event'],
  logs: [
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
  ],
}

export const LOG_TITLES: Record<LogId, string> = {
  pipeline: 'Pipeline',
  books: 'Books',
  accounts: 'Accounts',
  logs: 'Logs',
}

export const NO_ROW_SELECTED = '(no row selected)'
export const NO_EVENT_PAYLOAD = 'client notice: this line has no event payload'
