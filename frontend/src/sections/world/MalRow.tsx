import { FlowLink } from '../../components/FlowLink'
import { IdLink } from '../../components/IdLink'
import type { MalSnap } from '../../types'
import { AmountField, Block, BlockActions, CountAmountField, Field, Fields, TextField } from './fields'

/**
 * The `MAL` (Market At Large) row (spec 60 §View A additions, Stages 4–5):
 * shown apart from the vendor roster, with its absorbed spend and its sink
 * balance. It has no gates, no product rows and no product jump. Its id is a
 * party link to its Agents row (spec 60 §In-app links, World). Where it is
 * the selected agent (World / Agents), `Open in Flows` opens Flows with `MAL`
 * as the focus (spec 60 §Open in Flows); the Summary row offers none.
 */
export function MalRow({ mal, flows }: { mal: MalSnap; flows?: boolean }) {
  // Label and id are world config (`world.mal`), so the heading is built from
  // the snapshot like a vendor's. The region name stays fixed and names no id.
  const id = typeof mal.mal_id === 'string' && mal.mal_id ? mal.mal_id : null
  const name = typeof mal.mal_label === 'string' && mal.mal_label ? mal.mal_label : id
  const title = name && id && name !== id ? `${name} (${id})` : (name ?? 'Market At Large')
  return (
    <Block title={title} label="Market At Large row">
      <Fields>
        <TextField label="label" record={mal} field="mal_label" />
        {id !== null && (
          <Field label="id">
            <IdLink id={id} kind="party" />
          </Field>
        )}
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
      {/* A `MAL` the snapshot gives no id has no node to open. */}
      {flows && id !== null && (
        <BlockActions>
          <FlowLink target={{ node: { kind: 'mal', id } }} />
        </BlockActions>
      )}
    </Block>
  )
}
