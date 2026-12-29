import { memo, useCallback, useId, useLayoutEffect, useRef } from 'react'
import type { KeyboardEvent, MutableRefObject } from 'react'
import type { Tone } from '../types'

export interface ListItem<K extends string | number> {
  key: K
  text: string
  tone?: Tone
}

interface Props<K extends string | number> {
  /** Accessible name of the list. */
  label: string
  items: ListItem<K>[]
  selectedKey: K | null
  onSelect: (key: K) => void
  /** Shown instead of rows when the list is empty. */
  placeholder: string
  /** Keep the newest line in view while the operator is at the end (logs). */
  followEnd?: boolean
  /** Receives the list element, for a section that must move focus to it. */
  listRef?: MutableRefObject<HTMLDivElement | null>
}

/** Distance from the end, in px, still read as "at the end": rounding only. */
const END_MARGIN_PX = 2

interface RowProps {
  id: string
  rowKey: string | number
  text: string
  tone: Tone
  selected: boolean
  /** One stable function for every row, so an unchanged row is not rendered again. */
  onPick: (key: string | number) => void
}

const Row = memo(function Row({ id, rowKey, text, tone, selected, onPick }: RowProps) {
  return (
    <div id={id} role="option" aria-selected={selected} className={`row tone-${tone}`} onClick={() => onPick(rowKey)}>
      {text}
    </div>
  )
})

/**
 * A selectable list: one row per item, one selected row. Mouse selects a row;
 * with focus on the list, Up / Down / Home / End move the selection. Rows
 * scroll vertically and overflow horizontally, so long ids are never cut.
 * Row text is rendered as a text node: payload text is never markup.
 */
export function SelectList<K extends string | number>({
  label,
  items,
  selectedKey,
  onSelect,
  placeholder,
  followEnd,
  listRef,
}: Props<K>) {
  const ref = useRef<HTMLDivElement | null>(null)
  const atEnd = useRef(true)
  // Focus stays on the list while the selection moves, so the list names its
  // active row for assistive technology (WAI-ARIA listbox pattern).
  const baseId = useId()
  // Spec 60 §Display rules, bounded work: a full list re-renders only the rows
  // that changed. The latest `onSelect` is read through a ref so the callback
  // handed to the rows never changes.
  const onSelectRef = useRef(onSelect)
  onSelectRef.current = onSelect
  const onPick = useCallback((key: string | number) => onSelectRef.current(key as K), [])
  const selectedIndex = selectedKey === null ? -1 : items.findIndex((item) => item.key === selectedKey)

  useLayoutEffect(() => {
    const el = ref.current
    if (el && followEnd && atEnd.current) el.scrollTop = el.scrollHeight
  })

  // Any real distance from the end stops the following: with a wider margin
  // the next line would scroll a row just selected near the top of the view
  // out of it.
  const measureEnd = () => {
    const el = ref.current
    if (el) atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < END_MARGIN_PX
  }

  const onKeyDown = (ev: KeyboardEvent<HTMLDivElement>) => {
    if (!items.length || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return
    const index = selectedIndex
    let next: number
    if (ev.key === 'ArrowDown') next = index < 0 ? 0 : Math.min(items.length - 1, index + 1)
    else if (ev.key === 'ArrowUp') next = index < 0 ? items.length - 1 : Math.max(0, index - 1)
    else if (ev.key === 'Home') next = 0
    else if (ev.key === 'End') next = items.length - 1
    else return
    ev.preventDefault()
    onSelect(items[next].key)
    const el = ref.current
    const row = el?.querySelectorAll<HTMLElement>('[role="option"]')[next]
    if (el && next === items.length - 1) {
      // The last row: go to the very end, past the list's own padding, so a
      // list that follows its end follows it again.
      el.scrollTop = el.scrollHeight
    } else if (row && typeof row.scrollIntoView === 'function') {
      row.scrollIntoView({ block: 'nearest' })
    }
    // The scroll event of this move is delivered after the next render, which
    // would still follow the end. Measure now.
    measureEnd()
  }

  return (
    <div
      ref={(el) => {
        ref.current = el
        if (listRef) listRef.current = el
      }}
      role="listbox"
      aria-label={label}
      aria-activedescendant={selectedIndex >= 0 ? `${baseId}-${selectedIndex}` : undefined}
      tabIndex={0}
      onKeyDown={onKeyDown}
      onScroll={measureEnd}
      className="panel h-full min-h-32 overflow-auto py-1 text-xs"
    >
      {items.length === 0 ? (
        <p className="tone-muted m-0 px-2">{placeholder}</p>
      ) : (
        <div className="w-max min-w-full">
          {items.map((item, index) => (
            <Row
              key={item.key}
              id={`${baseId}-${index}`}
              rowKey={item.key}
              text={item.text}
              tone={item.tone ?? 'text'}
              selected={item.key === selectedKey}
              onPick={onPick}
            />
          ))}
        </div>
      )}
    </div>
  )
}
