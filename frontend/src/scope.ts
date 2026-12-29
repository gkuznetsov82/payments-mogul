// Scope selector helpers (spec 60 §Scope selectors). Every option is read
// from the current snapshot. No vendor, product or Pop id is fixed here.

import type { ProductSnap, Snapshot } from './types'

export interface Option {
  value: string
  label: string
}

/** Client-side selector tokens. They are not world ids. */
export const SCOPE_ALL = '__all__'
export const SCOPE_NONE = '__none__'

/**
 * The value a selector shows: the chosen one while it still exists among the
 * options, otherwise the default (spec 60: a selector whose current value
 * disappears from the snapshot moves to its default).
 */
export function resolveScope(chosen: string | undefined, options: readonly Option[], fallback: string | undefined): string {
  if (chosen !== undefined && options.some((o) => o.value === chosen)) return chosen
  if (fallback !== undefined && options.some((o) => o.value === fallback)) return fallback
  return options.length ? options[0].value : SCOPE_NONE
}

export function vendorIds(snap: Snapshot | null): string[] {
  return Object.keys(snap?.vendors ?? {}).sort()
}

export function popIds(snap: Snapshot | null): string[] {
  return Object.keys(snap?.pops ?? {}).sort()
}

export function malId(snap: Snapshot | null): string | null {
  const id = snap?.mal?.mal_id
  return typeof id === 'string' && id ? id : null
}

export function vendorLabel(snap: Snapshot | null, vendorId: string): string {
  const label = snap?.vendors?.[vendorId]?.vendor_label
  return typeof label === 'string' && label ? label : vendorId
}

export function popLabel(snap: Snapshot | null, popId: string): string {
  const label = snap?.pops?.[popId]?.pop_label
  return typeof label === 'string' && label ? label : popId
}

/** Every product id the snapshot's vendors carry, sorted. */
export function productIds(snap: Snapshot | null): string[] {
  const ids = new Set<string>()
  for (const vendor of Object.values(snap?.vendors ?? {})) {
    for (const id of Object.keys(vendor.products ?? {})) ids.add(id)
  }
  return [...ids].sort()
}

export interface ProductTarget {
  /** Selector value: `vendor_id` and `product_id` joined by a separator. */
  key: string
  vendorId: string
  productId: string
  label: string
  product: ProductSnap
}

const TARGET_SEPARATOR = '::'

/** Every `(vendor_id, product_id)` pair of the snapshot: the explicit target
 *  of a gate command (spec 51 §Agent controls). */
export function productTargets(snap: Snapshot | null): ProductTarget[] {
  const out: ProductTarget[] = []
  for (const vendorId of vendorIds(snap)) {
    const vendor = snap?.vendors?.[vendorId]
    for (const productId of Object.keys(vendor?.products ?? {}).sort()) {
      const product = vendor?.products?.[productId] ?? {}
      const productLabel = typeof product.product_label === 'string' && product.product_label ? product.product_label : productId
      out.push({
        key: `${vendorId}${TARGET_SEPARATOR}${productId}`,
        vendorId,
        productId,
        label: `${vendorLabel(snap, vendorId)} / ${productLabel}`,
        product,
      })
    }
  }
  return out
}

/** Vendors, then `MAL`, then Pops: every party the snapshot names. */
export function agentOptions(snap: Snapshot | null): Option[] {
  const out: Option[] = vendorIds(snap).map((id) => ({ value: id, label: id }))
  const mal = malId(snap)
  if (mal !== null) out.push({ value: mal, label: mal })
  for (const id of popIds(snap)) out.push({ value: id, label: id })
  return out
}

/** Counterparty options for `DisableTx` / `EnableTx`: one vendor or one Pop.
 *  `MAL` is never a counterparty (spec 60 §Scope selectors, World / Controls). */
export function counterpartyOptions(snap: Snapshot | null): Option[] {
  return [
    ...vendorIds(snap).map((id) => ({ value: id, label: `vendor · ${vendorLabel(snap, id)} (${id})` })),
    ...popIds(snap).map((id) => ({ value: id, label: `pop · ${popLabel(snap, id)} (${id})` })),
  ]
}
