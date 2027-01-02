import { useEffect, useId, useMemo, useRef } from 'react'
import { matchRow, readFilters } from '../filters'
import type { FilterView } from '../filters'
import { LOG_TITLES, NO_EVENT_PAYLOAD } from '../format'
import { useSession, useSessionState } from '../session/context'
import { olderState } from '../session/session'
import type { FocusTarget, LogId } from '../types'
import { DetailPane } from './DetailPane'
import { FilterBar } from './FilterBar'
import { FlowLink } from './FlowLink'
import { SelectList } from './SelectList'

interface Props {
  log: LogId
  /** Accessible name of the list, e.g. "Pipeline events". */
  label: string
  /** The view's filters (handoff 94). Each windowed list has one. */
  filterView: FilterView
  /** An in-app link that lands here moves keyboard focus to the list. */
  focusTarget?: FocusTarget
  /** Party, product and invoice ids of the detail pane are links. */
  links?: boolean
  /** Offers `Open in Flows` for the product of the selected line, above the
   *  detail pane (spec 60 §Open in Flows: Pipeline, the selected intent). */
  flowProduct?: boolean
}

/**
 * One windowed list with its Older / Live controls and its detail pane
 * (spec 60 §TUI history window, Stage 3; §Selected-row detail). Used by
 * Pipeline, Books / Movements, Accounts / Movements and Logs.
 */
export function LogSection({ log, label, filterView, focusTarget, links, flowProduct }: Props) {
  const session = useSession()
  const state = useSessionState()
  const entries = state.logs[log]
  const selectedId = state.ui.selected[log]
  const older = olderState(state, log)
  const busy = state.older[log].busy
  const title = LOG_TITLES[log]

  // Filters hide rows of the list the session holds, Older blocks included.
  // They never query the server and never change what is held (spec 60
  // §Web client filters and World layout, Filter rules).
  // Kept until a scope value changes, so a render caused by anything else
  // (a snapshot, a countdown) does not match every held line again.
  const scope = state.ui.scope
  const filters = useMemo(() => readFilters(scope, filterView), [scope, filterView])
  const shown = useMemo(
    () => (filters.active ? entries.filter((e) => matchRow(filterView, e, filters)) : entries),
    [entries, filterView, filters],
  )
  const items = useMemo(() => shown.map((e) => ({ key: e.id, text: `${e.ts} ${e.text}`, tone: e.tone })), [shown])
  // A selected row hidden by a filter shows as no selection; the stored
  // selection returns when the row is shown again (spec 60 §Selected-row detail).
  const selected = selectedId === null ? undefined : shown.find((e) => e.id === selectedId)

  const listRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (focusTarget && session.consumeFocus(focusTarget)) listRef.current?.focus()
  })

  // The product the selected line names, when it names one.
  const flowNote = useId()
  const named = selected?.data?.product_id
  const productId = typeof named === 'string' && named !== '' ? named : null

  const detail = (
    <DetailPane
      label={`${title} detail`}
      title={selected ? (selected.event ?? selected.text) : null}
      record={selected?.event ? selected.data : undefined}
      notice={selected && !selected.event ? NO_EVENT_PAYLOAD : undefined}
      links={links}
    />
  )

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="btn"
          // While its own fetch runs the button is only aria-disabled: a native
          // disabled button drops keyboard focus to the page, and the operator
          // pressing Older again after the fetch would have to tab back to it.
          disabled={!older.enabled && !busy}
          aria-disabled={busy || undefined}
          onClick={() => {
            if (!busy) void session.older(log)
          }}
        >
          Older
        </button>
        <button type="button" className="btn" onClick={() => session.live(log)}>
          Live
        </button>
        <span className="tone-muted" data-testid={`older-note-${log}`}>
          {older.note}
        </span>
      </div>
      <p className="tone-muted m-0 text-xs" data-testid={`window-note-${log}`}>
        {title} holds the last {state.historyTicks} ticks, at most {state.lineCap} lines; older entries are not held.
      </p>
      <FilterBar view={filterView} rows={entries} label={`${title} filters`} />
      {filters.active && (
        <p className="tone-muted m-0 text-xs" data-testid={`filter-note-${log}`}>
          Filters show {shown.length} of {entries.length} held lines. Totals are not affected.
        </p>
      )}
      <div className="grid min-h-0 flex-1 grid-rows-[minmax(8rem,3fr)_minmax(6rem,2fr)] gap-2">
        <SelectList
          label={label}
          items={items}
          selectedKey={selected ? selected.id : null}
          onSelect={(id) => session.select(log, id)}
          placeholder={entries.length && filters.active ? '(no held line matches the filters)' : '(no lines in the window)'}
          followEnd
          listRef={listRef}
        />
        {flowProduct ? (
          <div className="flex min-h-0 flex-col gap-1">
            {/* Always there, so the pane under it does not move and a button
                that holds keyboard focus is not removed when the selected
                line leaves the window: with nothing to open it is blocked,
                and the text beside it says why. */}
            <div role="group" aria-label={`${title} selected line`} className="flex flex-wrap items-center gap-2 text-xs">
              <span id={flowNote} className="tone-muted [overflow-wrap:anywhere]" data-testid={`flow-product-${log}`}>
                {productId !== null
                  ? `Product of the selected line: ${productId}`
                  : selected
                    ? 'The selected line names no product.'
                    : 'No line selected.'}
              </span>
              <FlowLink
                target={productId !== null ? { product: productId } : null}
                describedBy={productId !== null ? undefined : flowNote}
              />
            </div>
            <div className="min-h-0 flex-1">{detail}</div>
          </div>
        ) : (
          detail
        )}
      </div>
    </div>
  )
}
