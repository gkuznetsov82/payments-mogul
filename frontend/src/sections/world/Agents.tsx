import { ScopeSelect } from '../../components/ScopeSelect'
import { SCOPE_NONE, malId, vendorIds, vendorLabel } from '../../scope'
import type { Option } from '../../scope'
import { useSessionState } from '../../session/context'
import type { ProductSnap, VendorSnap } from '../../types'
import { MalRow } from './MalRow'
import {
  AmountField,
  Block,
  CountAmountField,
  CountField,
  DisabledCounterpartiesField,
  Fields,
  FlagField,
  NoSnapshot,
  Note,
  TextField,
} from './fields'
import { useScope } from '../../useScope'

/** One product with the View A fields the snapshot carries (spec 60 §View A
 *  and §View A additions by stage of ADR-0005). */
function ProductBlock({ productId, product }: { productId: string; product: ProductSnap }) {
  const label = typeof product.product_label === 'string' && product.product_label ? product.product_label : productId
  return (
    <Block title={`${label} (${productId})`} label={`Product ${productId}`}>
      <Fields>
        <TextField label="class" record={product} field="product_class" />
        <TextField label="profile" record={product} field="pipeline_profile_id" />
        <FlagField label="onboarding" record={product} field="accepting_onboard" on="open" off="closed" />
        <FlagField label="transacting" record={product} field="accepting_transact" on="open" off="closed" />
        <CountField label="onboarded" record={product} field="onboarded_pop_count" />
        <CountAmountField
          label="authorized"
          record={product}
          count="authorized_transact_count"
          amount="authorized_transact_amount"
        />
        <CountAmountField
          label="cleared"
          record={product}
          count="successful_transact_count"
          amount="successful_transact_amount"
        />
        <TextField label="pattern" record={product} field="message_pattern" />
        <CountAmountField
          label="open auth"
          record={product}
          count="open_authorization_count"
          amount="open_authorization_amount"
        />
        <CountAmountField
          label="open refund auth"
          record={product}
          count="open_refund_authorization_count"
          amount="open_refund_authorization_amount"
        />
        <TextField label="capture delay days" record={product} field="capture_delay_days" />
        <TextField label="capture rate" record={product} field="capture_rate" />
        <AmountField label="customer balance" record={product} field="customer_balance_amount" />
        <AmountField label="held" record={product} field="held_amount" />
        <TextField label="balance container" record={product} field="balance_container_ref" />
        <DisabledCounterpartiesField record={product} />
      </Fields>
    </Block>
  )
}

function VendorView({ vendorId, vendor }: { vendorId: string; vendor: VendorSnap }) {
  const label = typeof vendor.vendor_label === 'string' && vendor.vendor_label ? vendor.vendor_label : vendorId
  const productIds = Object.keys(vendor.products ?? {}).sort()
  return (
    <>
      <Block title={`${label} (${vendorId})`} label={`Vendor ${vendorId}`}>
        <Fields>
          <FlagField label="operational" record={vendor} field="operational" on="yes" off="no" />
          <TextField label="region" record={vendor} field="region_id" />
        </Fields>
      </Block>
      {productIds.length === 0 && <Note>(no products)</Note>}
      {productIds.map((productId) => (
        <ProductBlock key={productId} productId={productId} product={vendor.products?.[productId] ?? {}} />
      ))}
    </>
  )
}

/**
 * World / Agents (spec 60 §Scope selectors): one vendor, or `MAL`, chosen
 * from the snapshot. Default: the first vendor id in sort order. The other
 * vendors are never shown.
 */
export function Agents() {
  const state = useSessionState()
  const snap = state.snapshot
  const vendors = vendorIds(snap)
  const mal = malId(snap)

  const options: Option[] = vendors.map((id) => ({ value: id, label: `vendor · ${vendorLabel(snap, id)} (${id})` }))
  if (mal !== null) {
    const malLabel = snap?.mal?.mal_label
    options.push({ value: mal, label: `MAL · ${typeof malLabel === 'string' && malLabel ? malLabel : mal} (${mal})` })
  }
  if (!options.length) options.push({ value: SCOPE_NONE, label: '(none)' })
  const [selected, setSelected] = useScope('worldAgent', options, vendors[0])

  if (!snap) return <NoSnapshot />
  const vendor = vendors.includes(selected) ? snap.vendors?.[selected] : undefined
  return (
    <>
      <ScopeSelect label="Agent" value={selected} options={options} onChange={setSelected} />
      {mal !== null && selected === mal && snap.mal ? (
        <MalRow mal={snap.mal} />
      ) : vendor ? (
        <VendorView vendorId={selected} vendor={vendor} />
      ) : (
        <Note>No vendors in the snapshot.</Note>
      )}
    </>
  )
}
