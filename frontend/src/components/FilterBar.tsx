import { memo, useMemo, useRef } from 'react'
import { SCOPE_ALL } from '../scope'
import { filterOptionsFor, filterSelectors, heldFilterValues, isTickInput, readFilters } from '../filters'
import type { FilterRow, FilterView, HeldValues } from '../filters'
import { useSession, useSessionState } from '../session/context'
import { ScopeSelect } from './ScopeSelect'

interface Props {
  view: FilterView
  /** The rows the view holds: selector options are built from them. */
  rows: readonly FilterRow[]
  /** Accessible name of the bar, e.g. "Pipeline filters". */
  label: string
  /** Selector keys the view renders itself (none by default). */
  omit?: readonly string[]
}

interface SelectorProps {
  view: FilterView
  filter: string
  label: string
  value: string
  /** What the held rows and the snapshot offer for this selector. */
  held: readonly string[]
}

/**
 * One selector of the bar. It is rendered again only when its own value or
 * its own held values change: a root-intent selector can list one option per
 * held line, and neither a key typed in the text box nor a new line that
 * brings no new value may rebuild it (spec 60 §Display rules, bounded work).
 */
const FilterSelect = memo(function FilterSelect({ view, filter, label, value, held }: SelectorProps) {
  const session = useSession()
  const options = useMemo(() => filterOptionsFor(view, filter, held, value), [view, filter, held, value])
  return (
    <ScopeSelect
      label={label}
      value={value}
      options={options}
      onChange={(next) => session.setFilter(view, filter, next === SCOPE_ALL ? undefined : next)}
    />
  )
})

function sameValues(a: readonly string[] | undefined, b: readonly string[]): boolean {
  return a !== undefined && a.length === b.length && a.every((value, i) => value === b[i])
}

interface TickProps {
  view: FilterView
  bound: 'tickFrom' | 'tickTo'
  label: string
  value: number | null
}

/**
 * One tick bound. A tick is a non-negative integer: an input that is not
 * (a sign, a fraction, an exponent) is refused, typed or pasted, and the box
 * returns to the bound the list is filtered by. Emptying the box removes the
 * bound.
 */
function TickInput({ view, bound, label, value }: TickProps) {
  const session = useSession()
  const shown = value === null ? '' : String(value)
  return (
    <label className="flex items-center gap-2">
      <span className="tone-muted">{label}</span>
      <input
        type="number"
        min={0}
        step={1}
        inputMode="numeric"
        aria-label={label}
        className="select w-20"
        value={shown}
        onKeyDown={(ev) => {
          // A number box takes a sign, a point and an exponent from the
          // keyboard. A tick has none, so those keys type nothing.
          if (ev.key.length === 1 && !/\d/.test(ev.key) && !ev.ctrlKey && !ev.metaKey && !ev.altKey) ev.preventDefault()
        }}
        onChange={(ev) => {
          const box = ev.target
          // A number box reports a text that is no number ("5-", "1e") as an
          // empty value with `badInput` set. That is not the operator emptying
          // the box, so it must not remove the bound.
          if (box.validity.badInput || !isTickInput(box.value)) {
            box.value = shown
            return
          }
          session.setFilter(view, bound, box.value)
        }}
      />
    </label>
  )
}

/**
 * The filter bar of one view (spec 60 §Web client filters and World layout,
 * Filter rules): the view's selectors, tick from / tick to, a text box and
 * Clear filters. It sits above the list and wraps. Every value lives in the
 * session, so it survives leaving the section and is cleared by a world reset.
 * A filter change is client-local: it issues no request and stays available
 * while no stream is live.
 */
export function FilterBar({ view, rows, label, omit }: Props) {
  const session = useSession()
  const state = useSessionState()
  const scope = state.ui.scope
  const values = useMemo(() => readFilters(scope, view), [scope, view])
  // The one walk over every held row: kept until the rows or the snapshot change.
  const walked = useMemo(() => heldFilterValues(view, rows, state.snapshot), [view, rows, state.snapshot])
  // A selector whose values did not change keeps the list it had, so most
  // selectors are untouched by a new line.
  const kept = useRef<{ view: FilterView; held: HeldValues } | null>(null)
  const held = useMemo(() => {
    const before = kept.current?.view === view ? kept.current.held : {}
    const out: HeldValues = {}
    for (const [key, values] of Object.entries(walked)) out[key] = sameValues(before[key], values) ? before[key] : values
    return out
  }, [view, walked])
  kept.current = { view, held }
  const barRef = useRef<HTMLDivElement | null>(null)

  const clear = () => {
    // Clear filters disables itself, and a disabled button drops keyboard
    // focus to the page: focus moves to the first filter of the bar instead.
    barRef.current?.querySelector<HTMLElement>('select, input')?.focus()
    session.clearFilters(view)
  }

  return (
    <div ref={barRef} role="group" aria-label={label} className="flex flex-wrap items-center gap-x-3 gap-y-1">
      {filterSelectors(view)
        .filter((def) => !omit?.includes(def.key))
        .map((def) => (
          <FilterSelect key={def.key} view={view} filter={def.key} label={def.label} value={values.selectors[def.key]} held={held[def.key]} />
        ))}
      <TickInput view={view} bound="tickFrom" label="Tick from" value={values.tickFrom} />
      <TickInput view={view} bound="tickTo" label="Tick to" value={values.tickTo} />
      <label className="flex items-center gap-2">
        <span className="tone-muted">Text</span>
        <input
          type="search"
          aria-label="Text"
          className="select w-48"
          value={values.text}
          onChange={(ev) => session.setFilter(view, 'text', ev.target.value)}
        />
      </label>
      <button type="button" className="btn" disabled={!values.active} onClick={clear}>
        Clear filters
      </button>
    </div>
  )
}
