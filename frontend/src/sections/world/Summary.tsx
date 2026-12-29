import { fmtCount, fmtSpeed } from '../../format'
import { useSessionState } from '../../session/context'
import { commandsEnabled } from '../../session/session'
import type { Payload } from '../../types'
import { MalRow } from './MalRow'
import { AmountField, Block, CountAmountField, CountField, Field, Fields, NoSnapshot, TextField } from './fields'

/** Sum of one count field over the records that carry it. Null when there are
 *  records and none carries the field: the snapshot does not support the total. */
function sumCarried(records: Payload[], field: string): number | null {
  let total = 0
  let seen = records.length === 0
  for (const record of records) {
    const raw = record[field]
    const value = Number(raw)
    if (raw === null || raw === undefined || !Number.isFinite(value)) continue
    total += value
    seen = true
  }
  return seen ? total : null
}

/**
 * World / Summary (spec 60 §What each World sub-tab shows): simulation
 * context, the world totals the snapshot and the last `tick_committed`
 * support, and the `MAL` row. No selector.
 */
export function Summary() {
  const state = useSessionState()
  const snap = state.snapshot
  if (!snap) return <NoSnapshot />

  const vendors = Object.values(snap.vendors ?? {})
  const pops = Object.values(snap.pops ?? {})
  const products = vendors.flatMap((vendor) => Object.values(vendor.products ?? {}))
  const population = 'pops' in snap ? sumCarried(pops, 'pop_count') : null
  const onboarded = 'vendors' in snap ? sumCarried(products, 'onboarded_pop_count') : null
  const tick = state.lastTickSummary
  const live = commandsEnabled(state)

  return (
    <>
      <Block title="Simulation context">
        <Fields>
          <TextField label="tick" record={snap} field="tick_id" />
          <TextField label="date" record={snap} field="simulation_date" />
          <TextField label="start date" record={snap} field="scenario_start_date_resolved" />
          {/* Mode and speed are the session's, as in the run strip: they also
              follow control responses and live events between snapshots.
              While no stream is live the mode is the last one this client
              saw, and is labelled so (handoff 93 review follow-up 1: a stale
              `running` mode is not presented as live). */}
          {live ? (
            <Field label="mode">{state.runMode}</Field>
          ) : (
            <Field label="mode (last known, no live stream)" tone="muted">
              {state.runMode}
            </Field>
          )}
          <Field label="speed">{fmtSpeed(state.speed)}</Field>
          <TextField label="currency" record={snap} field="default_currency" />
          <TextField label="generation" record={snap} field="world_generation" />
        </Fields>
      </Block>

      <Block title="World totals">
        <Fields>
          {'vendors' in snap && <Field label="vendors">{fmtCount(vendors.length)}</Field>}
          {'pops' in snap && <Field label="pops">{fmtCount(pops.length)}</Field>}
          {population !== null && <Field label="population">{fmtCount(population)}</Field>}
          {onboarded !== null && <Field label="onboarded">{fmtCount(onboarded)}</Field>}
        </Fields>
      </Block>

      {tick !== null && (
        <Block title="Last committed tick">
          <Fields>
            <TextField label="tick" record={tick} field="tick_id" />
            <CountField label="onboard requested" record={tick} field="onboard_requested" />
            <CountField label="onboard accepted" record={tick} field="onboard_accepted" />
            <CountField label="onboard rejected" record={tick} field="onboard_rejected" />
            <CountField label="transact requested" record={tick} field="transact_requested" />
            <CountField label="transact succeeded" record={tick} field="transact_succeeded" />
            <CountField label="transact failed" record={tick} field="transact_failed" />
            <AmountField label="transact amount" record={tick} field="transact_amount" />
            <AmountField label="income" record={tick} field="income_amount" />
            <CountAmountField label="loaded" record={tick} count="loaded_count" amount="loaded_amount" />
            <CountAmountField label="withdrawn" record={tick} count="withdrawn_count" amount="withdrawn_amount" />
            <CountAmountField label="absorbed" record={tick} count="absorbed_txn_count" amount="absorbed_amount" />
            <CountAmountField
              label="spend authorized"
              record={tick}
              count="spend_authorized_count"
              amount="spend_authorized_amount"
            />
            <CountAmountField
              label="spend cleared"
              record={tick}
              count="spend_cleared_count"
              amount="spend_cleared_amount"
            />
            <CountAmountField
              label="return authorized"
              record={tick}
              count="return_authorized_count"
              amount="return_authorized_amount"
            />
            <CountAmountField
              label="return cleared"
              record={tick}
              count="return_cleared_count"
              amount="return_cleared_amount"
            />
          </Fields>
        </Block>
      )}

      {snap.mal && <MalRow mal={snap.mal} />}
    </>
  )
}
