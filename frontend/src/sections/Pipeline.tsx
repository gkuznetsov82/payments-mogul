import { LogSection } from '../components/LogSection'

/**
 * Pipeline (spec 60 View B): `transaction_intent_event`, `fee_accrual_event`,
 * `invoice_transaction_event` and `settlement_demand_event`, in stream order.
 * An intent line carries its `root_intent_id`, so an original intent and its
 * routed derivatives show the shared id. The selected line shows the full
 * payload.
 */
export function Pipeline() {
  return <LogSection log="pipeline" label="Pipeline events" />
}
