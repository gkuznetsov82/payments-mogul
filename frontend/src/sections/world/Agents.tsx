import { Fragment, useEffect, useId } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { FlowLink } from '../../components/FlowLink'
import { IdLink } from '../../components/IdLink'
import { ScopeSelect } from '../../components/ScopeSelect'
import { SCOPE_NONE, counterpartyOptions, malId, vendorIds, vendorLabel } from '../../scope'
import type { Option } from '../../scope'
import { useSession, useSessionState } from '../../session/context'
import { commandsEnabled } from '../../session/session'
import type { GateCommand } from '../../session/session'
import type { ProductSnap, VendorSnap } from '../../types'
import { MalRow } from './MalRow'
import {
  AmountField,
  Block,
  BlockActions,
  CountAmountField,
  CountField,
  DisabledCounterpartiesField,
  Field,
  Fields,
  FlagField,
  NoSnapshot,
  Note,
  SelectSlot,
  TextField,
} from './fields'
import { flagValue } from './record'
import { useScope } from '../../useScope'

// Spec 60 §Gate actions: the two product-wide gates. Each has one flag of the
// product snapshot and a pair of commands; every label names its scope.
const PRODUCT_GATES: readonly {
  flag: string
  noun: string
  open: { type: GateCommand; label: string }
  close: { type: GateCommand; label: string }
}[] = [
  {
    flag: 'accepting_onboard',
    noun: 'onboarding',
    open: { type: 'OpenOnboarding', label: 'Open onboarding for everyone' },
    close: { type: 'CloseOnboarding', label: 'Close onboarding for everyone' },
  },
  {
    flag: 'accepting_transact',
    noun: 'transacting',
    open: { type: 'OpenTransacting', label: 'Open transacting for everyone' },
    close: { type: 'CloseTransacting', label: 'Close transacting for everyone' },
  },
]

const EVERYONE_HEADING = 'This product, every counterparty'
const ONE_PARTY_HEADING = 'This product, one counterparty'

// Spec 60 §World / Agents on the web client: beside the product list on a
// wide page, under the selected product on a narrow one. The slot spans every
// row of the second column and stays in view while the list scrolls.
const SIDE_SLOT = 'flex flex-col gap-2 lg:sticky lg:top-1 lg:col-start-2 lg:row-start-1 lg:-row-end-1 lg:self-start'

function productLabel(productId: string, product: ProductSnap): string {
  return typeof product.product_label === 'string' && product.product_label ? product.product_label : productId
}

/** The acknowledgement of the last gate command, when there is one. */
function LastAck() {
  const ack = useSessionState().lastAck
  if (!ack) return null
  return (
    <p role="status" aria-label="Last command acknowledgement" className="m-0">
      {ack}
    </p>
  )
}

interface ProductProps {
  vendorId: string
  productId: string
  product: ProductSnap
}

/** One product with the View A fields the snapshot carries (spec 60 §View A
 *  and §View A additions by stage of ADR-0005). Its heading selects it as the
 *  gate target. */
function ProductBlock({ productId, product, selected }: Omit<ProductProps, 'vendorId'> & { selected: boolean }) {
  const session = useSession()
  return (
    <Block
      label={`Product ${productId}`}
      selected={selected}
      className="lg:col-start-1"
      title={
        // The label and id are the world's own, of any length: the heading wraps
        // instead of running past a narrow column.
        <button
          type="button"
          className="btn max-w-full text-left whitespace-normal [overflow-wrap:anywhere]"
          aria-pressed={selected}
          onClick={() => session.selectWorldProduct(productId)}
        >
          {productLabel(productId, product)} ({productId})
        </button>
      }
    >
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

interface GateButtonProps {
  label: string
  /** The action is the current state, no stream is live, or no counterparty is selected. */
  blocked: boolean
  /** Ids of the texts that say why, when the reason is on the page. */
  describedBy?: string
  onPress: () => void
}

/**
 * One gate command. A blocked button is `aria-disabled`, not `disabled`: its
 * label stays readable, and a button whose action becomes the current state
 * under the keyboard keeps focus instead of dropping it to the page. A press
 * on a blocked button does nothing. The label may carry a counterparty id of
 * any length, so it wraps.
 */
function GateButton({ label, blocked, describedBy, onPress }: GateButtonProps) {
  return (
    <button
      type="button"
      className="btn max-w-full text-left whitespace-normal [overflow-wrap:anywhere]"
      aria-disabled={blocked || undefined}
      aria-describedby={describedBy}
      onClick={() => {
        if (!blocked) onPress()
      }}
    >
      {label}
    </button>
  )
}

/** One of the two gate groups: a bordered group named by its heading, so a
 *  product-wide gate and a counterparty gate never read as one row of buttons. */
function GateGroup({ heading, children }: { heading: string; children: ReactNode }) {
  const id = useId()
  return (
    <div role="group" aria-labelledby={id} className="border-border flex flex-col gap-2 border p-2">
      <h4 id={id} className="m-0 font-bold">
        {heading}
      </h4>
      {children}
    </div>
  )
}

/**
 * The selected counterparty and the state of its gate at this product (spec 60
 * §Gate actions): `allowed` or `disabled`, from `disabled_counterparties`. The
 * id is a party link, as every vendor or Pop id shown on Agents is (spec 60
 * §In-app links, World). When the snapshot does not carry the list, the
 * counterparty is named and no state is stated.
 */
function CounterpartyState({ id, disabled }: { id: string; disabled: boolean | null }) {
  if (disabled === null) {
    return (
      <Fields>
        <Field label="counterparty">
          <IdLink id={id} kind="party" />
        </Field>
      </Fields>
    )
  }
  return (
    <Fields>
      <div>
        <dt className="tone-muted inline">
          transactions with <IdLink id={id} kind="party" />
        </dt>{' '}
        <dd className={`m-0 inline tone-${disabled ? 'alert' : 'ok'}`}>{disabled ? 'disabled' : 'allowed'}</dd>
      </div>
    </Fields>
  )
}

/**
 * The gate panel of the selected product (spec 60 §Gate actions; §World /
 * Agents on the web client; spec 51 §Agent controls). The target is the
 * product the operator selected, never a default. Two groups: the gates that
 * hit every counterparty of the product, and the gate of one counterparty, a
 * vendor or a Pop, which starts unselected; `MAL` is never offered. The
 * current state is read from the snapshot, and the action that matches it is
 * the blocked one. A command only changes control state, at a tick boundary.
 * The three jumps open the other views of this product (spec 60 §In-app
 * links); `Open in Flows` follows them in the same row and opens Flows with
 * this product as the focus (spec 60 §Open in Flows).
 */
function GatePanel({ vendorId, productId, product }: ProductProps) {
  const session = useSession()
  const state = useSessionState()
  const noStreamNote = useId()
  const needPartyNote = useId()
  const partyOptions: Option[] = [
    { value: SCOPE_NONE, label: '(select a counterparty)' },
    ...counterpartyOptions(state.snapshot),
  ]
  const [party] = useScope('worldCounterparty', partyOptions, SCOPE_NONE)
  const counterpartyId = party === SCOPE_NONE ? null : party
  // Spec 60 §Web client, Shell: gate commands are disabled while no stream is live.
  const live = commandsEnabled(state)
  const why = live ? undefined : noStreamNote

  // The state of the selected counterparty, from `disabled_counterparties`.
  // Null when no counterparty is selected or the snapshot does not carry the list.
  const closedFor = Array.isArray(product.disabled_counterparties) ? product.disabled_counterparties.map(String) : null
  const partyDisabled = counterpartyId !== null && closedFor !== null ? closedFor.includes(counterpartyId) : null
  const partyName = counterpartyId ?? 'one counterparty'
  // The two counterparty buttons point at every reason on the page that
  // blocks them: no live stream, and no counterparty selected.
  const partyWhy = [why, counterpartyId === null ? needPartyNote : undefined].filter(Boolean).join(' ') || undefined

  return (
    <Block title={`Gates · ${productLabel(productId, product)} (${productId})`} label={`Gate panel ${productId}`} selected>
      {!live && (
        <p id={noStreamNote} className="tone-muted m-0">
          No live stream: gate commands are disabled. Reconnect first.
        </p>
      )}

      <GateGroup heading={EVERYONE_HEADING}>
        {PRODUCT_GATES.map((gate) => {
          // Null when the snapshot does not carry the flag: the state is not
          // stated and neither button is blocked by it.
          const open = flagValue(product, gate.flag)
          return (
            <div key={gate.flag} className="flex flex-wrap items-center gap-2">
              <Fields>
                <FlagField label={gate.noun} record={product} field={gate.flag} on="open" off="closed" />
              </Fields>
              <GateButton
                label={gate.open.label}
                blocked={!live || open === true}
                describedBy={why}
                onPress={() => void session.command(gate.open.type, vendorId, productId)}
              />
              <GateButton
                label={gate.close.label}
                blocked={!live || open === false}
                describedBy={why}
                onPress={() => void session.command(gate.close.type, vendorId, productId)}
              />
            </div>
          )
        })}
      </GateGroup>

      <GateGroup heading={ONE_PARTY_HEADING}>
        <SelectSlot>
          <ScopeSelect
            label="Counterparty"
            value={party}
            options={partyOptions}
            onChange={(next) => session.setScope('worldCounterparty', next === SCOPE_NONE ? undefined : next)}
          />
        </SelectSlot>
        {counterpartyId === null ? (
          <p id={needPartyNote} className="tone-muted m-0">
            Select a counterparty
          </p>
        ) : (
          <CounterpartyState id={counterpartyId} disabled={partyDisabled} />
        )}
        <div className="flex flex-wrap items-center gap-2">
          <GateButton
            label={`Disable transactions with ${partyName}`}
            blocked={!live || counterpartyId === null || partyDisabled === true}
            describedBy={partyWhy}
            onPress={() => {
              if (counterpartyId !== null) void session.command('DisableTx', vendorId, productId, counterpartyId)
            }}
          />
          <GateButton
            label={`Enable transactions with ${partyName}`}
            blocked={!live || counterpartyId === null || partyDisabled === false}
            describedBy={partyWhy}
            onPress={() => {
              if (counterpartyId !== null) void session.command('EnableTx', vendorId, productId, counterpartyId)
            }}
          />
        </div>
        <Fields>
          <DisabledCounterpartiesField record={product} />
        </Fields>
      </GateGroup>

      <Note>Commands apply at a tick boundary.</Note>
      <LastAck />

      {/* Client-local navigation: available with or without a stream. */}
      <div role="group" aria-label="Open this product in" className="flex flex-wrap items-center gap-2">
        <span className="tone-muted">Open in</span>
        <button type="button" className="btn" onClick={() => session.openPipelineForProduct(productId)}>
          Pipeline
        </button>
        <button type="button" className="btn" onClick={() => session.openBooksLedgers(productId)}>
          Books / Ledgers
        </button>
        <button type="button" className="btn" onClick={() => session.openAccountsBalances(productId)}>
          Accounts / Balances
        </button>
        <FlowLink target={{ product: productId }} look="button" />
      </div>
    </Block>
  )
}

interface VendorProps {
  vendorId: string
  vendor: VendorSnap
  /** The selected product of this vendor, or null. */
  productId: string | null
}

function VendorView({ vendorId, vendor, productId }: VendorProps) {
  const label = typeof vendor.vendor_label === 'string' && vendor.vendor_label ? vendor.vendor_label : vendorId
  const productIds = Object.keys(vendor.products ?? {}).sort()
  // One row per product, then a row that takes what a taller panel needs, so
  // the panel never stretches the product rows.
  const rows = { '--product-rows': productIds.length } as CSSProperties
  return (
    <>
      <Block
        title={
          <>
            {label} (<IdLink id={vendorId} kind="party" />)
          </>
        }
        label={`Vendor ${vendorId}`}
      >
        <Fields>
          <FlagField label="operational" record={vendor} field="operational" on="yes" off="no" />
          <TextField label="region" record={vendor} field="region_id" />
        </Fields>
        <BlockActions>
          <FlowLink target={{ node: { kind: 'vendor', id: vendorId } }} />
        </BlockActions>
      </Block>
      {productIds.length === 0 ? (
        <Note>(no products)</Note>
      ) : (
        <div
          className="grid grid-cols-1 items-start gap-2 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] lg:[grid-template-rows:repeat(var(--product-rows),auto)_1fr]"
          style={rows}
        >
          {productId === null && (
            <div className={SIDE_SLOT}>
              <Note>Select a product to open its gates.</Note>
              <LastAck />
            </div>
          )}
          {productIds.map((id) => {
            const product = vendor.products?.[id] ?? {}
            return (
              <Fragment key={id}>
                <ProductBlock productId={id} product={product} selected={id === productId} />
                {/* Right after its product in the document, so Tab goes from
                    the product heading to its gates at every width. */}
                {id === productId && (
                  <div className={SIDE_SLOT}>
                    <GatePanel vendorId={vendorId} productId={id} product={product} />
                  </div>
                )}
              </Fragment>
            )
          })}
        </div>
      )}
    </>
  )
}

/**
 * World / Agents (spec 60 §Scope selectors; §World / Agents on the web
 * client): one vendor, or `MAL`, chosen from the snapshot. Default: the first
 * vendor id in sort order. The other vendors are never shown. A product row
 * of the vendor is selectable and opens its gate panel; no product is
 * selected until the operator, or a product link, selects one. `MAL` has no
 * product rows and no gate panel. The selected vendor, the selected product
 * and `MAL` when it is selected each offer `Open in Flows` (spec 60 §Open in
 * Flows).
 */
export function Agents() {
  const session = useSession()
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
  const [selected] = useScope('worldAgent', options, vendors[0])

  const vendor = snap && vendors.includes(selected) ? snap.vendors?.[selected] : undefined
  // The stored product counts only while it is a product of the shown vendor.
  const stored = state.ui.scope.worldProduct
  const productId =
    stored !== undefined && vendor?.products && Object.prototype.hasOwnProperty.call(vendor.products, stored) ? stored : null
  // A stored product the shown vendor does not have is dropped, with the
  // counterparty: the vendor changed or the product left the snapshot, and a
  // gate target is never re-selected without the operator.
  const stale = snap !== null && stored !== undefined && productId === null
  useEffect(() => {
    if (stale) session.selectWorldProduct(null)
  }, [stale, session])

  if (!snap) return <NoSnapshot />
  return (
    <>
      {/* Changing the vendor clears the product and the counterparty. */}
      <SelectSlot>
        <ScopeSelect label="Agent" value={selected} options={options} onChange={(id) => session.setWorldAgent(id)} />
      </SelectSlot>
      {mal !== null && selected === mal && snap.mal ? (
        <MalRow mal={snap.mal} flows />
      ) : vendor ? (
        <VendorView vendorId={selected} vendor={vendor} productId={productId} />
      ) : (
        <Note>No vendors in the snapshot.</Note>
      )}
    </>
  )
}
