import { LogSection } from '../components/LogSection'

/**
 * Pipeline (spec 60 View B): `transaction_intent_event`, `fee_accrual_event`,
 * `invoice_transaction_event` and `settlement_demand_event`, in stream order.
 * An intent line carries its `root_intent_id`, so an original intent and its
 * routed derivatives show the shared id. The selected line shows the full
 * payload.
 *
 * Handoff 94 (spec 60 §Web client filters and World layout, Pipeline; §In-app
 * links): the list is filtered by product, counterparty, kind, root kind,
 * message kind, category, status, root intent, tick range and text; a product
 * jump from World / Agents lands here with product set; party, product and
 * invoice ids of the detail pane are links.
 *
 * Handoff 103 (spec 60 §Open in Flows): the product of the selected line is
 * offered `Open in Flows` above the detail pane.
 */
export function Pipeline() {
  return <LogSection log="pipeline" label="Pipeline events" filterView="pipeline" focusTarget="pipeline" links flowProduct />
}
