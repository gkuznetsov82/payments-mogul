import { memo, useMemo } from 'react'
import { LogSection } from '../components/LogSection'
import { ScopeSelect } from '../components/ScopeSelect'
import { SubTabs } from '../components/SubTabs'
import { fmtAmount, fmtCount } from '../format'
import { SUBTABS } from '../nav'
import { SCOPE_ALL, productIds } from '../scope'
import { useScope } from '../useScope'
import type { Option } from '../scope'
import { useSession, useSessionState } from '../session/context'
import type { BooksTab, LedgerRow, Snapshot } from '../types'

const TAB_LABELS: Record<BooksTab, string> = { ledgers: 'Ledgers', movements: 'Movements' }
const TABS = SUBTABS.books.map((id) => ({ id, label: TAB_LABELS[id] }))

/** Key of the Ledgers product selector in `ui.scope`. Not a world id. */
const SCOPE_KEY = 'booksProduct'

/** `ledgers[]` of the snapshot; empty when the snapshot carries none. */
function ledgerRows(snap: Snapshot | null): LedgerRow[] {
  const rows: unknown = snap?.ledgers
  if (!Array.isArray(rows)) return []
  return rows.filter((row): row is LedgerRow => row !== null && typeof row === 'object')
}

function has(row: LedgerRow, key: string): boolean {
  return key in row && row[key] !== null && row[key] !== undefined
}

function text(row: LedgerRow, key: string): string {
  return has(row, key) ? String(row[key]) : ''
}

/**
 * Selector ids (spec 60 §Scope selectors): every product the snapshot's
 * vendors carry, plus any product a ledger row names, sorted.
 */
function scopeIds(snap: Snapshot | null, rows: LedgerRow[]): string[] {
  const ids = new Set(productIds(snap))
  for (const row of rows) {
    const id = text(row, 'product_id')
    if (id) ids.add(id)
  }
  return [...ids].sort()
}

interface Group {
  productId: string
  rows: LedgerRow[]
}

function compare(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0
}

/** Rows of the scope grouped by product, groups and rows in a stable order.
 *  The scope hides rows; it drops none (spec 60 §Books and Accounts). */
function groupRows(rows: LedgerRow[], scope: string): Group[] {
  const byProduct = new Map<string, LedgerRow[]>()
  for (const row of rows) {
    const id = text(row, 'product_id')
    if (scope !== SCOPE_ALL && id !== scope) continue
    const list = byProduct.get(id)
    if (list) list.push(row)
    else byProduct.set(id, [row])
  }
  return [...byProduct.keys()].sort().map((productId) => ({
    productId,
    rows: (byProduct.get(productId) ?? [])
      .slice()
      .sort((a, b) => compare(text(a, 'path'), text(b, 'path')) || compare(text(a, 'ledger_ref'), text(b, 'ledger_ref'))),
  }))
}

interface TableProps {
  groups: Group[]
  dp: number
}

/**
 * The ledger hierarchy of View C: product, then ledger path. Memoized so it is
 * rebuilt once per snapshot or scope change, not once per stream event
 * (spec 60 §Display rules, Once per tick). Paths and ids are text nodes, so
 * brackets in them are shown literally.
 */
const LedgerTable = memo(function LedgerTable({ groups, dp }: TableProps) {
  return (
    <table className="w-max min-w-full border-collapse text-xs">
      <thead>
        <tr className="tone-muted text-left">
          <th scope="col" className="pr-4 font-normal">
            Path
          </th>
          <th scope="col" className="pr-4 font-normal">
            Ledger ref
          </th>
          <th scope="col" className="pr-4 text-right font-normal">
            Postings
          </th>
          <th scope="col" className="text-right font-normal">
            Net
          </th>
        </tr>
      </thead>
      {groups.map((group) => (
        <tbody key={group.productId} data-testid="ledger-group">
          <tr>
            <th colSpan={4} scope="rowgroup" className="tone-accent pt-2 text-left font-bold" data-testid="ledger-group-heading">
              {group.productId || '(no product id)'}
            </th>
          </tr>
          {group.rows.map((row, index) => (
            <tr key={`${text(row, 'ledger_ref')}\u0000${text(row, 'path')}\u0000${index}`} data-testid="ledger-row">
              <td className="whitespace-pre pl-4 pr-4">{text(row, 'path')}</td>
              <td className="tone-muted whitespace-pre pr-4">{text(row, 'ledger_ref')}</td>
              <td className="whitespace-pre pr-4 text-right">
                {has(row, 'posting_count') ? fmtCount(row.posting_count) : ''}
              </td>
              <td className="whitespace-pre text-right">
                {has(row, 'net_amount')
                  ? fmtAmount(row.net_amount, dp, typeof row.currency === 'string' ? row.currency : undefined)
                  : ''}
              </td>
            </tr>
          ))}
        </tbody>
      ))}
    </table>
  )
})

/**
 * Books / Ledgers (spec 60 View C, §Scope selectors): `ledgers[]` of the
 * snapshot for All or one product. Nothing here is accumulated from events
 * (handoff 93 criteria 9 and 15).
 */
function Ledgers() {
  const session = useSession()
  const state = useSessionState()
  const snap = state.snapshot
  const rows = useMemo(() => ledgerRows(snap), [snap])
  const ids = useMemo(() => scopeIds(snap, rows), [snap, rows])
  const options = useMemo<Option[]>(
    () => [{ value: SCOPE_ALL, label: 'All' }, ...ids.map((id) => ({ value: id, label: id }))],
    [ids],
  )
  // Default: the first product id in sort order. A chosen product that left
  // the snapshot falls back to it.
  const [scope] = useScope(SCOPE_KEY, options, ids.length ? ids[0] : SCOPE_ALL)
  const groups = useMemo(() => groupRows(rows, scope), [rows, scope])

  let empty: string | null = null
  if (!rows.length) empty = '(no postings yet)'
  else if (!groups.length) empty = `(no postings for ${scope})`

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-3">
        <ScopeSelect label="Product" value={scope} options={options} onChange={(value) => session.setScope(SCOPE_KEY, value)} />
        <span className="tone-muted text-xs" data-testid="ledgers-note">
          Running totals since tick 0, from the snapshot. Not limited by the history window.
        </span>
      </div>
      <section role="region" aria-label="Ledger totals" tabIndex={0} className="panel min-h-32 flex-1 overflow-auto p-2">
        {empty !== null ? <p className="tone-muted m-0 text-xs">{empty}</p> : <LedgerTable groups={groups} dp={state.amountScaleDp} />}
      </section>
    </div>
  )
}

/**
 * Books (spec 60 View C, §Sub-tabs): Ledgers shows the snapshot's ledger
 * totals; Movements is the windowed list of `posting_entry_event` and
 * `settlement_resolution_event` with Older / Live and the detail pane, and has
 * no scope selector. The active sub-tab lives in the session store, so it
 * survives leaving the section and clears on a world reset.
 */
export function Books() {
  const session = useSession()
  const tab = useSessionState().ui.subtab.books
  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <SubTabs label="Books sub-tabs" tabs={TABS} active={tab} onChange={(id) => session.setSubtab('books', id)} />
      <div role="tabpanel" aria-label={TAB_LABELS[tab]} className="min-h-0 flex-1">
        {tab === 'ledgers' ? <Ledgers /> : <LogSection log="books" label="Books movements" />}
      </div>
    </div>
  )
}
