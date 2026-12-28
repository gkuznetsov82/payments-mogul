import type { MalSnap } from '../../types'
import { AmountField, Block, CountAmountField, Field, Fields, TextField } from './fields'

/**
 * The `MAL` (Market At Large) row (spec 60 §View A additions, Stages 4–5):
 * shown apart from the vendor roster, with its absorbed spend and its sink
 * balance. It has no gates and no drill-down, so it renders no control.
 */
export function MalRow({ mal }: { mal: MalSnap }) {
  return (
    <Block title="Market At Large (MAL)">
      <Fields>
        <TextField label="label" record={mal} field="mal_label" />
        <TextField label="id" record={mal} field="mal_id" />
        <Field label="role">terminal sink, no gates</Field>
        <CountAmountField label="absorbed" record={mal} count="absorbed_txn_count" amount="absorbed_amount" />
        <CountAmountField
          label="absorbed this tick"
          record={mal}
          count="tick_absorbed_txn_count"
          amount="tick_absorbed_amount"
        />
        <AmountField label="sink balance" record={mal} field="container_balance" />
      </Fields>
    </Block>
  )
}
