// Container kinds and the Balances rows a link opens (spec 60 §Gate actions
// and container kinds, handoff 96). Pure functions over the snapshot. The
// kind of a row is stated in words and comes from the snapshot alone: no
// vendor, product or Pop id is written here. `customer_funds_cash_container`
// is a container ref the spec names as a contract token, and
// `CustodianProduct` a product class of the config contract. This file is the
// only place of the client that names a container ref.

import { malId, productVendor } from './scope'
import type { ContainerRow, Snapshot } from './types'

export type ContainerKind =
  | 'cash_in_hand'
  | 'claim'
  | 'instrument_balance'
  | 'customer_funds_cash'
  | 'custodian_cash'
  | 'mal_sink'
  | 'sink'
  | 'cash'

/** The kind word of each kind, as the views show it. */
export const KIND_WORDS: Record<ContainerKind, string> = {
  cash_in_hand: 'Cash in hand',
  claim: 'Claim',
  instrument_balance: 'Instrument balance',
  customer_funds_cash: 'Customer-funds cash',
  custodian_cash: 'Custodian cash',
  mal_sink: 'MAL sink',
  sink: 'Sink',
  cash: 'Cash',
}

const CUSTOMER_FUNDS_CASH_REF = 'customer_funds_cash_container'
const CUSTODIAN_CLASS = 'CustodianProduct'

export interface ContainerDescription {
  kind: ContainerKind
  /** The kind word, e.g. `Cash in hand`. */
  word: string
  /**
   * The row's `product_id`: the custodian of a claim, the instrument of an
   * instrument balance. For cash in hand it is the Pop's own id (the built-in
   * container is carried as a product of that id); there is no custodian.
   */
  productId: string | null
  /** The vendor that owns that product, when the snapshot names one; the
   *  first in id order when several do. Null for cash in hand and the `MAL` sink. */
  vendorId: string | null
  /** The Pop or product that holds the stock: the holder of a claim or of an
   *  instrument balance, the Pop of cash in hand. Null for every other kind. */
  holderId: string | null
  /** The holder's reference of a claim. Null for every other kind. */
  claimRef: string | null
}

function text(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null
}

function own<T>(record: Record<string, T> | undefined | null, key: string): T | undefined {
  return record && Object.prototype.hasOwnProperty.call(record, key) ? record[key] : undefined
}

function isPop(snapshot: Snapshot | null, id: string | null): boolean {
  return id !== null && own(snapshot?.pops, id) !== undefined
}

/** The `product_class` of a product as its vendor's entry carries it. */
function productClass(snapshot: Snapshot | null, vendorId: string | null, productId: string | null): string | null {
  if (vendorId === null || productId === null) return null
  return text(own(own(snapshot?.vendors, vendorId)?.products, productId)?.product_class)
}

/** The holder a row names: `holder_id`, or `pop_id` on a row that carries no
 *  `holder_id` (spec 60 §In-app links, Accounts: either field names the holder). */
function holderOf(row: ContainerRow): string | null {
  return text(row.holder_id) ?? text(row.pop_id)
}

/**
 * The kind of one `containers[]` row, by the table of spec 60 §Container
 * kinds, read top to bottom; a field that is null or empty is absent.
 *
 * A row that carries a holder and no `claim_ref` is no line of that table: it
 * is the holder's balance on an instrument (the loader accepts a
 * `{ctx.holder}` container only as a custodian deposit container or an
 * instrument balance container), so it is named so. A `claim_ref` on a row
 * with no holder makes no claim: the row is one of the cash or sink kinds, and
 * the description carries no claim ref.
 *
 * When two vendors list the product, the vendor and the product class are
 * those of the first vendor in id order, the one a product link opens.
 */
export function describeContainer(row: ContainerRow, snapshot: Snapshot | null): ContainerDescription {
  const productId = text(row.product_id)
  const holder = holderOf(row)
  const claimRef = text(row.claim_ref)
  const vendorId = productId === null ? null : productVendor(snapshot, productId)
  const as = (kind: ContainerKind, over: Partial<ContainerDescription> = {}): ContainerDescription => ({
    kind,
    word: KIND_WORDS[kind],
    productId,
    vendorId,
    holderId: null,
    claimRef: null,
    ...over,
  })
  // Cash in hand: the product is a Pop. The holder is that Pop; there is no custodian.
  if (isPop(snapshot, productId)) return as('cash_in_hand', { holderId: productId, vendorId: null })
  if (holder !== null && claimRef !== null) return as('claim', { holderId: holder, claimRef })
  if (holder !== null) return as('instrument_balance', { holderId: holder })
  // From here on the row has no holder.
  if (text(row.container_ref) === CUSTOMER_FUNDS_CASH_REF) return as('customer_funds_cash')
  if (productClass(snapshot, vendorId, productId) === CUSTODIAN_CLASS && row.is_sink !== true) return as('custodian_cash')
  if (productId !== null && malId(snapshot) === productId) return as('mal_sink', { vendorId: null })
  if (row.is_sink === true) return as('sink')
  return as('cash')
}

/**
 * The statement a Balances row shows (spec 60): `Claim of <holder> ·
 * <claim_ref>, held at <custodian product>`, `Cash in hand of <Pop>`,
 * `Customer-funds cash of <product>`, `Custodian cash of <product>`. The
 * other kinds are their word followed by the product.
 */
export function containerStatement(d: ContainerDescription): string {
  const product = d.productId ?? '(no product)'
  switch (d.kind) {
    case 'cash_in_hand':
      return `${d.word} of ${d.holderId ?? product}`
    case 'claim':
      return `${d.word} of ${d.holderId ?? '?'} · ${d.claimRef ?? '?'}, held at ${product}`
    case 'instrument_balance':
      return `${d.word} of ${d.holderId ?? '?'}, held at ${product}`
    case 'mal_sink':
      return d.word
    default:
      return `${d.word} of ${product}`
  }
}

/** The short label of a stock on the Flows diagram: the same kind words. The
 *  node already names the product, so the product is left out. */
export function stockLabel(d: ContainerDescription): string {
  if (d.kind === 'claim') return `${d.word} of ${d.holderId ?? '?'} · ${d.claimRef ?? '?'}`
  if (d.kind === 'instrument_balance') return `${d.word} of ${d.holderId ?? '?'}`
  return d.word
}

// ---------------------------------------------------------------- rows a link opens

/** Identity of one Balances row inside the snapshot: product, container, holder, claim. */
export function rowKey(row: ContainerRow): string {
  return [text(row.product_id) ?? '', text(row.container_ref) ?? '', holderOf(row) ?? '', text(row.claim_ref) ?? ''].join('\u0000')
}

export interface BalancesTarget {
  /** Balances product scope. */
  productId: string
  /** Balances Pop scope, when the link names a Pop. */
  popId?: string
  /** The row to show, when exactly one row answers the link. */
  row?: string
}

function rows(snapshot: Snapshot | null): ContainerRow[] {
  const list = snapshot?.containers
  return Array.isArray(list) ? list.filter((row) => row !== null && typeof row === 'object') : []
}

function single(found: ContainerRow[]): string | undefined {
  return found.length === 1 ? rowKey(found[0]) : undefined
}

/**
 * Backing cash of a claim (spec 60): Balances on the same product, showing
 * the row of that product with no holder and `is_sink` not true. When several
 * such rows exist, Balances stays on the product and no one row is marked.
 */
export function backingCashTarget(snapshot: Snapshot | null, productId: string): BalancesTarget {
  const cash = rows(snapshot).filter((row) => row.product_id === productId && holderOf(row) === null && row.is_sink !== true)
  return { productId, row: single(cash) }
}

/** A Pop's cash in hand: Balances on that Pop's cash-in-hand row. Null when the snapshot carries no such row. */
export function popCashTarget(snapshot: Snapshot | null, popId: string): BalancesTarget | null {
  const cash = rows(snapshot).filter((row) => row.product_id === popId)
  return cash.length ? { productId: popId, row: single(cash) } : null
}

/** A Pop's bank claim: Balances on its custodian product with the Pop selector
 *  set to that Pop, showing its claim row when it has exactly one there. Null
 *  when the Pop names no custodian. */
export function popClaimTarget(snapshot: Snapshot | null, popId: string): BalancesTarget | null {
  const custodian = text(own(snapshot?.pops, popId)?.custodian_product_id)
  if (custodian === null) return null
  const claims = rows(snapshot).filter((row) => row.product_id === custodian && holderOf(row) === popId && text(row.claim_ref) !== null)
  return { productId: custodian, popId, row: single(claims) }
}

/** A Pop's balance on one instrument: Balances on that instrument with the
 *  Pop selector set to that Pop, showing its balance row (a row of that Pop
 *  with no `claim_ref`) when it has exactly one there. Null when the Pop has
 *  no balance row on that instrument. */
export function instrumentBalanceTarget(snapshot: Snapshot | null, popId: string, productId: string): BalancesTarget | null {
  const held = rows(snapshot).filter((row) => row.product_id === productId && holderOf(row) === popId && text(row.claim_ref) === null)
  // No balance row of that Pop on the instrument (an instrument with no
  // balance container): there is no row to open, as for cash in hand.
  return held.length ? { productId, popId, row: single(held) } : null
}
