import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { ChangeEvent, CSSProperties, KeyboardEvent, MouseEvent } from 'react'
import { buildGraph, filterFocusGroups, focusGroups, nodeKey, productNodeKey, resolveFocus } from '../flows'
import type { FlowNode, FocusGroup } from '../flows'
import { useSession, useSessionState } from '../session/context'

/** What an entry, and the closed control, say of a node: its label and its
 *  id, or the id alone when the snapshot gives it no other label. */
function nodeText(node: FlowNode): string {
  return node.label === node.id ? node.id : `${node.label} (${node.id})`
}

/** Pixels kept between the list and the edge of what it is drawn in. */
const EDGE = 8
/** The list is never taller than this, and scrolls. */
const LIST_MAX_HEIGHT = 560
/** ...and never made lower than this for want of room below the control. */
const LIST_MIN_HEIGHT = 96
const LIST_MIN_WIDTH = 160
/** The text box is as wide as the longest entry of the snapshot, so that the
 *  focus it shows is not cut; between these many characters. The page may
 *  still make it narrower (`max-width` in the stylesheet). */
const BOX_MIN_CHARS = 24
const BOX_MAX_CHARS = 96

/** The ids the text box, its label, its list and the entries carry. Flows has
 *  one Focus control, so they are fixed: leaving the section and returning
 *  draws the same page, ids included. */
const INPUT_ID = 'flow-focus-input'
const LABEL_ID = 'flow-focus-label'
const LIST_ID = 'flow-focus-list'

interface Place {
  /** Offset of the list from the left edge of the text box. */
  left: number
  maxWidth: number
  maxHeight: number
}

const clips = (overflow: string): boolean => overflow !== '' && overflow !== 'visible'

/**
 * Where the list goes so that all of it can be seen: under the text box,
 * inside the window and inside every scrolling or clipping box the control
 * sits in. It is pulled left when it would run past the right edge, and it is
 * as tall as the room below allows.
 */
function placeOf(anchor: HTMLElement, popup: HTMLElement): Place {
  const root = document.documentElement
  let left = 0
  let right = root.clientWidth || window.innerWidth
  let bottom = root.clientHeight || window.innerHeight
  for (let box = anchor.parentElement; box && box !== root; box = box.parentElement) {
    const style = getComputedStyle(box)
    if (!clips(style.overflowX) && !clips(style.overflowY)) continue
    const rect = box.getBoundingClientRect()
    // Nothing is laid out (a test without layout): there is no edge to keep to.
    if (rect.width === 0 && rect.height === 0) continue
    // The inside of the box: a scrollbar it shows is not room for the list.
    left = Math.max(left, rect.left + box.clientLeft)
    right = Math.min(right, rect.left + box.clientLeft + box.clientWidth)
    bottom = Math.min(bottom, rect.top + box.clientTop + box.clientHeight)
  }
  const at = anchor.getBoundingClientRect()
  const maxWidth = Math.max(LIST_MIN_WIDTH, Math.floor(right - left - EDGE * 2))
  const width = Math.min(popup.offsetWidth, maxWidth)
  const pulled = Math.min(0, right - EDGE - width - at.left)
  return {
    left: Math.round(Math.max(pulled, Math.min(0, left + EDGE - at.left))),
    maxWidth,
    maxHeight: Math.max(LIST_MIN_HEIGHT, Math.min(LIST_MAX_HEIGHT, Math.floor(bottom - EDGE - at.bottom))),
  }
}

/** Scroll the list, and only the list, until `option` is in view. The first
 *  option of a group brings its heading with it. */
function reveal(popup: HTMLElement, option: HTMLElement): void {
  const group = option.parentElement
  const first = group?.querySelector('[role="option"]') === option
  const top = first && group ? group.offsetTop : option.offsetTop
  const bottom = option.offsetTop + option.offsetHeight
  if (top < popup.scrollTop) popup.scrollTop = top
  else if (bottom > popup.scrollTop + popup.clientHeight) popup.scrollTop = bottom - popup.clientHeight
}

/**
 * The `Focus` control of Flows (spec 60 §Flows navigation, Focus; handoff 103
 * criteria 1 and 2; ADR-0011 decision 11): a text box that shows the current
 * focus and opens a list of every vendor, product, Pop and `MAL` of the
 * snapshot, under those four headings, in snapshot order within each. Typing
 * keeps the entries whose label or id contains the typed text, ignoring case.
 * Choosing an entry sets the focus; the node need not be on screen. The
 * session redraws at the current hop count and asks the canvas to fit.
 *
 * Keys: Down and Up move through the shown entries and wrap at the ends, Home
 * and End go to the first and the last, Enter chooses the marked entry (or
 * the only one left), Escape closes and puts the current focus back, Tab
 * leaves without choosing.
 *
 * An ARIA combobox with a grouped listbox: keyboard focus stays in the text
 * box and `aria-activedescendant` names the marked entry. Every entry comes
 * from the snapshot; the control holds no id of its own.
 */
export function FocusPicker() {
  const session = useSession()
  const state = useSessionState()
  const snapshot = state.snapshot
  const inputId = INPUT_ID
  const labelId = LABEL_ID
  const listId = LIST_ID

  const graph = useMemo(() => buildGraph(snapshot), [snapshot])
  // A product id that equals a Pop id is that Pop, and one that equals
  // `mal_id` is `MAL` (spec 60 §Neighborhood flows): it is listed once, as
  // that party.
  const groups = useMemo<FocusGroup[]>(
    () =>
      focusGroups(graph)
        .map((group) =>
          group.kind === 'product'
            ? { ...group, options: group.options.filter((node) => productNodeKey(graph, node.id) === node.key) }
            : group,
        )
        .filter((group) => group.options.length > 0),
    [graph],
  )
  /** Position of each entry in the whole list: its DOM id does not change
   *  while the filter does. */
  const position = useMemo(() => {
    const map = new Map<string, number>()
    for (const group of groups) for (const node of group.options) map.set(node.key, map.size)
    return map
  }, [groups])
  const optionId = (key: string): string => `${LIST_ID}-option-${position.get(key)}`
  /** Characters of the longest entry as the closed box shows it. */
  const longest = useMemo(
    () => groups.reduce((most, group) => group.options.reduce((held, node) => Math.max(held, nodeText(node).length), most), 0),
    [groups],
  )

  const focus = resolveFocus(snapshot, state.flows.focus)
  const focusKey = focus ? nodeKey(focus.kind, focus.id) : null
  const focusNode = focusKey !== null ? graph.nodes.get(focusKey) : undefined
  const focusText = focusNode ? nodeText(focusNode) : ''

  const [open, setOpen] = useState(false)
  /** What the operator typed since the list opened; null until a key changes
   *  the text, so the list opens whole with the current focus in the box. */
  const [typed, setTyped] = useState<string | null>(null)
  const [activeKey, setActiveKey] = useState<string | null>(null)
  const [place, setPlace] = useState<Place | null>(null)

  const rootRef = useRef<HTMLDivElement>(null)
  const anchorRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const popupRef = useRef<HTMLDivElement>(null)
  /** The list was closed when the pointer went down on the text box. */
  const pressedClosed = useRef(false)
  /** The window, not the text box, lost the keyboard. */
  const windowLeft = useRef(false)
  /** Select the text once the closed control shows the focus again. */
  const selectNext = useRef(false)

  const isOpen = open && snapshot !== null
  const shown = useMemo(() => (isOpen ? filterFocusGroups(groups, typed ?? '') : []), [isOpen, groups, typed])
  const entries = useMemo(() => shown.flatMap((group) => group.options), [shown])
  const active = entries.find((node) => node.key === activeKey) ?? null

  /** The select that follows a click on the box (see `onClick`), and the
   *  same select while it has not run yet. */
  const selectLater = useRef<number | undefined>(undefined)
  const pendingSelect = useRef<(() => void) | null>(null)
  /** Runs the select a click left pending, so a key that arrives before the
   *  timer still replaces the focus text. */
  const flushSelect = () => {
    const select = pendingSelect.current
    if (!select) return
    window.clearTimeout(selectLater.current)
    select()
  }

  /** Open the whole list. The text is selected, so typing replaces it. */
  const openList = () => {
    if (snapshot === null) return
    setOpen(true)
    setTyped(null)
    setActiveKey(null)
    inputRef.current?.select()
  }

  /** Close without choosing: the box shows the current focus again. */
  const dismiss = useCallback(() => {
    setOpen(false)
    setTyped(null)
    setActiveKey(null)
    setPlace(null)
  }, [])

  const closeList = () => {
    dismiss()
    selectNext.current = true
  }

  // The snapshot is gone (a world reload): the control is disabled, and the
  // list does not come back by itself when the next snapshot arrives.
  const loaded = snapshot !== null
  useEffect(() => {
    if (!loaded) dismiss()
  }, [loaded, dismiss])

  const choose = (node: FlowNode) => {
    // Choosing the current focus is passed on too: the view is fitted again.
    session.setFlowFocus({ kind: node.kind, id: node.id })
    closeList()
  }

  // After a choice or Escape the box shows the focus again: with the keyboard
  // still in it, the text is selected so the next key starts a new filter.
  useLayoutEffect(() => {
    if (!selectNext.current) return
    selectNext.current = false
    if (document.activeElement === inputRef.current) inputRef.current?.select()
  })

  const measure = useCallback(() => {
    const anchor = anchorRef.current
    const popup = popupRef.current
    if (!anchor || !popup) return
    const next = placeOf(anchor, popup)
    setPlace((held) =>
      held && held.left === next.left && held.maxWidth === next.maxWidth && held.maxHeight === next.maxHeight ? held : next,
    )
  }, [])

  // The list is as wide as its entries, so it is placed again whenever it is
  // drawn, and when the window or a box around the control moves under it.
  useLayoutEffect(() => {
    if (isOpen) measure()
  })
  useEffect(() => {
    if (!isOpen) return
    window.addEventListener('resize', measure)
    window.addEventListener('scroll', measure, true)
    return () => {
      window.removeEventListener('resize', measure)
      window.removeEventListener('scroll', measure, true)
    }
  }, [isOpen, measure])

  // A press anywhere else closes the list without choosing. The text box
  // losing the keyboard does the same; this covers the press that follows a
  // return to the window, when no blur is sent.
  useEffect(() => {
    if (!isOpen) return
    const onPointerDown = (event: PointerEvent) => {
      const root = rootRef.current
      if (root && event.target instanceof Node && root.contains(event.target)) return
      dismiss()
    }
    document.addEventListener('pointerdown', onPointerDown, true)
    return () => document.removeEventListener('pointerdown', onPointerDown, true)
  }, [isOpen, dismiss])

  // The list opens with the current focus in view, and the marked entry is
  // kept in view as it moves.
  useLayoutEffect(() => {
    const popup = popupRef.current
    if (!isOpen || !popup) return
    const current = popup.querySelector<HTMLElement>('[role="option"][aria-selected="true"]')
    if (current) reveal(popup, current)
  }, [isOpen])
  const activeId = active ? optionId(active.key) : undefined
  useLayoutEffect(() => {
    const popup = popupRef.current
    if (!popup || activeId === undefined) return
    const option = document.getElementById(activeId)
    if (option) reveal(popup, option)
  }, [activeId])

  const onChange = (event: ChangeEvent<HTMLInputElement>) => {
    setTyped(event.target.value)
    setOpen(true)
    setActiveKey(null)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    flushSelect()
    // With a modifier the key is the text box's own: Shift+Home selects.
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    switch (event.key) {
      case 'ArrowDown':
      case 'ArrowUp': {
        event.preventDefault()
        if (!isOpen) {
          openList()
          return
        }
        if (entries.length === 0) return
        const at = active ? entries.indexOf(active) : -1
        const next = event.key === 'ArrowDown' ? (at + 1) % entries.length : at <= 0 ? entries.length - 1 : at - 1
        setActiveKey(entries[next].key)
        return
      }
      case 'Home':
      case 'End':
        if (!isOpen || entries.length === 0) return
        event.preventDefault()
        setActiveKey(entries[event.key === 'Home' ? 0 : entries.length - 1].key)
        return
      case 'Enter': {
        if (!isOpen) return
        event.preventDefault()
        const pick = active ?? (entries.length === 1 ? entries[0] : null)
        if (pick) choose(pick)
        return
      }
      case 'Escape':
        if (!isOpen) return
        event.preventDefault()
        closeList()
        return
    }
  }

  const onFocus = () => {
    // The window came back with the keyboard still in the box: nothing changed.
    if (windowLeft.current) {
      windowLeft.current = false
      return
    }
    if (!isOpen) openList()
  }

  const onBlur = () => {
    if (document.activeElement === inputRef.current) {
      windowLeft.current = true
      return
    }
    // Tab, or a press elsewhere: closed without choosing.
    dismiss()
  }

  const onMouseDown = () => {
    pressedClosed.current = !isOpen
  }

  // The browser puts the caret where the press was, after the focus event:
  // a press that opened the list selects the text once it is over.
  const onClick = () => {
    if (!pressedClosed.current) return
    pressedClosed.current = false
    // A key pressed while the button was down has already started a filter:
    // its text is not selected, or the next key would replace it.
    if (isOpen && typed !== null) return
    if (isOpen) inputRef.current?.select()
    else openList()
    // A browser collapses a selection that was pressed on once the click is
    // over, which would leave the caret at the end of the focus text and the
    // next key appended to it. The text is selected again after the click,
    // or at the next key if that comes first (`flushSelect`).
    const shown = inputRef.current?.value
    window.clearTimeout(selectLater.current)
    const select = () => {
      pendingSelect.current = null
      const input = inputRef.current
      if (input && document.activeElement === input && input.value === shown) input.select()
    }
    pendingSelect.current = select
    selectLater.current = window.setTimeout(select, 0)
  }
  useEffect(() => () => window.clearTimeout(selectLater.current), [])

  // A press in the list must not take the keyboard from the text box.
  const keepKeyboard = (event: MouseEvent) => event.preventDefault()

  // Sized to the longest entry: the font has one width for every character,
  // and the box keeps its padding and border beside the text.
  const boxStyle: CSSProperties = {
    width: `calc(${Math.min(BOX_MAX_CHARS, Math.max(BOX_MIN_CHARS, longest)) + 1}ch + 18px)`,
  }
  const popupStyle: CSSProperties = place
    ? { left: place.left, maxWidth: place.maxWidth, maxHeight: place.maxHeight }
    : { left: 0, maxHeight: LIST_MAX_HEIGHT }

  return (
    <div ref={rootRef} className="focus-picker">
      <label id={labelId} htmlFor={inputId} className="tone-muted">
        Focus
      </label>
      <div ref={anchorRef} className="focus-picker-anchor">
        <input
          ref={inputRef}
          id={inputId}
          type="text"
          role="combobox"
          className="focus-picker-input"
          style={boxStyle}
          aria-haspopup="listbox"
          aria-autocomplete="list"
          aria-expanded={isOpen}
          aria-controls={listId}
          aria-activedescendant={isOpen ? activeId : undefined}
          autoComplete="off"
          autoCapitalize="off"
          autoCorrect="off"
          spellCheck={false}
          disabled={snapshot === null}
          value={isOpen && typed !== null ? typed : focusText}
          onChange={onChange}
          onKeyDown={onKeyDown}
          onFocus={onFocus}
          onBlur={onBlur}
          onMouseDown={onMouseDown}
          onClick={onClick}
        />
        {isOpen && (
          <div ref={popupRef} className="focus-picker-popup" style={popupStyle} onMouseDown={keepKeyboard}>
            <div id={listId} role="listbox" aria-labelledby={labelId}>
              {shown.map((group) => (
                <div key={group.kind} role="group" aria-label={group.heading} className="focus-picker-group">
                  <div aria-hidden="true" className="focus-picker-heading">
                    {group.heading}
                  </div>
                  {group.options.map((node) => (
                    <div
                      key={node.key}
                      id={optionId(node.key)}
                      role="option"
                      aria-selected={node.key === focusKey}
                      data-node-key={node.key}
                      data-active={active?.key === node.key ? '' : undefined}
                      className="focus-picker-option"
                      onClick={() => choose(node)}
                    >
                      <span className="focus-picker-label">{node.label}</span>
                      {/* The space parts the two when the entry is read out as one name. */}
                      {node.label !== node.id && ' '}
                      {node.label !== node.id && <span className="focus-picker-id">{node.id}</span>}
                    </div>
                  ))}
                </div>
              ))}
            </div>
            {entries.length === 0 && (
              <div role="status" className="focus-picker-empty">
                {typed ? `No vendor, product, Pop or MAL matches "${typed}".` : 'The snapshot has no vendor, product, Pop or MAL.'}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
