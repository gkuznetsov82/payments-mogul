// Scope selector helpers (spec 60 §Scope selectors). Every option is read
// from the current snapshot. No vendor, product or Pop id is fixed here.

import type { Snapshot } from './types'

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

/**
 * What kind of party an id names in the snapshot, or null when it names none
 * (spec 60 §In-app links: id resolution uses the snapshot only). Own keys
 * only: an id that happens to be a property of every object names no party.
 */
export function partyKind(snap: Snapshot | null, id: string): 'vendor' | 'mal' | 'pop' | null {
  const own = (map: object | null | undefined) => map != null && Object.prototype.hasOwnProperty.call(map, id)
  if (own(snap?.vendors)) return 'vendor'
  if (malId(snap) === id) return 'mal'
  if (own(snap?.pops)) return 'pop'
  return null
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

/**
 * The vendor whose products carry `productId`, or null when none does; the
 * first in id order when several do. Own keys only, as for `partyKind`.
 */
export function productVendor(snap: Snapshot | null, productId: string): string | null {
  for (const vendorId of vendorIds(snap)) {
    const products = snap?.vendors?.[vendorId]?.products
    if (products != null && Object.prototype.hasOwnProperty.call(products, productId)) return vendorId
  }
  return null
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
 *  `MAL` is never a counterparty (spec 60 §World / Agents on the web client). */
export function counterpartyOptions(snap: Snapshot | null): Option[] {
  return [
    ...vendorIds(snap).map((id) => ({ value: id, label: `vendor · ${vendorLabel(snap, id)} (${id})` })),
    ...popIds(snap).map((id) => ({ value: id, label: `pop · ${popLabel(snap, id)} (${id})` })),
  ]
}
