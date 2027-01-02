import { memo, useEffect, useMemo, useRef } from 'react'
import type { MouseEvent } from 'react'
import { FlowLink } from '../components/FlowLink'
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
  /** One React key per row, in row order; see `rowKeys`. */
  keys: string[]
}

function compare(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0
}

/**
 * One React key per row, kept by the row when another row appears before it.
 * A ledger row is a button (spec 60 §In-app links): a key made of the row's
 * position would rebuild the button under the operator's focus each time a
 * new ledger sorts above it (spec 60 §Display rules, Stable lists). A ledger
 * kept per holder is one row per holder (spec 52: keyed `product_id`,
 * `ledger_ref`, `holder_id`), so the holder is part of the identity. Rows that
 * share an identity are told apart by their order among themselves.
 */
function rowKeys(rows: LedgerRow[]): string[] {
  const seen = new Map<string, number>()
  return rows.map((row) => {
    const id = `${text(row, 'ledger_ref')}\u0000${text(row, 'path')}\u0000${text(row, 'holder_id')}`
    const nth = seen.get(id) ?? 0
    seen.set(id, nth + 1)
    return `${id}\u0000${nth}`
  })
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
  return [...byProduct.keys()].sort().map((productId) => {
    const sorted = (byProduct.get(productId) ?? [])
      .slice()
      .sort(
        (a, b) =>
          compare(text(a, 'path'), text(b, 'path')) ||
          compare(text(a, 'ledger_ref'), text(b, 'ledger_ref')) ||
          compare(text(a, 'holder_id'), text(b, 'holder_id')),
      )
    return { productId, rows: sorted, keys: rowKeys(sorted) }
  })
}

interface TableProps {
  groups: Group[]
  dp: number
}

/** One ledger line: path, ref, posting count, net. The cells sit on the
 *  columns of the list's grid, so a line that is a link keeps its layout. A
 *  ledger kept per holder names its holder beside the ref (spec 60 §Web
 *  client, Session and history); a product-wide ledger carries none. */
function LedgerCells({ row, dp }: { row: LedgerRow; dp: number }) {
  return (
    <>
      <span className="whitespace-pre pl-4" data-cell="path">
        {text(row, 'path')}
      </span>{' '}
      <span className="tone-muted whitespace-pre" data-cell="ledger_ref">
        {text(row, 'ledger_ref')}
        {text(row, 'holder_id') !== '' && <span data-field="holder_id"> holder={text(row, 'holder_id')}</span>}
      </span>{' '}
      <span className="whitespace-pre text-right" data-cell="posting_count">
        {has(row, 'posting_count') ? fmtCount(row.posting_count) : ''}
      </span>{' '}
      <span className="whitespace-pre text-right" data-cell="net_amount">
        {has(row, 'net_amount') ? fmtAmount(row.net_amount, dp, typeof row.currency === 'string' ? row.currency : undefined) : ''}
      </span>
    </>
  )
}

/** A line lays its four cells on the first four columns of the list. The
 *  fifth column holds the `Open in Flows` action of a ledger row, beside the
 *  line and not inside it. */
const CELLS = 'col-span-4 grid grid-cols-subgrid pl-2'

/**
 * The ledger hierarchy of View C: product, then ledger path. Memoized so it is
 * rebuilt once per snapshot or scope change, not once per stream event
 * (spec 60 §Display rules, Once per tick). Paths and ids are text nodes, so
 * brackets in them are shown literally.
 *
 * A product heading and a ledger row are in-app links to Books / Movements
 * (spec 60 §In-app links, Books). The four cells of a row are one button, so
 * it holds no other control and Tab and Enter reach it. `Open in Flows` for
 * the product of the row (spec 60 §Open in Flows) is a second button beside
 * it, in a column of its own: a sibling, never nested, and it does not open
 * Movements. A click anywhere else on the row does, so the whole row is
 * still the link.
 */
const LedgerTable = memo(function LedgerTable({ groups, dp }: TableProps) {
  const session = useSession()
  return (
    <div className="grid w-max min-w-full grid-cols-[minmax(max-content,1fr)_max-content_max-content_max-content_max-content] gap-x-4 text-xs">
      <div className={`${CELLS} tone-muted`} data-testid="ledger-columns">
        <span>Path</span>
        <span>Ledger ref</span>
        <span className="text-right">Postings</span>
        <span className="text-right">Net</span>
      </div>
      {groups.map((group) => (
        <section
          key={group.productId}
          aria-label={`Ledgers of ${group.productId || '(no product id)'}`}
          className="col-span-full grid grid-cols-subgrid"
          data-testid="ledger-group"
        >
          <h3 className="tone-accent col-span-full m-0 px-2 pt-2 text-xs font-bold" data-testid="ledger-group-heading">
            {group.productId ? (
              <button
                type="button"
                className="link"
                title="Open the movements of this product"
                onClick={() => session.openBooksMovements({ product: group.productId })}
              >
                {group.productId}
              </button>
            ) : (
              '(no product id)'
            )}
          </h3>
          <ul className="col-span-full m-0 grid list-none grid-cols-subgrid p-0">
            {group.rows.map((row, index) => {
              const product = text(row, 'product_id') || undefined
              // A row with no `ledger_ref` links by product only.
              const ledger = text(row, 'ledger_ref') || undefined
              const linked = product !== undefined || ledger !== undefined
              const openMovements = () => session.openBooksMovements({ product, ledger })
              return (
                // The whole row is the link (spec 60 §In-app links, Books): a
                // click beside the action, in its column, opens Movements as
                // a click on the line does. The action stops its own click.
                <li
                  key={group.keys[index]}
                  className={`col-span-full grid grid-cols-subgrid ${linked ? 'cursor-pointer hover:bg-[var(--color-border)]' : ''}`}
                  data-testid="ledger-row"
                  onClick={linked ? openMovements : undefined}
                >
                  {linked ? (
                    <button
                      type="button"
                      className={`${CELLS} cursor-pointer border-0 bg-transparent py-0 text-left`}
                      title="Open the movements of this ledger"
                      data-row-link="movements"
                      onClick={(event: MouseEvent) => {
                        // The row would open Movements a second time.
                        event.stopPropagation()
                        openMovements()
                      }}
                    >
                      <LedgerCells row={row} dp={dp} />
                    </button>
                  ) : (
                    // Nothing to filter Movements by: the line is not a link.
                    <div className={CELLS}>
                      <LedgerCells row={row} dp={dp} />
                    </div>
                  )}
                  {/* The product of the row; a row that names none has no action. */}
                  {product !== undefined && (
                    <span className="pr-2 whitespace-nowrap" data-flow-cell="">
                      <FlowLink target={{ product }} />
                    </span>
                  )}
                </li>
              )
            })}
          </ul>
        </section>
      ))}
    </div>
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

  // An in-app link that lands on Ledgers moves keyboard focus to the totals
  // (spec 60 §In-app links). The request is taken once.
  const regionRef = useRef<HTMLElement | null>(null)
  useEffect(() => {
    if (session.consumeFocus('books-ledgers')) regionRef.current?.focus()
  })

  let empty: string | null = null
  if (!rows.length) empty = '(no postings yet)'
  else if (!groups.length) empty = `(no postings for ${scope})`

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-3">
        <ScopeSelect label="Product" value={scope} options={options} onChange={(value) => session.setScope(SCOPE_KEY, value)} />
        <span className="tone-muted text-xs" data-testid="ledgers-note">
          Running totals since tick 0, from the snapshot. Not limited by the history window. A product heading or a
          ledger row opens its movements; Open in Flows opens the product of the row in Flows.
        </span>
      </div>
      <section
        ref={regionRef}
        role="region"
        aria-label="Ledger totals"
        tabIndex={0}
        className="panel min-h-32 flex-1 overflow-auto p-2"
      >
        {empty !== null ? <p className="tone-muted m-0 text-xs">{empty}</p> : <LedgerTable groups={groups} dp={state.amountScaleDp} />}
      </section>
    </div>
  )
}

/**
 * Books (spec 60 View C, §Sub-tabs): Ledgers shows the snapshot's ledger
 * totals; Movements is the windowed list of `posting_entry_event` and
 * `settlement_resolution_event` with Older / Live, the movement filters of
 * handoff 94 and the detail pane. The active sub-tab lives in the session
 * store, so it survives leaving the section and clears on a world reset.
 */
export function Books() {
  const session = useSession()
  const tab = useSessionState().ui.subtab.books
  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <SubTabs label="Books sub-tabs" tabs={TABS} active={tab} onChange={(id) => session.setSubtab('books', id)} />
      <div role="tabpanel" aria-label={TAB_LABELS[tab]} className="min-h-0 flex-1">
        {tab === 'ledgers' ? <Ledgers /> : <LogSection log="books" label="Books movements" filterView="books" focusTarget="books-movements" links />}
      </div>
    </div>
  )
}
