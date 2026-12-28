import { memo, useLayoutEffect, useRef } from 'react'
import type { KeyboardEvent } from 'react'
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
}

interface RowProps {
  text: string
  tone: Tone
  selected: boolean
  onClick: () => void
}

const Row = memo(function Row({ text, tone, selected, onClick }: RowProps) {
  return (
    <div role="option" aria-selected={selected} className={`row tone-${tone}`} onClick={onClick}>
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
export function SelectList<K extends string | number>({ label, items, selectedKey, onSelect, placeholder, followEnd }: Props<K>) {
  const ref = useRef<HTMLDivElement>(null)
  const atEnd = useRef(true)

  useLayoutEffect(() => {
    const el = ref.current
    if (el && followEnd && atEnd.current) el.scrollTop = el.scrollHeight
  })

  const onScroll = () => {
    const el = ref.current
    if (el) atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24
  }

  const onKeyDown = (ev: KeyboardEvent<HTMLDivElement>) => {
    if (!items.length || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return
    const index = items.findIndex((item) => item.key === selectedKey)
    let next: number
    if (ev.key === 'ArrowDown') next = index < 0 ? 0 : Math.min(items.length - 1, index + 1)
    else if (ev.key === 'ArrowUp') next = index < 0 ? items.length - 1 : Math.max(0, index - 1)
    else if (ev.key === 'Home') next = 0
    else if (ev.key === 'End') next = items.length - 1
    else return
    ev.preventDefault()
    onSelect(items[next].key)
    const row = ref.current?.querySelectorAll('[role="option"]')[next]
    if (row && typeof (row as HTMLElement).scrollIntoView === 'function') {
      ;(row as HTMLElement).scrollIntoView({ block: 'nearest' })
    }
  }

  return (
    <div
      ref={ref}
      role="listbox"
      aria-label={label}
      tabIndex={0}
      onKeyDown={onKeyDown}
      onScroll={onScroll}
      className="panel h-full min-h-32 overflow-auto py-1 text-xs"
    >
      {items.length === 0 ? (
        <p className="tone-muted m-0 px-2">{placeholder}</p>
      ) : (
        <div className="w-max min-w-full">
          {items.map((item) => (
            <Row
              key={item.key}
              text={item.text}
              tone={item.tone ?? 'text'}
              selected={item.key === selectedKey}
              onClick={() => onSelect(item.key)}
            />
          ))}
        </div>
      )}
    </div>
  )
}
