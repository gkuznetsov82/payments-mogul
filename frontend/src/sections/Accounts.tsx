import { memo, useMemo } from 'react'
import { LogSection } from '../components/LogSection'
import { ScopeSelect } from '../components/ScopeSelect'
import { SubTabs } from '../components/SubTabs'
import { fmtAmount, fmtCount } from '../format'
import { SUBTABS } from '../nav'
import { SCOPE_ALL, productIds, resolveScope } from '../scope'
import { useScope } from '../useScope'
import type { Option } from '../scope'
import { useSession, useSessionState } from '../session/context'
import type { AccountsTab, ContainerRow, Snapshot } from '../types'

const TAB_LABELS: Record<AccountsTab, string> = { balances: 'Balances', movements: 'Movements' }
const TABS = SUBTABS.accounts.map((id) => ({ id, label: TAB_LABELS[id] }))

/** Scope keys in `state.ui.scope`. A world reset clears them (spec 60 §Sub-tabs). */
const SCOPE_PRODUCT = 'accountsProduct'
const SCOPE_POP = 'accountsPop'

function text(value: unknown): string | null {
  return typeof value === 'string' && value ? value : null
}

function present(value: unknown): boolean {
  return value !== undefined && value !== null
}

function rowsOf(snapshot: Snapshot | null): ContainerRow[] {
  const rows = snapshot?.containers
  return Array.isArray(rows) ? rows.filter((row) => typeof row === 'object' && row !== null) : []
}

/**
 * Product options: every product of the snapshot's vendors, united with every
 * `containers[].product_id`. The built-in containers of a Pop and of `MAL`
 * are carried as products of their own (spec 52 §Money storage), so they are
 * options only because the snapshot names them.
 */
function accountIds(snapshot: Snapshot | null, rows: readonly ContainerRow[]): string[] {
  const ids = new Set(productIds(snapshot))
  for (const row of rows) {
    const id = text(row.product_id)
    if (id !== null) ids.add(id)
  }
  return [...ids].sort()
}

/**
 * The Pop a container row names, or null when it names none (spec 60 §Scope
 * selectors; spec 52 §Money storage). A Pop row carries `pop_id`. A claim row
 * names its holder in `holder_id`: the row is a Pop's when that id is a Pop of
 * the snapshot. An issuer claim row names an instrument as `holder_id`, so it
 * names no Pop.
 */
function popOf(row: ContainerRow, pops: ReadonlySet<string>): string | null {
  const pop = text(row.pop_id)
  if (pop !== null) return pop
  const holder = text(row.holder_id)
  return holder !== null && pops.has(holder) ? holder : null
}

/** Pop ids that have a row on one product, sorted (spec 60 §Scope selectors). */
function popIdsOn(rows: readonly ContainerRow[], productId: string, pops: ReadonlySet<string>): string[] {
  const ids = new Set<string>()
  for (const row of rows) {
    const pop = popOf(row, pops)
    if (row.product_id === productId && pop !== null) ids.add(pop)
  }
  return [...ids].sort()
}

function Tag({ field, label, value }: { field: string; label: string; value: unknown }) {
  if (!present(value) || value === '') return null
  return (
    <span data-field={field}>
      {label}={String(value)}
    </span>
  )
}

function Figure({
  field,
  label,
  value,
  primary,
}: {
  field: string
  label: string
  value: string
  primary?: boolean
}) {
  return (
    <div className={`flex gap-2 ${primary ? 'tone-text font-bold' : 'tone-muted text-xs'}`}>
      <dt>{label}</dt>
      <dd className="m-0" data-testid={field}>
        {value}
      </dd>
    </div>
  )
}

/**
 * One container row (spec 60 View D). The authoritative `current_balance` is
 * the primary figure. `movement_net` is a diagnostic total of transfers and is
 * labelled as such, apart from the balance. Every field is shown only when the
 * snapshot row carries it (ADR-0009 decision 11).
 */
function ContainerItem({ row, dp }: { row: ContainerRow; dp: number }) {
  const currency = text(row.currency)
  const amount = (value: unknown) => fmtAmount(value, dp, currency)
  const movement = [
    present(row.movement_net) ? amount(row.movement_net) : null,
    present(row.movement_count) ? `n=${fmtCount(row.movement_count)}` : null,
  ].filter((part) => part !== null)
  const scheduled = [
    present(row.scheduled_total) ? amount(row.scheduled_total) : null,
    present(row.scheduled_count) ? `n=${fmtCount(row.scheduled_count)}` : null,
  ].filter((part) => part !== null)
  return (
    <li className="border-t border-[var(--color-border)] px-2 py-1" data-testid="container-row">
      {present(row.path) && (
        <div className="whitespace-pre" data-field="path">
          {String(row.path)}
        </div>
      )}
      <div className="tone-muted flex flex-wrap gap-x-3 pl-4 text-xs">
        <Tag field="container_ref" label="ref" value={row.container_ref} />
        <Tag field="pop_id" label="pop" value={row.pop_id} />
        <Tag field="holder_id" label="holder" value={row.holder_id} />
        <Tag field="claim_ref" label="claim" value={row.claim_ref} />
        <Tag field="agent_id" label="agent" value={row.agent_id} />
        {row.is_sink === true && (
          <span data-field="is_sink" className="tone-warning">
            sink
          </span>
        )}
      </div>
      <dl className="m-0 flex flex-wrap items-baseline gap-x-6 pl-4">
        {present(row.current_balance) && (
          <Figure field="current-balance" label="Current balance" value={amount(row.current_balance)} primary />
        )}
        {movement.length > 0 && (
          <Figure field="movement-net" label="Movement net (diagnostic total)" value={movement.join(' · ')} />
        )}
        {present(row.opening_balance) && (
          <Figure field="opening-balance" label="Opening balance" value={amount(row.opening_balance)} />
        )}
        {scheduled.length > 0 && <Figure field="scheduled" label="Scheduled" value={scheduled.join(' · ')} />}
      </dl>
    </li>
  )
}

interface TreeProps {
  rows: readonly ContainerRow[]
  product: string
  /** `SCOPE_ALL`, or one Pop id when the product has Pop-scoped rows. */
  pop: string
  /** The Pop ids of the snapshot: tells a Pop's claim row from an issuer's. */
  pops: ReadonlySet<string>
  dp: number
}

/**
 * The container hierarchy for the selected scope, grouped by product and
 * sorted by path. Memoized on the snapshot's rows, so stream events that
 * carry no snapshot do no work here (spec 60 §Display rules, Once per tick).
 */
const ContainerTree = memo(function ContainerTree({ rows, product, pop, pops, dp }: TreeProps) {
  const groups = useMemo(() => {
    const byProduct = new Map<string, ContainerRow[]>()
    for (const row of rows) {
      const id = text(row.product_id) ?? ''
      if (product !== SCOPE_ALL) {
        if (id !== product) continue
        // One Pop: rows whose `pop_id` or `holder_id` is that Pop, and rows
        // that name no Pop (an issuer claim row stays visible). Another Pop's
        // row is hidden.
        const rowPop = popOf(row, pops)
        if (pop !== SCOPE_ALL && rowPop !== null && rowPop !== pop) continue
      }
      const list = byProduct.get(id)
      if (list) list.push(row)
      else byProduct.set(id, [row])
    }
    const path = (row: ContainerRow) => (typeof row.path === 'string' ? row.path : '')
    const order = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0)
    return [...byProduct.entries()]
      .sort(([a], [b]) => order(a, b))
      .map(([id, list]) => ({ id, rows: list.sort((a, b) => order(path(a), path(b))) }))
  }, [rows, product, pop, pops])

  if (rows.length === 0) return <p className="tone-muted m-0 p-2">(no containers yet)</p>
  if (groups.length === 0) {
    return (
      <p className="tone-muted m-0 p-2">
        (no containers for {product}
        {pop !== SCOPE_ALL ? ` / ${pop}` : ''})
      </p>
    )
  }
  return (
    <div className="w-max min-w-full">
      {groups.map((group) => (
        <section key={group.id} aria-label={`Containers of ${group.id}`} className="pb-2">
          <h3 className="tone-accent m-0 px-2 py-1 text-sm font-bold">{group.id || '(no product_id)'}</h3>
          <ul className="m-0 list-none p-0">
            {group.rows.map((row, index) => (
              <ContainerItem
                key={`${String(row.container_ref)}|${String(row.pop_id)}|${String(row.holder_id)}|${String(row.claim_ref)}|${String(row.path)}|${index}`}
                row={row}
                dp={dp}
              />
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
})

/**
 * Accounts / Balances (spec 60 §Scope selectors, §Books and Accounts). Rows,
 * balances and movement totals are those of `snapshot.containers[]`; nothing
 * is accumulated from events (criterion 15). A scope selector hides rows.
 */
function Balances() {
  const session = useSession()
  const state = useSessionState()
  const snapshot = state.snapshot

  const { rows, productOptions, firstProduct, pops } = useMemo(() => {
    const all = rowsOf(snapshot)
    const ids = accountIds(snapshot, all)
    const options: Option[] = [{ value: SCOPE_ALL, label: 'All' }, ...ids.map((id) => ({ value: id, label: id }))]
    return { rows: all, productOptions: options, firstProduct: ids[0], pops: new Set(Object.keys(snapshot?.pops ?? {})) }
  }, [snapshot])

  // Default: the first product id in sort order; a value that left the
  // snapshot moves to that default.
  const [product] = useScope(SCOPE_PRODUCT, productOptions, firstProduct)

  const popOptions = useMemo<Option[]>(() => {
    if (product === SCOPE_ALL) return []
    const ids = popIdsOn(rows, product, pops)
    if (ids.length === 0) return []
    return [{ value: SCOPE_ALL, label: 'All Pops' }, ...ids.map((id) => ({ value: id, label: id }))]
  }, [rows, product, pops])

  // A product with no Pop-scoped row has no second selector. Default: the
  // first Pop id that has a row on that product.
  const hasPopScope = popOptions.length > 0
  const pop = hasPopScope ? resolveScope(state.ui.scope[SCOPE_POP], popOptions, popOptions[1].value) : SCOPE_ALL

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-4">
        <ScopeSelect
          label="Product"
          value={product}
          options={productOptions}
          onChange={(value) => session.setScope(SCOPE_PRODUCT, value)}
        />
        {hasPopScope && (
          <ScopeSelect label="Pop" value={pop} options={popOptions} onChange={(value) => session.setScope(SCOPE_POP, value)} />
        )}
      </div>
      <p className="tone-muted m-0 text-xs">
        Current balance is the authoritative balance of the snapshot. Movement net is a diagnostic total of transfers
        and is not the balance.
      </p>
      <section
        role="region"
        aria-label="Container balances"
        tabIndex={0}
        className="panel min-h-32 flex-1 overflow-auto text-xs"
      >
        <ContainerTree rows={rows} product={product} pop={pop} pops={pops} dp={state.amountScaleDp} />
      </section>
    </div>
  )
}

/**
 * Accounts (spec 60 View D; handoff 93 criterion 10). Balances shows the
 * snapshot's containers; Movements is the windowed `value_transfer_event`
 * list with Older / Live and its detail pane.
 */
export function Accounts() {
  const session = useSession()
  const tab = useSessionState().ui.subtab.accounts
  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <SubTabs label="Accounts sub-tabs" tabs={TABS} active={tab} onChange={(id) => session.setSubtab('accounts', id)} />
      {/* Only the active sub-tab is rendered: the other is hidden, not scrolled away. */}
      <div role="tabpanel" aria-label={TAB_LABELS[tab]} className="min-h-0 flex-1">
        {tab === 'balances' ? <Balances /> : <LogSection log="accounts" label="Accounts movements" />}
      </div>
    </div>
  )
}
