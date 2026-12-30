// Handoff 96 criteria 5, 6, 7 and 9, the pure part: the kind of a container
// row and the Balances rows a link opens (spec 60 §Gate actions and container
// kinds, Container kinds: the table, the four sentences and the Links list;
// handoff 96 §Money).
//
// The world below is invented: it has the rows the default world has (a Pop's
// cash, a bank's cash and deposit rows, an issuer's customer-funds cash and
// balance rows, sinks, the `MAL` sink) under other ids. Client code holds no
// id of its own.

import { describe, expect, it } from 'vitest'
import {
  KIND_WORDS,
  backingCashTarget,
  containerStatement,
  describeContainer,
  instrumentBalanceTarget,
  popCashTarget,
  popClaimTarget,
  rowKey,
  stockLabel,
} from './containers'
import type { ContainerDescription, ContainerKind } from './containers'
import type { ContainerRow, Snapshot } from './types'

// ---------------------------------------------------------------- fixture

const CASH_REF = 'customer_funds_cash_container'

/** One row as the server sends it: every field present, absent ones null. */
function row(productId: string | null, containerRef: string, extra: Partial<ContainerRow> = {}): ContainerRow {
  return {
    agent_id: null,
    product_id: productId as string,
    container_ref: containerRef,
    pop_id: null,
    holder_id: null,
    claim_ref: null,
    path: `[Container][${productId}][${containerRef}]`,
    currency: 'USD',
    is_sink: false,
    current_balance: 100,
    ...extra,
  }
}

const ROWS = {
  malSink: row('MAL_X', 'mal_sink_container', { is_sink: true }),
  popCash: row('pop_a', 'pop_cash'),
  popCashB: row('pop_b', 'pop_cash'),
  railSink: row('p_rail', 'rail_settlement_container', { is_sink: true }),
  issuerCash: row('p_card', CASH_REF),
  balanceA: row('p_card', 'customer_funds_container', { pop_id: 'pop_a', holder_id: 'pop_a' }),
  balanceB: row('p_card', 'customer_funds_container', { pop_id: 'pop_b', holder_id: 'pop_b' }),
  bankCash: row('p_bank', 'custodian_cash_container'),
  claimPop: row('p_bank', 'deposit_container', { pop_id: 'pop_a', holder_id: 'pop_a', claim_ref: 'own_funds' }),
  claimFees: row('p_bank', 'deposit_container', { holder_id: 'p_card', claim_ref: 'fees' }),
  claimSettlement: row('p_bank', 'deposit_container', { holder_id: 'p_card', claim_ref: 'settlement' }),
  vault: row('p_scheme', 'scheme_vault'),
}

function world(overrides: Partial<Snapshot> = {}): Snapshot {
  return {
    vendors: {
      v_bank: { vendor_id: 'v_bank', products: { p_bank: { product_id: 'p_bank', product_class: 'CustodianProduct' } } },
      v_issuer: { vendor_id: 'v_issuer', products: { p_card: { product_id: 'p_card', product_class: 'RetailPayment-Card-Prepaid' } } },
      v_rail: { vendor_id: 'v_rail', products: { p_rail: { product_id: 'p_rail', product_class: 'SinkProduct' } } },
      v_scheme: { vendor_id: 'v_scheme', products: { p_scheme: { product_id: 'p_scheme', product_class: 'GenericProduct' } } },
    },
    pops: {
      pop_a: { pop_id: 'pop_a', custodian_product_id: 'p_bank', custodian_vendor_id: 'v_bank' },
      pop_b: { pop_id: 'pop_b', custodian_product_id: null, custodian_vendor_id: null },
    },
    mal: { mal_id: 'MAL_X' },
    containers: Object.values(ROWS),
    ...overrides,
  }
}

const describe_ = (r: ContainerRow, snapshot: Snapshot | null = world()) => describeContainer(r, snapshot)
const kindOf = (r: ContainerRow, snapshot: Snapshot | null = world()) => describe_(r, snapshot).kind

/** A map with one own key, whatever the key: `__proto__` included. */
function keyed<T>(key: string, value: T): Record<string, T> {
  const out: Record<string, T> = {}
  Object.defineProperty(out, key, { value, enumerable: true, configurable: true, writable: true })
  return out
}

// ---------------------------------------------------------------- the table

describe('describeContainer: the table of spec 60 §Container kinds', () => {
  it('states one kind for every row of a world shaped like the default one', () => {
    const kinds = Object.fromEntries(Object.entries(ROWS).map(([name, r]) => [name, kindOf(r)]))
    expect(kinds).toEqual({
      malSink: 'mal_sink',
      popCash: 'cash_in_hand',
      popCashB: 'cash_in_hand',
      railSink: 'sink',
      issuerCash: 'customer_funds_cash',
      balanceA: 'instrument_balance',
      balanceB: 'instrument_balance',
      bankCash: 'custodian_cash',
      claimPop: 'claim',
      claimFees: 'claim',
      claimSettlement: 'claim',
      vault: 'cash',
    })
  })

  it('the kind words are those of the table, and the description carries the word of its kind', () => {
    expect(KIND_WORDS).toEqual({
      cash_in_hand: 'Cash in hand',
      claim: 'Claim',
      instrument_balance: 'Instrument balance',
      customer_funds_cash: 'Customer-funds cash',
      custodian_cash: 'Custodian cash',
      mal_sink: 'MAL sink',
      sink: 'Sink',
      cash: 'Cash',
    })
    for (const r of Object.values(ROWS)) {
      const d = describe_(r)
      expect(d.word).toBe(KIND_WORDS[d.kind])
    }
  })

  it('Cash in hand: product_id equals a Pop id; the holder is that Pop, there is no custodian and no vendor', () => {
    expect(describe_(ROWS.popCash)).toEqual({
      kind: 'cash_in_hand',
      word: 'Cash in hand',
      productId: 'pop_a',
      vendorId: null,
      holderId: 'pop_a',
      claimRef: null,
    })
    // The container ref does not decide: any row of a Pop's own product is its cash.
    expect(kindOf(row('pop_b', 'some_other_ref'))).toBe('cash_in_hand')
    // The same ref on a product that is no Pop is not cash in hand.
    expect(kindOf(row('p_scheme', 'pop_cash'))).toBe('cash')
  })

  it('Claim: holder_id and claim_ref; the custodian is the row product, with the vendor that owns it', () => {
    expect(describe_(ROWS.claimPop)).toEqual({
      kind: 'claim',
      word: 'Claim',
      productId: 'p_bank',
      vendorId: 'v_bank',
      holderId: 'pop_a',
      claimRef: 'own_funds',
    })
    // An issuer claim: the holder is an instrument product, `pop_id` is null.
    expect(describe_(ROWS.claimFees)).toMatchObject({ kind: 'claim', productId: 'p_bank', vendorId: 'v_bank', holderId: 'p_card', claimRef: 'fees' })
    expect(describe_(ROWS.claimSettlement)).toMatchObject({ kind: 'claim', holderId: 'p_card', claimRef: 'settlement' })
  })

  it('Claim: the vendor is null when the snapshot lists the custodian product under no vendor', () => {
    const d = describe_(row('p_unlisted', 'deposit_container', { holder_id: 'pop_a', claim_ref: 'own_funds' }))
    expect(d).toEqual({ kind: 'claim', word: 'Claim', productId: 'p_unlisted', vendorId: null, holderId: 'pop_a', claimRef: 'own_funds' })
  })

  it('Claim: a row is a claim on any product class, a custodian or not', () => {
    expect(kindOf(row('p_scheme', 'deposit_container', { holder_id: 'p_card', claim_ref: 'fees' }))).toBe('claim')
    expect(kindOf(row('p_rail', 'deposit_container', { holder_id: 'p_card', claim_ref: 'fees', is_sink: true }))).toBe('claim')
  })

  it('Customer-funds cash: that container ref and no holder', () => {
    expect(describe_(ROWS.issuerCash)).toEqual({
      kind: 'customer_funds_cash',
      word: 'Customer-funds cash',
      productId: 'p_card',
      vendorId: 'v_issuer',
      holderId: null,
      claimRef: null,
    })
    // The ref with a holder is the holder's row, not customer-funds cash.
    expect(kindOf(row('p_card', CASH_REF, { holder_id: 'pop_a' }))).toBe('instrument_balance')
    expect(kindOf(row('p_card', CASH_REF, { holder_id: 'pop_a', claim_ref: 'own_funds' }))).toBe('claim')
    // Another ref on the same product is not customer-funds cash.
    expect(kindOf(row('p_card', 'own_funds'))).toBe('cash')
  })

  it('Custodian cash: a CustodianProduct row with no holder that is not a sink', () => {
    expect(describe_(ROWS.bankCash)).toEqual({
      kind: 'custodian_cash',
      word: 'Custodian cash',
      productId: 'p_bank',
      vendorId: 'v_bank',
      holderId: null,
      claimRef: null,
    })
    // The class decides, not the container ref.
    expect(kindOf(row('p_bank', 'any_ref'))).toBe('custodian_cash')
    expect(kindOf(row('p_scheme', 'custodian_cash_container'))).toBe('cash')
    // `is_sink` absent counts as not a sink.
    const noFlag = row('p_bank', 'custodian_cash_container')
    delete noFlag.is_sink
    expect(kindOf(noFlag)).toBe('custodian_cash')
  })

  it('a CustodianProduct row with no holder that IS a sink is Sink', () => {
    expect(describe_(row('p_bank', 'custodian_cash_container', { is_sink: true }))).toMatchObject({
      kind: 'sink',
      productId: 'p_bank',
      vendorId: 'v_bank',
    })
  })

  it('MAL sink: product_id equals mal_id; it has no vendor', () => {
    expect(describe_(ROWS.malSink)).toEqual({
      kind: 'mal_sink',
      word: 'MAL sink',
      productId: 'MAL_X',
      vendorId: null,
      holderId: null,
      claimRef: null,
    })
    // The id decides, not `is_sink` and not the container ref.
    expect(kindOf(row('MAL_X', 'any_ref', { is_sink: false }))).toBe('mal_sink')
    // Another world names its `MAL` otherwise: the id comes from the snapshot.
    expect(kindOf(ROWS.malSink, world({ mal: { mal_id: 'MAL_OTHER' } }))).toBe('sink')
    expect(kindOf(row('MAL_OTHER', 'mal_sink_container', { is_sink: true }), world({ mal: { mal_id: 'MAL_OTHER' } }))).toBe('mal_sink')
  })

  it('Sink: is_sink true and the row is not the MAL sink', () => {
    expect(describe_(ROWS.railSink)).toEqual({ kind: 'sink', word: 'Sink', productId: 'p_rail', vendorId: 'v_rail', holderId: null, claimRef: null })
    // Only the boolean true is a sink.
    expect(kindOf(row('p_rail', 'x', { is_sink: 'true' as unknown as boolean }))).toBe('cash')
    expect(kindOf(row('p_rail', 'x', { is_sink: 1 as unknown as boolean }))).toBe('cash')
  })

  it('Cash: any other row with no holder', () => {
    expect(describe_(ROWS.vault)).toEqual({ kind: 'cash', word: 'Cash', productId: 'p_scheme', vendorId: 'v_scheme', holderId: null, claimRef: null })
    // A sink class whose row is not flagged a sink is plain cash: the row decides.
    expect(kindOf(row('p_rail', 'operating', { is_sink: false }))).toBe('cash')
  })

  it('Instrument balance (added kind): a holder and no claim_ref', () => {
    expect(describe_(ROWS.balanceA)).toEqual({
      kind: 'instrument_balance',
      word: 'Instrument balance',
      productId: 'p_card',
      vendorId: 'v_issuer',
      holderId: 'pop_a',
      claimRef: null,
    })
    expect(describe_(ROWS.balanceB)).toMatchObject({ kind: 'instrument_balance', holderId: 'pop_b' })
    // On a custodian too: a holder row without a claim ref is not custodian cash.
    expect(kindOf(row('p_bank', 'deposit_container', { holder_id: 'pop_a' }))).toBe('instrument_balance')
  })
})

describe('describeContainer: precedence, the table read top to bottom', () => {
  it('a Pop product is Cash in hand whatever else the row carries', () => {
    const everything = row('pop_a', CASH_REF, { holder_id: 'p_card', pop_id: 'pop_b', claim_ref: 'fees', is_sink: true })
    expect(describe_(everything)).toEqual({
      kind: 'cash_in_hand',
      word: 'Cash in hand',
      productId: 'pop_a',
      vendorId: null,
      // The holder is that Pop, not the holder the row names.
      holderId: 'pop_a',
      claimRef: null,
    })
  })

  it('a product id that is both a Pop id and the mal_id is Cash in hand', () => {
    const snapshot = world({ mal: { mal_id: 'pop_a' } })
    expect(kindOf(row('pop_a', 'mal_sink_container', { is_sink: true }), snapshot)).toBe('cash_in_hand')
  })

  it('a product id that is both a Pop id and a vendor product id is Cash in hand, with no vendor', () => {
    const snapshot = world({ pops: { p_bank: { pop_id: 'p_bank' } } })
    expect(describe_(ROWS.bankCash, snapshot)).toMatchObject({ kind: 'cash_in_hand', holderId: 'p_bank', vendorId: null })
    expect(describe_(ROWS.claimPop, snapshot)).toMatchObject({ kind: 'cash_in_hand', holderId: 'p_bank', claimRef: null })
  })

  it('Claim comes before every cash and sink line', () => {
    const claim = { holder_id: 'p_card', claim_ref: 'fees' }
    expect(kindOf(row('p_card', CASH_REF, claim))).toBe('claim')
    expect(kindOf(row('p_bank', 'custodian_cash_container', claim))).toBe('claim')
    expect(kindOf(row('MAL_X', 'mal_sink_container', { ...claim, is_sink: true }))).toBe('claim')
    expect(kindOf(row('p_rail', 'rail_settlement_container', { ...claim, is_sink: true }))).toBe('claim')
    // On `MAL` the claim still names the row product; `MAL` is under no vendor.
    expect(describe_(row('MAL_X', 'x', claim))).toMatchObject({ productId: 'MAL_X', vendorId: null })
  })

  it('Customer-funds cash comes before Custodian cash, MAL sink and Sink', () => {
    expect(kindOf(row('p_bank', CASH_REF))).toBe('customer_funds_cash')
    expect(kindOf(row('MAL_X', CASH_REF, { is_sink: true }))).toBe('customer_funds_cash')
    expect(kindOf(row('p_rail', CASH_REF, { is_sink: true }))).toBe('customer_funds_cash')
  })

  it('Custodian cash comes before MAL sink; a custodian sink that is MAL is the MAL sink', () => {
    const snapshot = world({ mal: { mal_id: 'p_bank' } })
    expect(kindOf(ROWS.bankCash, snapshot)).toBe('custodian_cash')
    expect(kindOf(row('p_bank', 'custodian_cash_container', { is_sink: true }), snapshot)).toBe('mal_sink')
  })

  it('MAL sink comes before Sink and Cash', () => {
    expect(kindOf(row('MAL_X', 'x', { is_sink: true }))).toBe('mal_sink')
    expect(kindOf(row('MAL_X', 'x'))).toBe('mal_sink')
  })

  it('a mal_id that a vendor product shares is still the MAL sink, under no vendor', () => {
    const snapshot = world({ mal: { mal_id: 'p_rail' } })
    expect(describe_(ROWS.railSink, snapshot)).toEqual({
      kind: 'mal_sink',
      word: 'MAL sink',
      productId: 'p_rail',
      vendorId: null,
      holderId: null,
      claimRef: null,
    })
  })

  it('the added kind takes a holder row before the cash and sink lines, after Cash in hand and Claim', () => {
    const held = { holder_id: 'pop_b' }
    expect(kindOf(row('p_card', CASH_REF, held))).toBe('instrument_balance')
    expect(kindOf(row('p_bank', 'custodian_cash_container', held))).toBe('instrument_balance')
    expect(kindOf(row('MAL_X', 'mal_sink_container', { ...held, is_sink: true }))).toBe('instrument_balance')
    expect(kindOf(row('p_rail', 'rail_settlement_container', { ...held, is_sink: true }))).toBe('instrument_balance')
    expect(kindOf(row('pop_a', 'pop_cash', held))).toBe('cash_in_hand')
  })
})

describe('describeContainer: corners', () => {
  it('a holder given only by pop_id (older row shape) is the holder', () => {
    const older: ContainerRow = { product_id: 'p_card', container_ref: 'customer_funds', pop_id: 'pop_a', current_balance: 9000 }
    expect(describe_(older)).toEqual({
      kind: 'instrument_balance',
      word: 'Instrument balance',
      productId: 'p_card',
      vendorId: 'v_issuer',
      holderId: 'pop_a',
      claimRef: null,
    })
    const olderClaim: ContainerRow = { product_id: 'p_bank', container_ref: 'deposit_container', pop_id: 'pop_a', claim_ref: 'own_funds' }
    expect(describe_(olderClaim)).toMatchObject({ kind: 'claim', holderId: 'pop_a', claimRef: 'own_funds', productId: 'p_bank', vendorId: 'v_bank' })
  })

  it('holder_id wins over pop_id when a row carries both', () => {
    expect(describe_(row('p_bank', 'deposit_container', { holder_id: 'p_card', pop_id: 'pop_a', claim_ref: 'fees' })).holderId).toBe('p_card')
  })

  it('a claim_ref with no holder makes no claim: the cash or sink line that matches decides, and no claim ref is carried', () => {
    const ref = { claim_ref: 'fees' }
    expect(describe_(row('p_bank', 'deposit_container', ref))).toEqual({
      kind: 'custodian_cash',
      word: 'Custodian cash',
      productId: 'p_bank',
      vendorId: 'v_bank',
      holderId: null,
      claimRef: null,
    })
    expect(kindOf(row('p_card', CASH_REF, ref))).toBe('customer_funds_cash')
    expect(kindOf(row('MAL_X', 'x', ref))).toBe('mal_sink')
    expect(kindOf(row('p_rail', 'x', { ...ref, is_sink: true }))).toBe('sink')
    expect(describe_(row('p_scheme', 'x', ref))).toMatchObject({ kind: 'cash', claimRef: null })
  })

  it('null and empty-string fields are absent', () => {
    // Empty holder and claim ref: not a claim, not a holder row.
    expect(kindOf(row('p_bank', 'deposit_container', { holder_id: '', pop_id: '', claim_ref: '' }))).toBe('custodian_cash')
    expect(kindOf(row('p_bank', 'deposit_container', { holder_id: 'pop_a', claim_ref: '' }))).toBe('instrument_balance')
    expect(kindOf(row('p_bank', 'deposit_container', { holder_id: '', claim_ref: 'own_funds' }))).toBe('custodian_cash')
    // An empty holder_id falls back to pop_id.
    expect(describe_(row('p_bank', 'deposit_container', { holder_id: '', pop_id: 'pop_a', claim_ref: 'own_funds' }))).toMatchObject({
      kind: 'claim',
      holderId: 'pop_a',
    })
    // No product id: no Pop, no vendor, no class, not MAL.
    expect(describe_(row(null, 'x'))).toEqual({ kind: 'cash', word: 'Cash', productId: null, vendorId: null, holderId: null, claimRef: null })
    expect(describe_(row('', 'x', { is_sink: true }))).toMatchObject({ kind: 'sink', productId: null })
    // An empty mal_id names no product, and an empty product id is not it.
    expect(kindOf(row('', 'x'), world({ mal: { mal_id: '' } }))).toBe('cash')
    expect(kindOf(row(null, 'x'), world({ mal: null }))).toBe('cash')
    // A value that is no string is absent.
    expect(kindOf(row('p_bank', 'deposit_container', { holder_id: 7 as unknown as string, claim_ref: 3 as unknown as string }))).toBe('custodian_cash')
    // A row with nothing at all.
    expect(describe_({})).toEqual({ kind: 'cash', word: 'Cash', productId: null, vendorId: null, holderId: null, claimRef: null })
  })

  it('a product the snapshot lists under no vendor has no vendor and no class', () => {
    expect(describe_(row('p_unlisted', 'custodian_cash_container'))).toEqual({
      kind: 'cash',
      word: 'Cash',
      productId: 'p_unlisted',
      vendorId: null,
      holderId: null,
      claimRef: null,
    })
    expect(kindOf(row('p_unlisted', 'x', { is_sink: true }))).toBe('sink')
    expect(kindOf(row('p_unlisted', CASH_REF))).toBe('customer_funds_cash')
    expect(describe_(row('p_unlisted', 'x', { holder_id: 'pop_a' }))).toMatchObject({ kind: 'instrument_balance', vendorId: null })
  })

  it('a product two vendors list: the vendor and the class are those of the first vendor in id order', () => {
    const snapshot = world({
      vendors: {
        // Insertion order is not id order.
        v_zed: { products: { p_shared: { product_class: 'CustodianProduct' } } },
        v_abe: { products: { p_shared: { product_class: 'GenericProduct' } } },
      },
    })
    expect(describe_(row('p_shared', 'x'), snapshot)).toMatchObject({ kind: 'cash', vendorId: 'v_abe' })
    const other = world({
      vendors: {
        v_zed: { products: { p_shared: { product_class: 'GenericProduct' } } },
        v_abe: { products: { p_shared: { product_class: 'CustodianProduct' } } },
      },
    })
    expect(describe_(row('p_shared', 'x'), other)).toMatchObject({ kind: 'custodian_cash', vendorId: 'v_abe' })
  })

  for (const key of ['constructor', 'toString', '__proto__', 'hasOwnProperty', 'valueOf']) {
    it(`an id that is a key of every object names nothing by itself: ${key}`, () => {
      // No Pop, vendor product or MAL has that id: the row is plain.
      expect(describe_(row(key, 'x'))).toEqual({ kind: 'cash', word: 'Cash', productId: key, vendorId: null, holderId: null, claimRef: null })
      expect(describe_(row(key, 'x', { is_sink: true }))).toMatchObject({ kind: 'sink', vendorId: null })
      expect(describe_(row('p_bank', 'deposit_container', { holder_id: key, claim_ref: key }))).toEqual({
        kind: 'claim',
        word: 'Claim',
        productId: 'p_bank',
        vendorId: 'v_bank',
        holderId: key,
        claimRef: key,
      })
      // Vendors and Pops that are empty maps answer the same.
      expect(describe_(row(key, 'x'), { vendors: {}, pops: {} })).toMatchObject({ kind: 'cash', vendorId: null })
    })

    it(`a world that does use the id ${key} is read like any other`, () => {
      const asPop = world({ pops: keyed(key, { pop_id: key, custodian_product_id: 'p_bank' }) })
      expect(describe_(row(key, 'pop_cash'), asPop)).toMatchObject({ kind: 'cash_in_hand', holderId: key, vendorId: null })
      const asProduct = world({ vendors: { v_bank: { products: keyed(key, { product_class: 'CustodianProduct' }) } } })
      expect(describe_(row(key, 'x'), asProduct)).toMatchObject({ kind: 'custodian_cash', vendorId: 'v_bank' })
      const asVendor = world({ vendors: keyed(key, { products: { p_bank: { product_class: 'CustodianProduct' } } }) })
      expect(describe_(row('p_bank', 'x'), asVendor)).toMatchObject({ kind: 'custodian_cash', vendorId: key })
      expect(kindOf(row(key, 'x'), world({ mal: { mal_id: key } }))).toBe('mal_sink')
    })
  }

  it('without a snapshot the row alone decides', () => {
    expect(kindOf(ROWS.popCash, null)).toBe('cash')
    expect(kindOf(ROWS.malSink, null)).toBe('sink')
    expect(kindOf(ROWS.bankCash, null)).toBe('cash')
    expect(kindOf(ROWS.issuerCash, null)).toBe('customer_funds_cash')
    expect(kindOf(ROWS.balanceA, null)).toBe('instrument_balance')
    expect(describe_(ROWS.claimPop, null)).toEqual({
      kind: 'claim',
      word: 'Claim',
      productId: 'p_bank',
      vendorId: null,
      holderId: 'pop_a',
      claimRef: 'own_funds',
    })
    // A snapshot that carries none of the maps is the same.
    expect(kindOf(ROWS.popCash, {})).toBe('cash')
    expect(kindOf(ROWS.bankCash, { vendors: {}, pops: {}, mal: null })).toBe('cash')
  })

  it('a vendor or product entry that is null in the snapshot breaks nothing', () => {
    const snapshot = { vendors: { v_bank: null, v_other: { products: null } }, pops: {}, mal: {} } as unknown as Snapshot
    expect(describe_(row('p_bank', 'x'), snapshot)).toMatchObject({ kind: 'cash', vendorId: null })
    const nullProduct = { vendors: { v_bank: { products: { p_bank: null } } } } as unknown as Snapshot
    expect(describe_(row('p_bank', 'x'), nullProduct)).toMatchObject({ kind: 'cash', vendorId: 'v_bank' })
  })

  it('reads the row and the snapshot and changes neither', () => {
    const snapshot = world()
    const before = JSON.stringify(snapshot)
    for (const r of snapshot.containers as ContainerRow[]) describeContainer(Object.freeze(r), snapshot)
    expect(JSON.stringify(snapshot)).toBe(before)
  })
})

// ---------------------------------------------------------------- sentences

describe('containerStatement: the sentences of spec 60 §Container kinds', () => {
  const statement = (r: ContainerRow, snapshot: Snapshot | null = world()) => containerStatement(describe_(r, snapshot))

  it('a claim row: Claim of <holder> · <claim_ref>, held at <custodian product>', () => {
    expect(statement(ROWS.claimPop)).toBe('Claim of pop_a · own_funds, held at p_bank')
    expect(statement(ROWS.claimFees)).toBe('Claim of p_card · fees, held at p_bank')
    expect(statement(ROWS.claimSettlement)).toBe('Claim of p_card · settlement, held at p_bank')
  })

  it('a cash-in-hand row: Cash in hand of <Pop>', () => {
    expect(statement(ROWS.popCash)).toBe('Cash in hand of pop_a')
    expect(statement(ROWS.popCashB)).toBe('Cash in hand of pop_b')
  })

  it('a customer-funds cash row: Customer-funds cash of <product>', () => {
    expect(statement(ROWS.issuerCash)).toBe('Customer-funds cash of p_card')
  })

  it('a custodian cash row: Custodian cash of <product>', () => {
    expect(statement(ROWS.bankCash)).toBe('Custodian cash of p_bank')
  })

  it('the other kinds: the kind word and the product; the MAL sink is its word', () => {
    expect(statement(ROWS.balanceA)).toBe('Instrument balance of pop_a, held at p_card')
    expect(statement(ROWS.railSink)).toBe('Sink of p_rail')
    expect(statement(ROWS.vault)).toBe('Cash of p_scheme')
    expect(statement(ROWS.malSink)).toBe('MAL sink')
  })

  it('every statement starts with the kind word of its row', () => {
    for (const r of Object.values(ROWS)) {
      const d = describe_(r)
      expect(containerStatement(d).startsWith(d.word)).toBe(true)
    }
  })

  it('a row with no product still reads as a sentence', () => {
    expect(statement(row(null, 'x'))).toBe('Cash of (no product)')
    expect(statement(row(null, 'x', { holder_id: 'pop_a', claim_ref: 'own_funds' }))).toBe('Claim of pop_a · own_funds, held at (no product)')
    expect(statement(row(null, 'x', { holder_id: 'pop_a' }))).toBe('Instrument balance of pop_a, held at (no product)')
  })

  it('ids are put in the sentence as they are', () => {
    const hostile = '<b>x</b>'
    expect(statement(row('p_bank', 'd', { holder_id: hostile, claim_ref: hostile }))).toBe(`Claim of ${hostile} · ${hostile}, held at p_bank`)
  })

  it('a description built by hand with fields missing does not print null', () => {
    const bare = (kind: ContainerKind): ContainerDescription => ({
      kind,
      word: KIND_WORDS[kind],
      productId: null,
      vendorId: null,
      holderId: null,
      claimRef: null,
    })
    for (const kind of Object.keys(KIND_WORDS) as ContainerKind[]) {
      expect(containerStatement(bare(kind))).not.toMatch(/null|undefined/)
      expect(stockLabel(bare(kind))).not.toMatch(/null|undefined/)
    }
  })
})

describe('stockLabel: the same kind words on a Flows stock', () => {
  const label = (r: ContainerRow) => stockLabel(describe_(r))

  it('the node names the product, so the label is the kind word', () => {
    expect(label(ROWS.popCash)).toBe('Cash in hand')
    expect(label(ROWS.issuerCash)).toBe('Customer-funds cash')
    expect(label(ROWS.bankCash)).toBe('Custodian cash')
    expect(label(ROWS.malSink)).toBe('MAL sink')
    expect(label(ROWS.railSink)).toBe('Sink')
    expect(label(ROWS.vault)).toBe('Cash')
  })

  it('a claim names its holder and claim ref; an instrument balance its holder', () => {
    expect(label(ROWS.claimPop)).toBe('Claim of pop_a · own_funds')
    expect(label(ROWS.claimFees)).toBe('Claim of p_card · fees')
    expect(label(ROWS.balanceB)).toBe('Instrument balance of pop_b')
  })

  it('every label starts with the kind word, and the statement starts with the label', () => {
    for (const r of Object.values(ROWS)) {
      const d = describe_(r)
      expect(stockLabel(d).startsWith(d.word)).toBe(true)
      expect(containerStatement(d).startsWith(stockLabel(d))).toBe(true)
    }
  })
})

// ---------------------------------------------------------------- row identity

describe('rowKey', () => {
  it('is distinct for every row of the world', () => {
    const keys = Object.values(ROWS).map(rowKey)
    expect(new Set(keys).size).toBe(keys.length)
  })

  it('differs when the product, the container, the holder or the claim differs', () => {
    const base = row('p_bank', 'deposit_container', { holder_id: 'pop_a', pop_id: 'pop_a', claim_ref: 'own_funds' })
    const key = rowKey(base)
    expect(rowKey({ ...base, product_id: 'p_card' })).not.toBe(key)
    expect(rowKey({ ...base, container_ref: 'other' })).not.toBe(key)
    expect(rowKey({ ...base, holder_id: 'pop_b', pop_id: 'pop_b' })).not.toBe(key)
    expect(rowKey({ ...base, claim_ref: 'fees' })).not.toBe(key)
    expect(rowKey({ ...base, claim_ref: null })).not.toBe(key)
    expect(rowKey({ ...base, holder_id: null, pop_id: null })).not.toBe(key)
  })

  it('does not join two different rows into one key', () => {
    // The parts are kept apart: a value moved from one field to the next is another row.
    expect(rowKey(row('ab', 'c'))).not.toBe(rowKey(row('a', 'bc')))
    expect(rowKey(row('p', 'c', { holder_id: 'h' }))).not.toBe(rowKey(row('p', 'c', { claim_ref: 'h' })))
    expect(rowKey(row('p', 'ch'))).not.toBe(rowKey(row('p', 'c', { holder_id: 'h' })))
  })

  it('is the same for the same row across snapshots, whatever its figures', () => {
    const later: ContainerRow = {
      ...ROWS.claimPop,
      current_balance: 5,
      movement_net: { amount: '12.00', currency: 'USD' },
      movement_count: 9,
      path: '[moved]',
      agent_id: 'v_bank',
      is_sink: true,
      currency: 'EUR',
    }
    expect(rowKey(later)).toBe(rowKey(ROWS.claimPop))
    expect(rowKey(JSON.parse(JSON.stringify(ROWS.claimPop)) as ContainerRow)).toBe(rowKey(ROWS.claimPop))
  })

  it('reads a holder from pop_id on a row with no holder_id, and treats null, empty and absent alike', () => {
    const withHolder = row('p_card', 'customer_funds_container', { holder_id: 'pop_a', pop_id: 'pop_a' })
    const older: ContainerRow = { product_id: 'p_card', container_ref: 'customer_funds_container', pop_id: 'pop_a' }
    expect(rowKey(older)).toBe(rowKey(withHolder))
    const sparse: ContainerRow = { product_id: 'p_scheme', container_ref: 'scheme_vault' }
    expect(rowKey(sparse)).toBe(rowKey(ROWS.vault))
    expect(rowKey({ ...ROWS.vault, holder_id: '', pop_id: '', claim_ref: '' })).toBe(rowKey(ROWS.vault))
  })

  it('is a non-empty string even for a row that carries nothing', () => {
    expect(typeof rowKey({})).toBe('string')
    expect(rowKey({})).not.toBe('')
  })
})

// ---------------------------------------------------------------- link targets

describe('backingCashTarget (spec 60: the row of that product with no holder and is_sink not true)', () => {
  it('names the one cash row of the custodian product', () => {
    expect(backingCashTarget(world(), 'p_bank')).toEqual({ productId: 'p_bank', row: rowKey(ROWS.bankCash) })
    // The target sets no Pop scope.
    expect(backingCashTarget(world(), 'p_bank').popId).toBeUndefined()
    // It is the row Balances states as Custodian cash.
    const target = backingCashTarget(world(), 'p_bank')
    const found = (world().containers as ContainerRow[]).filter((r) => rowKey(r) === target.row)
    expect(found).toHaveLength(1)
    expect(kindOf(found[0])).toBe('custodian_cash')
  })

  it('holder rows and sink rows of the product are not cash rows', () => {
    const snapshot = world({
      containers: [
        row('p_bank', 'sink_ref', { is_sink: true }),
        ROWS.claimPop,
        ROWS.claimFees,
        row('p_bank', 'held', { holder_id: 'pop_b' }),
        row('p_bank', 'older', { pop_id: 'pop_b' }),
        ROWS.bankCash,
        // The cash row of another product does not count.
        ROWS.issuerCash,
      ],
    })
    expect(backingCashTarget(snapshot, 'p_bank')).toEqual({ productId: 'p_bank', row: rowKey(ROWS.bankCash) })
  })

  it('a row whose is_sink is absent is a cash row', () => {
    const cash: ContainerRow = { product_id: 'p_bank', container_ref: 'custodian_cash_container' }
    expect(backingCashTarget(world({ containers: [cash, ROWS.claimPop] }), 'p_bank').row).toBe(rowKey(cash))
  })

  it('with several cash rows no row is named and the product is still the target', () => {
    const second = row('p_bank', 'reserve')
    const target = backingCashTarget(world({ containers: [ROWS.bankCash, second, ROWS.claimPop] }), 'p_bank')
    expect(target.productId).toBe('p_bank')
    expect(target.row).toBeUndefined()
  })

  it('with no cash row no row is named and the product is still the target', () => {
    for (const containers of [[ROWS.claimPop], [row('p_bank', 'sink_ref', { is_sink: true })], []]) {
      const target = backingCashTarget(world({ containers }), 'p_bank')
      expect(target.productId).toBe('p_bank')
      expect(target.row).toBeUndefined()
    }
    expect(backingCashTarget(world(), 'p_unlisted')).toEqual({ productId: 'p_unlisted' })
  })

  it('answers without a snapshot and with a containers list that is no list', () => {
    expect(backingCashTarget(null, 'p_bank')).toEqual({ productId: 'p_bank' })
    expect(backingCashTarget({}, 'p_bank')).toEqual({ productId: 'p_bank' })
    expect(backingCashTarget({ containers: 'x' as unknown as ContainerRow[] }, 'p_bank')).toEqual({ productId: 'p_bank' })
    const holes = { containers: [null, 7, ROWS.bankCash] as unknown as ContainerRow[] }
    expect(backingCashTarget(holes, 'p_bank').row).toBe(rowKey(ROWS.bankCash))
  })
})

describe('popCashTarget (spec 60: Balances on that Pop cash-in-hand row)', () => {
  it('names the cash row of that Pop, on the Pop product, with no Pop scope', () => {
    expect(popCashTarget(world(), 'pop_a')).toEqual({ productId: 'pop_a', row: rowKey(ROWS.popCash) })
    expect(popCashTarget(world(), 'pop_b')).toEqual({ productId: 'pop_b', row: rowKey(ROWS.popCashB) })
    expect(popCashTarget(world(), 'pop_a')?.popId).toBeUndefined()
    // It is the row Balances states as Cash in hand.
    expect(kindOf(ROWS.popCash)).toBe('cash_in_hand')
  })

  it('is null when the snapshot has no container row of that Pop', () => {
    expect(popCashTarget(world({ containers: [ROWS.popCashB, ROWS.claimPop, ROWS.balanceA] }), 'pop_a')).toBeNull()
    expect(popCashTarget(world({ containers: [] }), 'pop_a')).toBeNull()
    expect(popCashTarget(world({ containers: undefined }), 'pop_a')).toBeNull()
    expect(popCashTarget(null, 'pop_a')).toBeNull()
    for (const key of ['constructor', 'toString', '__proto__']) expect(popCashTarget(world(), key)).toBeNull()
  })

  it('with several rows on the Pop product no row is named', () => {
    const target = popCashTarget(world({ containers: [ROWS.popCash, row('pop_a', 'second')] }), 'pop_a')
    expect(target).not.toBeNull()
    expect(target?.productId).toBe('pop_a')
    expect(target?.row).toBeUndefined()
  })
})

describe('popClaimTarget (spec 60: Balances on the custodian product with the Pop selector set to that Pop)', () => {
  it('names the custodian product, the Pop scope and the one claim row of that Pop', () => {
    expect(popClaimTarget(world(), 'pop_a')).toEqual({ productId: 'p_bank', popId: 'pop_a', row: rowKey(ROWS.claimPop) })
    expect(kindOf(ROWS.claimPop)).toBe('claim')
  })

  it('is null when the Pop names no custodian', () => {
    expect(popClaimTarget(world(), 'pop_b')).toBeNull()
    expect(popClaimTarget(world({ pops: { pop_a: { pop_id: 'pop_a' } } }), 'pop_a')).toBeNull()
    expect(popClaimTarget(world({ pops: { pop_a: { pop_id: 'pop_a', custodian_product_id: '' } } }), 'pop_a')).toBeNull()
    // A Pop the snapshot does not carry, an id every object has, no snapshot.
    expect(popClaimTarget(world(), 'pop_gone')).toBeNull()
    for (const key of ['constructor', 'toString', '__proto__']) expect(popClaimTarget(world(), key)).toBeNull()
    expect(popClaimTarget(null, 'pop_a')).toBeNull()
    expect(popClaimTarget({ pops: { pop_a: null } } as unknown as Snapshot, 'pop_a')).toBeNull()
  })

  it('the custodian comes from the Pop entry, whatever the product is called', () => {
    const snapshot = world({
      pops: { pop_b: { pop_id: 'pop_b', custodian_product_id: 'p_other' } },
      containers: [row('p_other', 'deposits', { holder_id: 'pop_b', pop_id: 'pop_b', claim_ref: 'savings' }), ROWS.claimPop],
    })
    expect(popClaimTarget(snapshot, 'pop_b')).toEqual({
      productId: 'p_other',
      popId: 'pop_b',
      row: rowKey(row('p_other', 'deposits', { holder_id: 'pop_b', claim_ref: 'savings' })),
    })
  })

  it('a Pop with an id every object has is read like any other', () => {
    for (const key of ['constructor', '__proto__']) {
      const claim = row('p_bank', 'deposit_container', { holder_id: key, pop_id: key, claim_ref: 'own_funds' })
      const snapshot = world({ pops: keyed(key, { pop_id: key, custodian_product_id: 'p_bank' }), containers: [claim, ROWS.bankCash] })
      expect(popClaimTarget(snapshot, key)).toEqual({ productId: 'p_bank', popId: key, row: rowKey(claim) })
    }
  })

  it('the row is named only when exactly one claim row of that Pop exists there', () => {
    // None: the snapshot carries no claim row of that Pop at its custodian.
    const none = popClaimTarget(world({ containers: [ROWS.bankCash, ROWS.claimFees] }), 'pop_a')
    expect(none).toEqual({ productId: 'p_bank', popId: 'pop_a' })
    expect(none?.row).toBeUndefined()
    // Two claims of the Pop at that custodian.
    const second = row('p_bank', 'deposit_container', { holder_id: 'pop_a', pop_id: 'pop_a', claim_ref: 'savings' })
    const two = popClaimTarget(world({ containers: [ROWS.claimPop, second] }), 'pop_a')
    expect(two?.productId).toBe('p_bank')
    expect(two?.popId).toBe('pop_a')
    expect(two?.row).toBeUndefined()
  })

  it('counts only claim rows of that Pop on that custodian', () => {
    const snapshot = world({
      containers: [
        ROWS.claimPop,
        // Another holder at the same custodian, the same Pop at another product,
        // a holder row of the Pop with no claim ref, the custodian's cash.
        ROWS.claimFees,
        row('p_bank', 'deposit_container', { holder_id: 'pop_b', pop_id: 'pop_b', claim_ref: 'own_funds' }),
        row('p_scheme', 'deposit_container', { holder_id: 'pop_a', pop_id: 'pop_a', claim_ref: 'own_funds' }),
        row('p_bank', 'held', { holder_id: 'pop_a', pop_id: 'pop_a' }),
        ROWS.bankCash,
      ],
    })
    expect(popClaimTarget(snapshot, 'pop_a')?.row).toBe(rowKey(ROWS.claimPop))
  })

  it('reads the Pop of an older row from pop_id', () => {
    const older: ContainerRow = { product_id: 'p_bank', container_ref: 'deposit_container', pop_id: 'pop_a', claim_ref: 'own_funds' }
    expect(popClaimTarget(world({ containers: [older] }), 'pop_a')?.row).toBe(rowKey(ROWS.claimPop))
  })
})

describe('instrumentBalanceTarget (spec 60: Balances on that instrument with the Pop selector set to that Pop)', () => {
  it('names the instrument, the Pop scope and the balance row of that Pop', () => {
    expect(instrumentBalanceTarget(world(), 'pop_a', 'p_card')).toEqual({ productId: 'p_card', popId: 'pop_a', row: rowKey(ROWS.balanceA) })
    expect(instrumentBalanceTarget(world(), 'pop_b', 'p_card')).toEqual({ productId: 'p_card', popId: 'pop_b', row: rowKey(ROWS.balanceB) })
    expect(kindOf(ROWS.balanceA)).toBe('instrument_balance')
  })

  it('is null when the Pop has no balance row on the instrument: there is no row to open', () => {
    // Another Pop's balance row and the issuer's cash are no row of that Pop.
    expect(instrumentBalanceTarget(world({ containers: [ROWS.balanceB, ROWS.issuerCash] }), 'pop_a', 'p_card')).toBeNull()
    // The same world still answers for the Pop that has a row there.
    expect(instrumentBalanceTarget(world({ containers: [ROWS.balanceB, ROWS.issuerCash] }), 'pop_b', 'p_card')).toEqual({
      productId: 'p_card',
      popId: 'pop_b',
      row: rowKey(ROWS.balanceB),
    })
    // No snapshot, a snapshot with no containers, a product no row names.
    expect(instrumentBalanceTarget(null, 'pop_a', 'p_card')).toBeNull()
    expect(instrumentBalanceTarget(world({ containers: [] }), 'pop_a', 'p_card')).toBeNull()
    expect(instrumentBalanceTarget(world({ containers: undefined }), 'pop_a', 'p_card')).toBeNull()
    expect(instrumentBalanceTarget(world(), 'pop_a', 'p_unlisted')).toBeNull()
    // A Pop no row names, and an id every object has.
    expect(instrumentBalanceTarget(world(), 'pop_gone', 'p_card')).toBeNull()
    for (const key of ['constructor', 'toString', '__proto__']) {
      expect(instrumentBalanceTarget(world(), key, 'p_card')).toBeNull()
      expect(instrumentBalanceTarget(world(), 'pop_a', key)).toBeNull()
    }
  })

  it('a row with no holder, or of that Pop on another product, is not its balance row there', () => {
    // The prototype_v0 shape: the instrument has no balance container, so the
    // snapshot carries no holder row of it; the Pop's own cash is another product.
    const noBalanceContainer = world({ containers: [ROWS.popCash, ROWS.issuerCash, row('p_card', 'customer_funds')] })
    expect(instrumentBalanceTarget(noBalanceContainer, 'pop_a', 'p_card')).toBeNull()
    // The Pop's balance on another instrument does not answer for this one.
    const elsewhere = world({ containers: [row('p_other', 'customer_funds', { holder_id: 'pop_a', pop_id: 'pop_a' })] })
    expect(instrumentBalanceTarget(elsewhere, 'pop_a', 'p_card')).toBeNull()
    expect(instrumentBalanceTarget(elsewhere, 'pop_a', 'p_other')?.productId).toBe('p_other')
  })

  it('with two balance rows of that Pop on the instrument no row is named', () => {
    const second = row('p_card', 'second_balance', { holder_id: 'pop_a', pop_id: 'pop_a' })
    const target = instrumentBalanceTarget(world({ containers: [ROWS.balanceA, second] }), 'pop_a', 'p_card')
    expect(target).toEqual({ productId: 'p_card', popId: 'pop_a' })
    expect(target?.row).toBeUndefined()
  })

  it('a claim row of that Pop on the same product is not its balance row', () => {
    const claim = row('p_card', 'deposit_container', { holder_id: 'pop_a', pop_id: 'pop_a', claim_ref: 'own_funds' })
    expect(instrumentBalanceTarget(world({ containers: [claim, ROWS.balanceA] }), 'pop_a', 'p_card')).toEqual({
      productId: 'p_card',
      popId: 'pop_a',
      row: rowKey(ROWS.balanceA),
    })
    // Only a claim there: the Pop has no balance row, so there is no target.
    expect(instrumentBalanceTarget(world({ containers: [claim] }), 'pop_a', 'p_card')).toBeNull()
  })

  it('reads the Pop of an older row from pop_id', () => {
    const older: ContainerRow = { product_id: 'p_card', container_ref: 'customer_funds', pop_id: 'pop_a', current_balance: 9000 }
    expect(instrumentBalanceTarget(world({ containers: [older, ROWS.issuerCash] }), 'pop_a', 'p_card')).toEqual({
      productId: 'p_card',
      popId: 'pop_a',
      row: rowKey(older),
    })
  })
})

describe('the targets and the kinds agree on a world shaped like the default one', () => {
  it('every target row is one row of the snapshot, of the kind the link names', () => {
    const snapshot = world()
    const byKey = (key: string | undefined) => (snapshot.containers as ContainerRow[]).filter((r) => rowKey(r) === key)
    const cases: [string | undefined, ContainerKind][] = [
      [popCashTarget(snapshot, 'pop_a')?.row, 'cash_in_hand'],
      [popClaimTarget(snapshot, 'pop_a')?.row, 'claim'],
      [instrumentBalanceTarget(snapshot, 'pop_a', 'p_card')?.row, 'instrument_balance'],
      [backingCashTarget(snapshot, 'p_bank').row, 'custodian_cash'],
    ]
    for (const [key, kind] of cases) {
      const found = byKey(key)
      expect(found).toHaveLength(1)
      expect(kindOf(found[0], snapshot)).toBe(kind)
    }
  })
})
