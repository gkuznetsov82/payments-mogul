import { IdLink } from '../../components/IdLink'
import { ScopeSelect } from '../../components/ScopeSelect'
import { SCOPE_NONE, popIds, popLabel } from '../../scope'
import type { Option } from '../../scope'
import { useSessionState } from '../../session/context'
import type { Payload, PopSnap } from '../../types'
import { AmountField, Block, CountField, Field, Fields, NoSnapshot, Note, SelectSlot, ShareField, TextField } from './fields'
import { useScope } from '../../useScope'

function linkName(link: Payload): string {
  return `${String(link.vendor_id ?? '?')}/${String(link.product_id ?? '?')}`
}

function idOf(value: unknown): string | null {
  return typeof value === 'string' && value ? value : null
}

/**
 * `vendor/product` of an instrument link, a channel link or the custodian,
 * each id a link (spec 60 §In-app links, World): the vendor opens Agents on
 * that vendor, the product opens Agents with that product selected. A part
 * the snapshot does not name is shown as `?` and is not a link.
 */
function VendorProductLinks({ vendorId, productId }: { vendorId: string | null; productId: string | null }) {
  return (
    <>
      {vendorId !== null ? <IdLink id={vendorId} kind="party" /> : '?'}/
      {productId !== null ? <IdLink id={productId} kind="product" /> : '?'}
    </>
  )
}

function PopView({ popId, pop }: { popId: string; pop: PopSnap }) {
  // A link whose target the world does not know is not an instrument held.
  const links = (Array.isArray(pop.product_links) ? pop.product_links : []).filter((link) => link.known !== false)
  const channelLinks = Array.isArray(pop.channel_links) ? (pop.channel_links as Payload[]) : null
  const label = typeof pop.pop_label === 'string' && pop.pop_label ? pop.pop_label : popId
  // ADR-0008: where the bank claim is held, when the Pop binds a custodian.
  const custodianProduct = idOf(pop.custodian_product_id)
  const custodianVendor = idOf(pop.custodian_vendor_id)
  return (
    <>
      <Block
        title={
          <>
            {label} (<IdLink id={popId} kind="party" />)
          </>
        }
        label={`Pop ${popId}`}
      >
        <Fields>
          <CountField label="count" record={pop} field="pop_count" />
          <AmountField label="own funds" record={pop} field="own_funds" />
          {/* ADR-0008: cash-in-hand and the claim at the custodian. */}
          <AmountField label="cash in hand" record={pop} field="cash_in_hand" />
          <AmountField label="bank claim" record={pop} field="bank_claim" />
          {custodianProduct !== null && (
            <Field label="custodian">
              {custodianVendor === null ? (
                <IdLink id={custodianProduct} kind="product" />
              ) : (
                <VendorProductLinks vendorId={custodianVendor} productId={custodianProduct} />
              )}
            </Field>
          )}
          <AmountField label="daily income" record={pop} field="daily_income" />
          <AmountField label="wallet funds" record={pop} field="wallet_funds_total" />
          <ShareField label="MAL wallet share" record={pop} field="mal_wallet_share" />
        </Fields>
      </Block>

      <Block title="Instrument links">
        {links.length === 0 && <Note>(no instrument links)</Note>}
        {links.map((link, index) => (
          <section key={`${linkName(link)}#${index}`} aria-label={`Link ${linkName(link)}`}>
            <div className="font-bold">
              → <VendorProductLinks vendorId={idOf(link.vendor_id)} productId={idOf(link.product_id)} />
            </div>
            <Fields>
              <CountField label="onboarded" record={link} field="onboarded_count" />
              <CountField label="active" record={link} field="active_count" />
              <CountField label="dormant" record={link} field="dormant_count" />
              <AmountField label="balance" record={link} field="instrument_balance" />
              <AmountField label="available" record={link} field="available_balance" />
              <AmountField label="held" record={link} field="held_amount" />
              <ShareField label="wallet share" record={link} field="wallet_share" />
              <TextField label="loads/month" record={link} field="loads_per_month" />
              <TextField label="withdraws/month" record={link} field="withdraws_per_month" />
              <TextField label="daily attrition" record={link} field="daily_attrition" />
              <AmountField label="load target" record={link} field="load_target_amount" />
            </Fields>
          </section>
        ))}
      </Block>

      {channelLinks !== null && (
        <Block title="Channel links">
          {channelLinks.length === 0 && <Note>(no channel links)</Note>}
          {channelLinks.map((link, index) => (
            <section key={`${linkName(link)}#${index}`} aria-label={`Channel ${linkName(link)}`}>
              <div className="font-bold">
                → <VendorProductLinks vendorId={idOf(link.vendor_id)} productId={idOf(link.product_id)} />
              </div>
              <Fields>
                <ShareField label="spend share" record={link} field="spend_share" />
              </Fields>
            </section>
          ))}
        </Block>
      )}
    </>
  )
}

/**
 * World / Pops (spec 60 §Scope selectors): one Pop chosen from the snapshot,
 * default the first Pop id in sort order, with its funds, share of wallet and
 * instrument links. The Pop id and the vendor and product of every instrument
 * link, channel link and custodian are in-app links (spec 60 §In-app links).
 */
export function Pops() {
  const state = useSessionState()
  const snap = state.snapshot
  const ids = popIds(snap)
  const options: Option[] = ids.map((id) => ({ value: id, label: `${popLabel(snap, id)} (${id})` }))
  if (!options.length) options.push({ value: SCOPE_NONE, label: '(none)' })
  const [selected, setSelected] = useScope('worldPop', options, ids[0])

  if (!snap) return <NoSnapshot />
  const pop = ids.includes(selected) ? snap.pops?.[selected] : undefined
  return (
    <>
      <SelectSlot>
        <ScopeSelect label="Pop" value={selected} options={options} onChange={setSelected} />
      </SelectSlot>
      {pop ? <PopView popId={selected} pop={pop} /> : <Note>No Pops in the snapshot.</Note>}
    </>
  )
}
