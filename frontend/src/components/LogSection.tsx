import { useMemo } from 'react'
import { LOG_TITLES, NO_EVENT_PAYLOAD } from '../format'
import { useSession, useSessionState } from '../session/context'
import { olderState } from '../session/session'
import type { LogId } from '../types'
import { DetailPane } from './DetailPane'
import { SelectList } from './SelectList'

interface Props {
  log: LogId
  /** Accessible name of the list, e.g. "Pipeline events". */
  label: string
}

/**
 * One windowed list with its Older / Live controls and its detail pane
 * (spec 60 §TUI history window, Stage 3; §Selected-row detail). Used by
 * Pipeline, Books / Movements, Accounts / Movements and Logs.
 */
export function LogSection({ log, label }: Props) {
  const session = useSession()
  const state = useSessionState()
  const entries = state.logs[log]
  const selectedId = state.ui.selected[log]
  const older = olderState(state, log)
  const busy = state.older[log].busy
  const title = LOG_TITLES[log]

  const items = useMemo(
    () => entries.map((e) => ({ key: e.id, text: `${e.ts} ${e.text}`, tone: e.tone })),
    [entries],
  )
  const selected = selectedId === null ? undefined : entries.find((e) => e.id === selectedId)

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
      <div className="grid min-h-0 flex-1 grid-rows-[minmax(0,3fr)_minmax(0,2fr)] gap-2">
        <SelectList
          label={label}
          items={items}
          selectedKey={selectedId}
          onSelect={(id) => session.select(log, id)}
          placeholder="(no lines in the window)"
          followEnd
        />
        <DetailPane
          label={`${title} detail`}
          title={selected ? (selected.event ?? selected.text) : null}
          record={selected?.event ? selected.data : undefined}
          notice={selected && !selected.event ? NO_EVENT_PAYLOAD : undefined}
        />
      </div>
    </div>
  )
}
