// Building blocks of the World section: labelled `key value` fields.
//
// Each field component takes the snapshot record and a field name and renders
// nothing when the record does not carry that field, so a field is shown when
// present and omitted when absent (spec 60 §Web client, Sections; ADR-0009
// decision 11). Values are rendered as React text nodes only.

import { Fragment } from 'react'
import type { ReactNode } from 'react'
import { fmtAmount, fmtCount, fmtShare } from '../../format'
import { useSession, useSessionState } from '../../session/context'
import type { Tone } from '../../types'
import { carried, flagValue } from './record'
import type { Rec } from './record'

/** Amounts carry currency and `amount_scale_dp` (handoff 93 criterion 17). A
 *  bare number takes the world's default currency; a money object its own. */
function useFmtAmount(): (value: unknown) => string {
  const state = useSessionState()
  return (value) => fmtAmount(value, state.amountScaleDp, state.defaultCurrency)
}

export function NoSnapshot() {
  return <p className="tone-muted m-0">No snapshot has been received.</p>
}

export function Note({ children }: { children: ReactNode }) {
  return <p className="tone-muted m-0">{children}</p>
}

/** Holds one selector so it never grows wider than the block around it: the
 *  dropdown shrinks instead of running past the edge of a narrow column. An
 *  option label carries the world's own labels and ids, of any length. */
export function SelectSlot({ children }: { children: ReactNode }) {
  return <div className="max-w-full min-w-0 [&_select]:min-w-0">{children}</div>
}

interface BlockProps {
  /** Heading content: text, or text with a link or a button in it. */
  title: ReactNode
  /** Accessible name when it differs from the title. Needed when the title
   *  is not plain text. */
  label?: string
  /** Marks the block of the selected product and its gate panel. */
  selected?: boolean
  /** Placement classes of the caller's layout. */
  className?: string
  children: ReactNode
}

export function Block({ title, label, selected, className, children }: BlockProps) {
  const name = label ?? (typeof title === 'string' ? title : undefined)
  return (
    <section
      aria-label={name}
      className={`panel flex flex-col gap-1 p-2${selected ? ' border-accent' : ''}${className ? ` ${className}` : ''}`}
    >
      {/* An id of any length wraps inside its panel instead of running past it. */}
      <h3 className="m-0 font-bold [overflow-wrap:anywhere]">{title}</h3>
      {children}
    </section>
  )
}

/** The actions of a block, under its fields: `Open in Flows` for the agent
 *  or Pop the block shows (spec 60 §Open in Flows). */
export function BlockActions({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap items-center gap-x-4 gap-y-1">{children}</div>
}

export function Fields({ children }: { children: ReactNode }) {
  return <dl className="m-0 flex flex-wrap gap-x-4 gap-y-1 [overflow-wrap:anywhere]">{children}</dl>
}

interface FieldProps {
  label: string
  tone?: Tone
  children: ReactNode
}

/** One `key value` pair. Always rendered: the caller decides presence. */
export function Field({ label, tone, children }: FieldProps) {
  return (
    <div>
      <dt className="tone-muted inline">{label}</dt>{' '}
      <dd className={`m-0 inline ${tone ? `tone-${tone}` : ''}`}>{children}</dd>
    </div>
  )
}

interface RecordFieldProps {
  label: string
  record: Rec
  field: string
}

/** Identifier or other payload text, shown literally. */
export function TextField({ label, record, field }: RecordFieldProps) {
  if (!carried(record, field)) return null
  return <Field label={label}>{String(record?.[field])}</Field>
}

/** Counts render as integers (spec 60 §Numeric presentation rule). */
export function CountField({ label, record, field }: RecordFieldProps) {
  if (!carried(record, field)) return null
  return <Field label={label}>{fmtCount(record?.[field])}</Field>
}

export function AmountField({ label, record, field }: RecordFieldProps) {
  const amount = useFmtAmount()
  if (!carried(record, field)) return null
  return <Field label={label}>{amount(record?.[field])}</Field>
}

interface AmountLinkProps extends RecordFieldProps {
  /** Opens the Balances row of this stock. Null when the snapshot names no
   *  such row or product: the figure is then plain text. */
  onOpen: (() => void) | null
  /** Where the link leads, for its accessible name. */
  leadsTo: string
}

/**
 * An amount that is an in-app link to its row in Accounts / Balances (spec 60
 * §Container kinds, Links: a Pop's cash in hand, bank claim and instrument
 * balance). The visible text is the figure, unchanged; the accessible name
 * adds the field and where the link leads.
 */
export function AmountLinkField({ label, record, field, onOpen, leadsTo }: AmountLinkProps) {
  const amount = useFmtAmount()
  if (!carried(record, field)) return null
  const figure = amount(record?.[field])
  return (
    <Field label={label}>
      {onOpen === null ? (
        figure
      ) : (
        <button
          type="button"
          className="link"
          data-link-kind="balances"
          aria-label={`${label} ${figure}: ${leadsTo}`}
          onClick={onOpen}
        >
          {figure}
        </button>
      )}
    </Field>
  )
}

/** A share in `[0, 1]` as a percentage. */
export function ShareField({ label, record, field }: RecordFieldProps) {
  if (!carried(record, field)) return null
  return <Field label={label}>{fmtShare(record?.[field])}</Field>
}

interface CountAmountProps {
  label: string
  record: Rec
  count: string
  amount: string
}

/** A count and its amount side by side: `count / amount`. Each part is shown
 *  when the record carries it. */
export function CountAmountField({ label, record, count, amount }: CountAmountProps) {
  const fmt = useFmtAmount()
  const parts: string[] = []
  if (carried(record, count)) parts.push(fmtCount(record?.[count]))
  if (carried(record, amount)) parts.push(fmt(record?.[amount]))
  if (!parts.length) return null
  return <Field label={label}>{parts.join(' / ')}</Field>
}

interface FlagProps extends RecordFieldProps {
  on: string
  off: string
}

/** A boolean gate or status flag. */
export function FlagField({ label, record, field, on, off }: FlagProps) {
  const value = flagValue(record, field)
  if (value === null) return null
  return (
    <Field label={label} tone={value ? 'ok' : 'alert'}>
      {value ? on : off}
    </Field>
  )
}

/** `disabled_counterparties` of a product (spec 52 §Non-payment consequences):
 *  the parties whose gate is closed. A non-empty list is an alert. Each id is
 *  a party link (spec 60 §In-app links, World). */
export function DisabledCounterpartiesField({ record }: { record: Rec }) {
  const session = useSession()
  const value = record && 'disabled_counterparties' in record ? record.disabled_counterparties : undefined
  if (!Array.isArray(value)) return null
  const ids = value.map(String)
  // Keyed by the id and its order among equal ids, not by position: a tick
  // that adds a party sorting earlier must not rebuild the later links, or a
  // focused one drops keyboard focus to the page (spec 60 §In-app links).
  const seen = new Map<string, number>()
  const keys = ids.map((id) => {
    const nth = seen.get(id) ?? 0
    seen.set(id, nth + 1)
    return `${id}#${nth}`
  })
  return (
    <Field label="tx disabled for" tone={ids.length ? 'alert' : 'muted'}>
      {ids.length
        ? ids.map((id, index) => (
            <Fragment key={keys[index]}>
              {index > 0 && ', '}
              {/* A plain link button, not IdLink: the id keeps the alert tone. */}
              <button type="button" className="link tone-alert" data-link-kind="party" onClick={() => session.openParty(id)}>
                {id}
              </button>
            </Fragment>
          ))
        : 'none'}
    </Field>
  )
}
