import { memo, useEffect, useMemo, useRef } from 'react'
import type { MouseEvent } from 'react'
import { FlowLink } from '../components/FlowLink'
import type { FlowLinkTarget } from '../components/FlowLink'
import { IdLink } from '../components/IdLink'
import type { IdLinkKind } from '../components/IdLink'
import { LogSection } from '../components/LogSection'
import { ScopeSelect } from '../components/ScopeSelect'
import { SubTabs } from '../components/SubTabs'
import { fmtAmount, fmtCount } from '../format'
import { backingCashTarget, containerStatement, describeContainer, rowKey } from '../containers'
import type { ContainerDescription } from '../containers'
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
/** The row an in-app link asked Balances to show: a `rowKey` (handoff 96). */
const SCOPE_ROW = 'accountsRow'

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
    <>
      <span data-field={field}>
        {label}={String(value)}
      </span>{' '}
    </>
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
  // Spans, not a description list: the figures sit inside the row's button,
  // which may hold phrasing content only. The spaces keep the words apart in
  // the button's accessible name; a flex container does not render them.
  return (
    <>
      <span className={`flex gap-2 ${primary ? 'tone-text font-bold' : 'tone-muted text-xs'}`}>
        <span>{label}</span> <span data-testid={field}>{value}</span>
      </span>{' '}
    </>
  )
}

/** One piece of a kind statement: plain text, the kind word, or an id that is a link. */
interface StatementPart {
  text: string
  role?: 'word' | IdLinkKind
}

/**
 * The statement of a row (`containerStatement`), cut where its kind word and
 * its ids sit, so the text shown is that statement and nothing else (spec 60
 * §Container kinds). The holder of a claim or of an instrument balance may be
 * a Pop or a product, so it is a `holder` link, as is the Pop of cash in
 * hand; every other id is the product the row is kept on.
 * An id that is not where the statement is expected to carry it stays plain
 * text.
 */
function statementParts(d: ContainerDescription): StatementPart[] {
  const statement = containerStatement(d)
  const marks: { start: number; end: number; role: 'word' | IdLinkKind }[] = []
  if (!statement.startsWith(d.word)) return [{ text: statement }]
  marks.push({ start: 0, end: d.word.length, role: 'word' })

  const held = d.kind === 'claim' || d.kind === 'instrument_balance'
  const lead = held || d.kind === 'cash_in_hand' ? d.holderId : d.productId
  const head = `${d.word} of `
  if (lead !== null && statement.startsWith(head + lead)) {
    // The holder of a claim or instrument balance, and the Pop of cash in
    // hand, resolve as a holder: a Pop first, then a product (`openHolder`).
    const role: IdLinkKind = held || d.kind === 'cash_in_hand' ? 'holder' : 'product'
    marks.push({ start: head.length, end: head.length + lead.length, role })
  }
  if (held && d.productId !== null && statement.endsWith(`, held at ${d.productId}`)) {
    marks.push({ start: statement.length - d.productId.length, end: statement.length, role: 'product' })
  }

  const parts: StatementPart[] = []
  let at = 0
  for (const mark of marks) {
    if (mark.start < at) continue
    if (mark.start > at) parts.push({ text: statement.slice(at, mark.start) })
    parts.push({ text: statement.slice(mark.start, mark.end), role: mark.role })
    at = mark.end
  }
  if (at < statement.length) parts.push({ text: statement.slice(at) })
  return parts
}

/** One `Open in Flows` action of a row, with the id shown after the label
 *  when the row offers two. */
interface FlowAction {
  target: FlowLinkTarget
  id: string
}

/**
 * The `Open in Flows` actions of a row (spec 60 §Open in Flows, Accounts /
 * Balances): the product of the row, and the holder when that holder is a
 * Pop. The product of a cash-in-hand row is the Pop itself and that of the
 * `MAL` sink is `MAL`, so each offers that one node. A holder that is a
 * product (an issuer's claim at its custodian) has no holder action. A row
 * that names no product offers none for a product; its Pop holder, when it
 * names one, is still offered.
 */
function flowActions(d: ContainerDescription, snapshot: Snapshot | null): FlowAction[] {
  const actions: FlowAction[] = []
  if (d.productId !== null) {
    if (d.kind === 'cash_in_hand') return [{ target: { node: { kind: 'pop', id: d.productId } }, id: d.productId }]
    if (d.kind === 'mal_sink') actions.push({ target: { node: { kind: 'mal', id: d.productId } }, id: d.productId })
    else actions.push({ target: { product: d.productId }, id: d.productId })
  }
  const pops = snapshot?.pops
  if (d.holderId !== null && pops != null && Object.prototype.hasOwnProperty.call(pops, d.holderId)) {
    actions.push({ target: { node: { kind: 'pop', id: d.holderId } }, id: d.holderId })
  }
  return actions
}

interface KindLineProps {
  d: ContainerDescription
  marked: boolean
  /** Opens the cash row that backs the claim; absent when the row offers none. */
  onBackingCash?: () => void
  /** `Open in Flows` for the product of the row and for a holder that is a Pop. */
  flows: readonly FlowAction[]
}

/**
 * The kind of a row in words, with its ids as in-app links (spec 60
 * §Container kinds): the holder opens that Pop's World view, or Agents with
 * that product selected; the product the row is kept on, and the vendor that
 * owns it when the snapshot names one, open Agents; the `MAL` sink names
 * `MAL` as a party. A claim and an instrument balance offer `Backing cash`.
 * Last come the `Open in Flows` actions of the row; when the row offers two,
 * each shows the id it opens. A click on a link stops at the link (`IdLink`
 * and `FlowLink` do the same), so it does not also reach the row and open
 * Movements.
 */
function KindLine({ d, marked, onBackingCash, flows }: KindLineProps) {
  return (
    <div className="tone-muted px-1 pt-1" data-testid="container-kind" data-kind={d.kind}>
      {marked && (
        <span aria-hidden="true" className="tone-accent" data-testid="container-row-mark">
          {'\u25b6 '}
        </span>
      )}
      <span data-testid="container-statement">
        {statementParts(d).map((part, index) =>
          part.role === 'word' ? (
            <span key={index} className="tone-text font-bold" data-testid="container-kind-word">
              {part.text}
            </span>
          ) : part.role !== undefined ? (
            <IdLink key={index} id={part.text} kind={part.role} />
          ) : (
            <span key={index}>{part.text}</span>
          ),
        )}
      </span>
      {d.vendorId !== null && (
        <span data-testid="container-vendor">
          {' (vendor '}
          <IdLink id={d.vendorId} kind="party" />
          {')'}
        </span>
      )}
      {d.kind === 'mal_sink' && d.productId !== null && (
        <span data-testid="container-party">
          {' (party '}
          <IdLink id={d.productId} kind="party" />
          {')'}
        </span>
      )}
      {onBackingCash && (
        <>
          {' \u00b7 '}
          <button
            type="button"
            className="link"
            title="Open the cash row of this product that backs the balance"
            onClick={(event: MouseEvent) => {
              event.stopPropagation()
              onBackingCash()
            }}
          >
            Backing cash
          </button>
        </>
      )}
      {flows.map((action, index) => (
        <span key={index} data-testid="container-flow">
          {' \u00b7 '}
          <FlowLink target={action.target} suffix={flows.length > 1 ? action.id : undefined} />
        </span>
      ))}
    </div>
  )
}

interface ItemProps {
  row: ContainerRow
  snapshot: Snapshot | null
  dp: number
  scopedPop: string | null
  /** The stored Pop scope of Balances, as `ui.scope` holds it. */
  popScope: string | undefined
  /** The row an in-app link asked Balances to show. */
  marked: boolean
}

/**
 * One container row (spec 60 View D). The authoritative `current_balance` is
 * the primary figure. `movement_net` is a diagnostic total of transfers and is
 * labelled as such, apart from the balance. Every field is shown only when the
 * snapshot row carries it (ADR-0009 decision 11).
 *
 * The row states its kind in words on a line of its own, whose ids are links
 * (spec 60 §Container kinds, handoff 96). Under it, the row's button is the
 * in-app link to Accounts / Movements (spec 60 §In-app links, Accounts):
 * product and container of the row, holder when the row names one in `pop_id`
 * or `holder_id`, claim when it carries `claim_ref`. A row that names no
 * holder takes the Pop that Balances is scoped to. The kind line and the
 * button are siblings, so no control sits inside another. A click anywhere
 * else on the row opens Movements too; a link on the kind line does not.
 */
function ContainerItem({ row, snapshot, dp, scopedPop, popScope, marked }: ItemProps) {
  const session = useSession()
  const kind = useMemo(() => describeContainer(row, snapshot), [row, snapshot])
  const flows = useMemo(() => flowActions(kind, snapshot), [kind, snapshot])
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
  const product = text(row.product_id) ?? undefined
  const container = text(row.container_ref) ?? undefined
  const linked = product !== undefined || container !== undefined
  const openMovements = () =>
    session.openAccountsMovements({
      product,
      container,
      holder: text(row.pop_id) ?? text(row.holder_id) ?? scopedPop ?? undefined,
      claim: text(row.claim_ref) ?? undefined,
    })
  // Backing cash (spec 60): Balances on the same product, on the row of that
  // product with no holder that is not a sink. The Pop selector is left as
  // the operator set it: the cash row names no Pop, so it is shown either way.
  const backed = kind.kind === 'claim' || kind.kind === 'instrument_balance' ? kind.productId : null
  const openBackingCash =
    backed !== null
      ? () => session.openBalancesRow({ ...backingCashTarget(snapshot, backed), popId: popScope })
      : undefined
  const body = (
    <>
      {present(row.path) && (
        <span className="block whitespace-pre" data-field="path">
          {String(row.path)}
        </span>
      )}{' '}
      <span className="tone-muted flex flex-wrap gap-x-3 pl-4 text-xs">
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
      </span>{' '}
      <span className="flex flex-wrap items-baseline gap-x-6 pl-4">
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
      </span>
    </>
  )
  return (
    // The side padding keeps the focus ring of the row inside the scroll area.
    // The left border is the mark of the row a link asked for; it is always
    // there, transparent, so marking a row does not move its text.
    <li
      className={`border-t border-l-4 border-[var(--color-border)] px-1 ${
        marked ? 'border-l-[var(--color-accent)]' : 'border-l-transparent'
      } ${linked ? 'cursor-pointer' : ''}`}
      data-testid="container-row"
      aria-current={marked ? 'true' : undefined}
      onClick={linked ? openMovements : undefined}
    >
      <KindLine d={kind} marked={marked} onBackingCash={openBackingCash} flows={flows} />
      {linked ? (
        <button
          type="button"
          className="block w-full cursor-pointer border-0 bg-transparent px-1 py-1 text-left hover:bg-[var(--color-border)]"
          title="Open the movements of this container"
          data-row-link="movements"
          onClick={(event: MouseEvent) => {
            // The row would open Movements a second time.
            event.stopPropagation()
            openMovements()
          }}
        >
          {body}
        </button>
      ) : (
        // Nothing to filter Movements by: the row is not a link.
        <div className="px-1 py-1">{body}</div>
      )}
    </li>
  )
}

/**
 * One React key per row, kept by the row when another row appears before it.
 * A container row is a button (spec 60 §In-app links): a key made of the
 * row's position would rebuild the button under the operator's focus each
 * time a new container sorts above it (spec 60 §Display rules, Stable lists).
 * Rows that share an identity are told apart by their order among themselves.
 */
function rowKeys(rows: readonly ContainerRow[]): string[] {
  const seen = new Map<string, number>()
  return rows.map((row) => {
    const id = [row.container_ref, row.pop_id, row.holder_id, row.claim_ref, row.path].map(String).join('\u0000')
    const nth = seen.get(id) ?? 0
    seen.set(id, nth + 1)
    return `${id}\u0000${nth}`
  })
}

interface TreeProps {
  rows: readonly ContainerRow[]
  product: string
  /** `SCOPE_ALL`, or one Pop id when the product has Pop-scoped rows. */
  pop: string
  /** The Pop ids of the snapshot: tells a Pop's claim row from an issuer's. */
  pops: ReadonlySet<string>
  /** The snapshot the rows come from: the kind of a row is read from it. */
  snapshot: Snapshot | null
  /** The stored Pop scope, as `ui.scope` holds it. */
  popScope: string | undefined
  /** `rowKey` of the row an in-app link asked for, when one did. */
  target: string | undefined
  dp: number
}

/**
 * The container hierarchy for the selected scope, grouped by product and
 * sorted by path. Memoized on the snapshot's rows, so stream events that
 * carry no snapshot do no work here (spec 60 §Display rules, Once per tick).
 * A product heading is an in-app link to that product's movements. The row an
 * in-app link asked for is marked while the scope shows it; a row the scope
 * hides, or one that left the snapshot, marks nothing.
 */
const ContainerTree = memo(function ContainerTree({ rows, product, pop, pops, snapshot, popScope, target, dp }: TreeProps) {
  const session = useSession()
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
      .map(([id, list]) => {
        const sorted = list.sort((a, b) => order(path(a), path(b)))
        return { id, rows: sorted, keys: rowKeys(sorted) }
      })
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
          <h3 className="tone-accent m-0 px-2 py-1 text-sm font-bold">
            {group.id ? (
              <button
                type="button"
                className="link"
                title="Open the movements of this product"
                onClick={() => session.openAccountsMovements({ product: group.id })}
              >
                {group.id}
              </button>
            ) : (
              '(no product_id)'
            )}
          </h3>
          <ul className="m-0 list-none p-0">
            {group.rows.map((row, index) => (
              <ContainerItem
                key={group.keys[index]}
                row={row}
                snapshot={snapshot}
                dp={dp}
                scopedPop={pop !== SCOPE_ALL ? pop : null}
                popScope={popScope}
                marked={target !== undefined && rowKey(row) === target}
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
 * The kind of each row is stated from the snapshot (spec 60 §Container kinds).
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

  // An in-app link that lands on Balances moves keyboard focus to the
  // containers (spec 60 §In-app links). A link that names one row (spec 60
  // §Container kinds) brings that row into view and puts focus on its
  // Movements button. The request is taken once.
  const regionRef = useRef<HTMLElement | null>(null)
  useEffect(() => {
    if (!session.consumeFocus('accounts-balances')) return
    const region = regionRef.current
    const row = region?.querySelector<HTMLElement>('li[aria-current="true"]') ?? null
    const link = row?.querySelector<HTMLElement>('button[data-row-link]') ?? null
    if (row === null || link === null) {
      region?.focus()
      return
    }
    if (typeof row.scrollIntoView === 'function') row.scrollIntoView({ block: 'nearest' })
    link.focus()
  })

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-4">
        <ScopeSelect
          label="Product"
          value={product}
          options={productOptions}
          // The session drops the marked row with either selector: the
          // operator who changes the scope has moved on from the link.
          onChange={(value) => session.setScope(SCOPE_PRODUCT, value)}
        />
        {hasPopScope && (
          <ScopeSelect label="Pop" value={pop} options={popOptions} onChange={(value) => session.setScope(SCOPE_POP, value)} />
        )}
      </div>
      <p className="tone-muted m-0 text-xs">
        Each row states its kind. Current balance is the authoritative balance of the snapshot. Movement net is a
        diagnostic total of transfers and is not the balance. A product heading or a container row opens its movements;
        an id on the kind line opens its World view; Open in Flows opens the product of the row, or the Pop that holds
        it, in Flows.
      </p>
      <section
        ref={regionRef}
        role="region"
        aria-label="Container balances"
        tabIndex={0}
        className="panel min-h-32 flex-1 overflow-auto text-xs"
      >
        <ContainerTree
          rows={rows}
          product={product}
          pop={pop}
          pops={pops}
          snapshot={snapshot}
          popScope={state.ui.scope[SCOPE_POP]}
          target={state.ui.scope[SCOPE_ROW]}
          dp={state.amountScaleDp}
        />
      </section>
    </div>
  )
}

/**
 * Accounts (spec 60 View D; handoff 93 criterion 10). Balances shows the
 * snapshot's containers; Movements is the windowed `value_transfer_event`
 * list with Older / Live, the movement filters of handoff 94 and its detail
 * pane.
 */
export function Accounts() {
  const session = useSession()
  const tab = useSessionState().ui.subtab.accounts
  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <SubTabs label="Accounts sub-tabs" tabs={TABS} active={tab} onChange={(id) => session.setSubtab('accounts', id)} />
      {/* Only the active sub-tab is rendered: the other is hidden, not scrolled away. */}
      <div role="tabpanel" aria-label={TAB_LABELS[tab]} className="min-h-0 flex-1">
        {tab === 'balances' ? <Balances /> : <LogSection log="accounts" label="Accounts movements" filterView="accounts" focusTarget="accounts-movements" links />}
      </div>
    </div>
  )
}
