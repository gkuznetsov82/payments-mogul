// Handoff 93 criteria 13 and 14 for the shared windowed list: selection, the
// detail pane, Older / Live and the window note (spec 60 §Selected-row detail,
// §TUI history window Stage 3, §Display rules). Ids are fixture data.
// The filters of handoff 94 are in LogSection.filters.test.tsx.
// Handoff 103 criterion 8: the list that is asked to offers `Open in Flows`
// for the product of the selected line (spec 60 §Open in Flows, Pipeline).

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { SessionContext } from '../session/context'
import { LINE_CAP } from '../session/session'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, rec, settle } from '../test/harness'
import type { HistoryRecord, LogId, Payload } from '../types'
import { DetailPane } from './DetailPane'
import { LogSection } from './LogSection'
import { SelectList } from './SelectList'

const LABEL = 'Lines under test'

function renderLog(session: Session, log: LogId) {
  return render(
    <SessionContext.Provider value={session}>
      <LogSection log={log} label={LABEL} filterView={log} />
    </SessionContext.Provider>,
  )
}

const list = () => screen.getByRole('listbox', { name: LABEL })
const rows = () => within(list()).queryAllByRole('option')
/** Row text without the client clock stamp. */
const rowTexts = () => rows().map((row) => (row.textContent ?? '').replace(/^\d\d:\d\d:\d\d /, ''))
const pane = () => screen.getByTestId('detail-pane')
const paneLines = () => (pane().textContent ?? '').split('\n')
const olderButton = () => screen.getByRole('button', { name: 'Older' })
const liveButton = () => screen.getByRole('button', { name: 'Live' })

const TRANSFER: Payload = {
  tick_id: 5,
  transfer_id: 'xfer-1',
  pipeline_profile_id: 'card_profile',
  trigger_id: 'sd_clearing',
  source_container_path: '[A][<b>x</b>]',
  destination_container_path: '[Vault][<script>alert(1)</script>]',
  amount: { amount: '12.50', currency: 'USD' },
  status: 'executed',
  source_owner: { agent_id: 'v_issuer', pop_id: null, tags: ['a', 'b'] },
}

/** One fee line per tick `from..to`, a posting beside it and the commit. */
function feeHistory(from: number, to: number): HistoryRecord[] {
  const out: HistoryRecord[] = []
  let seq = 1
  for (let tick = from; tick <= to; tick++) {
    out.push(rec(seq++, tick, 'fee_accrual_event', { fee_id: `fee_t${tick}`, product_id: 'p_scheme' }))
    out.push(rec(seq++, tick, 'posting_entry_event', { posting_id: `post_t${tick}` }))
    out.push(rec(seq++, tick, 'tick_committed', {}))
  }
  return out
}

/** A world at tick 9 holding a window of 3 ticks, with history from `from`. */
function deepServer(from: number) {
  const records = feeHistory(from, 9)
  return createServer({
    snapshot: makeSnapshot({ tick_id: 9, last_event_seq: records[records.length - 1].seq }),
    records,
  })
}

const feeIds = () => rowTexts().map((text) => /id=(\S+)/.exec(text)?.[1])

describe('LogSection: selection and the detail pane (criterion 14)', () => {
  beforeEach(() => MockEventSource.reset())

  it.each<LogId>(['pipeline', 'books', 'accounts', 'logs'])('%s: with no row selected the pane says so', async (log) => {
    const server = createServer()
    const { session } = await connect(server)
    renderLog(session, log)
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    session.stop()
  })

  it('names an empty list instead of showing nothing', async () => {
    const server = createServer()
    const { session } = await connect(server)
    renderLog(session, 'accounts')
    expect(rows()).toHaveLength(0)
    expect(list()).toHaveTextContent('(no lines in the window)')
    session.stop()
  })

  it('shows the event name and every payload field of the clicked line, nested values in full', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    renderLog(session, 'accounts')
    es.emit({ event: 'value_transfer_event', data: TRANSFER, seq: 1 })
    await waitFor(() => expect(rows()).toHaveLength(1))

    await user.click(rows()[0])
    expect(rows()[0]).toHaveAttribute('aria-selected', 'true')
    // Stable (sorted) order, one field per line, as `key: value`.
    expect(paneLines()).toEqual([
      'value_transfer_event',
      '  amount: {"amount": "12.50", "currency": "USD"}',
      '  destination_container_path: [Vault][<script>alert(1)</script>]',
      '  pipeline_profile_id: card_profile',
      '  source_container_path: [A][<b>x</b>]',
      '  source_owner: {"agent_id": "v_issuer", "pop_id": null, "tags": ["a", "b"]}',
      '  status: executed',
      '  tick_id: 5',
      '  transfer_id: xfer-1',
      '  trigger_id: sd_clearing',
    ])
    session.stop()
  })

  it('renders markup-looking payload text literally and creates no element from it', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    const { container } = renderLog(session, 'accounts')
    es.emit({ event: 'value_transfer_event', data: TRANSFER, seq: 1 })
    await waitFor(() => expect(rows()).toHaveLength(1))

    expect(rows()[0]).toHaveTextContent('[A][<b>x</b>] -> [Vault][<script>alert(1)</script>]')
    await user.click(rows()[0])
    expect(pane()).toHaveTextContent('source_container_path: [A][<b>x</b>]')
    expect(container.querySelector('b, script, i, img, a')).toBeNull()
    // The row is one text node.
    expect(rows()[0].children).toHaveLength(0)
    session.stop()
  })

  it('moves the selection with the arrow keys while the list has focus', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    renderLog(session, 'books')
    for (let n = 1; n <= 3; n++) {
      es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: `post-${n}` }, seq: n })
    }
    await waitFor(() => expect(rows()).toHaveLength(3))
    const selected = () => rows().map((row) => row.getAttribute('aria-selected'))

    list().focus()
    expect(list()).toHaveFocus()
    await user.keyboard('{ArrowDown}')
    expect(selected()).toEqual(['true', 'false', 'false'])
    expect(pane()).toHaveTextContent('posting_id: post-1')
    // The list names its active row for assistive technology.
    expect(list()).toHaveAttribute('aria-activedescendant', rows()[0].id)

    await user.keyboard('{ArrowDown}')
    expect(selected()).toEqual(['false', 'true', 'false'])
    expect(pane()).toHaveTextContent('posting_id: post-2')
    expect(pane()).not.toHaveTextContent('post-1')
    expect(list()).toHaveAttribute('aria-activedescendant', rows()[1].id)

    await user.keyboard('{End}')
    expect(selected()).toEqual(['false', 'false', 'true'])
    await user.keyboard('{ArrowDown}')
    expect(selected()).toEqual(['false', 'false', 'true'])
    await user.keyboard('{ArrowUp}')
    expect(selected()).toEqual(['false', 'true', 'false'])
    await user.keyboard('{Home}')
    expect(selected()).toEqual(['true', 'false', 'false'])
    // Focus never left the list.
    expect(list()).toHaveFocus()
    session.stop()
  })

  it('steps once per key when keys arrive faster than the coalesced store notification', async () => {
    // Spec 60 §Display rules: a selection refreshes its block at once. The
    // session is built with its default notify delay, as in the browser: a
    // selection that waited for it would step every key from the same row.
    const server = createServer()
    const { session, es } = await connect(server, { notifyDelayMs: undefined })
    renderLog(session, 'books')
    for (let n = 1; n <= 6; n++) {
      es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: `post-${n}` }, seq: n })
    }
    await waitFor(() => expect(rows()).toHaveLength(6))
    const selected = () => rows().findIndex((row) => row.getAttribute('aria-selected') === 'true')

    list().focus()
    expect(selected()).toBe(-1)
    // Three presses back to back: nothing is awaited between them.
    fireEvent.keyDown(list(), { key: 'ArrowDown' })
    fireEvent.keyDown(list(), { key: 'ArrowDown' })
    fireEvent.keyDown(list(), { key: 'ArrowDown' })
    expect(selected()).toBe(2)
    expect(session.getState().ui.selected.books).toBe(session.getState().logs.books[2].id)
    expect(pane()).toHaveTextContent('posting_id: post-3')
    expect(list()).toHaveAttribute('aria-activedescendant', rows()[2].id)

    // The same holds in the other direction and across a jump.
    fireEvent.keyDown(list(), { key: 'End' })
    fireEvent.keyDown(list(), { key: 'ArrowUp' })
    fireEvent.keyDown(list(), { key: 'ArrowUp' })
    expect(selected()).toBe(3)
    expect(pane()).toHaveTextContent('posting_id: post-4')
    session.stop()
  })

  it('keeps the selection on its line while lines arrive, and clears it when the line leaves the window', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    renderLog(session, 'books')
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'post-old' }, seq: 1 })
    await waitFor(() => expect(rows()).toHaveLength(1))
    await user.click(rows()[0])
    expect(pane()).toHaveTextContent('posting_id: post-old')

    es.emit({ event: 'posting_entry_event', data: { tick_id: 6, posting_id: 'post-new' }, seq: 2 })
    es.emit({ event: 'tick_committed', data: { tick_id: 6 }, seq: 3 })
    await waitFor(() => expect(rows()).toHaveLength(2))
    expect(rows()[0]).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('posting_id: post-old')

    // Depth 3: the commit of tick 8 drops the lines of tick 5.
    es.emit({ event: 'tick_committed', data: { tick_id: 7 }, seq: 4 })
    es.emit({ event: 'tick_committed', data: { tick_id: 8 }, seq: 5 })
    await waitFor(() => expect(rowTexts().some((text) => text.includes('post-old'))).toBe(false))
    expect(rows().every((row) => row.getAttribute('aria-selected') === 'false')).toBe(true)
    expect(list()).not.toHaveAttribute('aria-activedescendant')
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    session.stop()
  })

  it('keeps the selection in the session, so it survives leaving the section', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    const first = renderLog(session, 'books')
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'post-kept' }, seq: 1 })
    await waitFor(() => expect(rows()).toHaveLength(1))
    await user.click(rows()[0])
    first.unmount()

    renderLog(session, 'books')
    expect(rows()[0]).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('posting_id: post-kept')
    session.stop()
  })
})

describe('LogSection: the list / detail grid (handoff 94 criterion 7, LAY-1)', () => {
  beforeEach(() => MockEventSource.reset())

  // jsdom has no layout, so this pins the classes the layout depends on. Each
  // grid track has a real minimum, no smaller than the minimum height of the
  // element in it (`min-h-32` = 8rem, `min-h-24` = 6rem). With `minmax(0, …)`
  // a wrapped filter bar left the tracks less room than those minimums, and
  // the list ran under the detail pane. Now the section scrolls instead.
  it.each<LogId>(['pipeline', 'books', 'accounts', 'logs'])('%s: both tracks carry the minimum of what they hold', async (log) => {
    const server = createServer()
    const { session } = await connect(server)
    renderLog(session, log)
    const grid = list().parentElement as HTMLElement
    expect(pane().parentElement).toBe(grid)
    expect(Array.from(grid.children)).toEqual([list(), pane()])
    expect(grid).toHaveClass('grid', 'grid-rows-[minmax(8rem,3fr)_minmax(6rem,2fr)]')
    expect(grid.className).not.toContain('minmax(0,')
    expect(list()).toHaveClass('min-h-32', 'overflow-auto')
    expect(pane()).toHaveClass('min-h-24', 'overflow-auto')
    session.stop()
  })
})

describe('LogSection: Older / Live and the window (criterion 13)', () => {
  beforeEach(() => MockEventSource.reset())

  it('names the window depth and the line cap', async () => {
    const server = createServer()
    const { session } = await connect(server)
    renderLog(session, 'pipeline')
    expect(screen.getByTestId('window-note-pipeline')).toHaveTextContent(
      `Pipeline holds the last 3 ticks, at most ${LINE_CAP} lines; older entries are not held.`,
    )
    expect(LINE_CAP).toBe(2000)
    session.stop()
  })

  it('clamps the depth to debug_history_max_ticks', async () => {
    const snapshot = makeSnapshot()
    snapshot.config = { ...snapshot.config, debug_history_default_ticks: 12, debug_history_max_ticks: 4 }
    const server = createServer({ snapshot })
    const { session } = await connect(server)
    renderLog(session, 'logs')
    expect(screen.getByTestId('window-note-logs')).toHaveTextContent('Logs holds the last 4 ticks')
    session.stop()
  })

  it('disables Older and says why when the server retains nothing older', async () => {
    const server = deepServer(7)
    const { session } = await connect(server)
    renderLog(session, 'pipeline')
    expect(feeIds()).toEqual(['fee_t7', 'fee_t8', 'fee_t9'])
    expect(olderButton()).toBeDisabled()
    expect(screen.getByTestId('older-note-pipeline')).toHaveTextContent(
      'Older disabled: the server retains nothing before tick 7',
    )
    session.stop()
  })

  it('disables Older and says why when the window already reaches tick 0', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 1 }) })
    const { session } = await connect(server)
    renderLog(session, 'pipeline')
    expect(olderButton()).toBeDisabled()
    expect(screen.getByTestId('older-note-pipeline')).toHaveTextContent('Older disabled: tick 0 is held, nothing older exists')
    session.stop()
  })

  it('disables Older and says why before the session is connected', () => {
    const session = newSession(createServer())
    renderLog(session, 'pipeline')
    expect(olderButton()).toBeDisabled()
    expect(screen.getByTestId('older-note-pipeline')).toHaveTextContent('Older disabled: not connected')
    session.stop()
  })

  it('Older places the previous N ticks above, Live removes them', async () => {
    const user = userEvent.setup()
    const server = deepServer(1)
    const { session } = await connect(server)
    renderLog(session, 'pipeline')
    const note = screen.getByTestId('older-note-pipeline')
    expect(feeIds()).toEqual(['fee_t7', 'fee_t8', 'fee_t9'])
    expect(olderButton()).toBeEnabled()
    expect(note).toHaveTextContent('Older fetches ticks 4–6')

    const before = server.calls.length
    await user.click(olderButton())
    await waitFor(() => expect(feeIds()).toEqual(['fee_t4', 'fee_t5', 'fee_t6', 'fee_t7', 'fee_t8', 'fee_t9']))
    const fetches = server.calls.slice(before)
    expect(fetches).toHaveLength(1)
    expect(`${fetches[0].method} ${fetches[0].path}`).toBe('GET /history/events')
    expect(fetches[0].query.get('from_tick')).toBe('4')
    expect(fetches[0].query.get('to_tick')).toBe('6')
    expect(note).toHaveTextContent('holding 3 older lines')

    await user.click(olderButton())
    await waitFor(() => expect(feeIds()).toHaveLength(9))
    expect(feeIds()[0]).toBe('fee_t1')
    // Nothing older is retained now: disabled, with the reason beside it.
    await waitFor(() => expect(olderButton()).toBeDisabled())
    expect(note).toHaveTextContent('Older disabled: the server retains nothing before tick 1')
    expect(note).toHaveTextContent('holding 6 older lines')

    // A fetched line is selectable and shows its payload like a live line.
    await user.click(rows()[0])
    expect(paneLines()[0]).toBe('fee_accrual_event')
    expect(pane()).toHaveTextContent('fee_id: fee_t1')

    await user.click(liveButton())
    await waitFor(() => expect(feeIds()).toEqual(['fee_t7', 'fee_t8', 'fee_t9']))
    expect(olderButton()).toBeEnabled()
    expect(note).toHaveTextContent('Older fetches ticks 4–6')
    expect(note).not.toHaveTextContent('holding')
    // The selected fetched line left the list: the pane returns to no selection.
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    session.stop()
  })

  it('keeps Older focusable while its fetch runs, and ignores a second press', async () => {
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 9, last_event_seq: 27 }), records: feeHistory(1, 9) })
    const { session } = await connect(server)
    renderLog(session, 'pipeline')
    // Hold the Older request open so the busy state can be observed.
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const before = server.calls.length
    const real = server.fetch
    session['deps'].fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const res = real(input, init)
      await gate
      return res
    }) as typeof fetch
    olderButton().focus()
    fireEvent.click(olderButton())
    await settle(2)
    // Busy: aria-disabled, not natively disabled, so focus stays on the button.
    expect(olderButton()).toHaveAttribute('aria-disabled', 'true')
    expect(olderButton()).not.toBeDisabled()
    expect(document.activeElement).toBe(olderButton())
    fireEvent.click(olderButton())
    await settle(2)
    expect(server.calls.slice(before).filter((c) => c.path === '/history/events')).toHaveLength(1)
    release()
    await waitFor(() => expect(olderButton()).not.toHaveAttribute('aria-disabled'))
    expect(document.activeElement).toBe(olderButton())
    session.stop()
  })

  it('does not trim a list holding fetched blocks until Live is used', async () => {
    const user = userEvent.setup()
    const server = deepServer(1)
    const { session, es } = await connect(server)
    renderLog(session, 'pipeline')
    await user.click(olderButton())
    await waitFor(() => expect(feeIds()).toHaveLength(6))

    es.emit({ event: 'fee_accrual_event', data: { tick_id: 10, fee_id: 'fee_t10' }, seq: 100 })
    es.emit({ event: 'tick_committed', data: { tick_id: 10 }, seq: 101 })
    await waitFor(() => expect(feeIds()).toHaveLength(7))
    expect(feeIds()[0]).toBe('fee_t4')

    await user.click(liveButton())
    await waitFor(() => expect(feeIds()).toEqual(['fee_t8', 'fee_t9', 'fee_t10']))
    session.stop()
  })

  it('disables Older and says why when the line cap is reached', async () => {
    const records: HistoryRecord[] = []
    for (let seq = 1; seq <= LINE_CAP; seq++) {
      records.push(rec(seq, 9, 'fee_accrual_event', { fee_id: `fee_${seq}` }))
    }
    records.push(rec(LINE_CAP + 1, 1, 'fee_accrual_event', { fee_id: 'fee_old' }))
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 9, last_event_seq: LINE_CAP + 1 }), records })
    const { session } = await connect(server)
    renderLog(session, 'pipeline')
    expect(rows()).toHaveLength(LINE_CAP)
    expect(olderButton()).toBeDisabled()
    expect(screen.getByTestId('older-note-pipeline')).toHaveTextContent(
      `Older disabled: line cap ${LINE_CAP} reached · Live returns to the window`,
    )
    // Live stays available: it is the way out of the cap.
    expect(liveButton()).toBeEnabled()
    session.stop()
  })

  it('keeps what the list showed when an Older fetch fails', async () => {
    const user = userEvent.setup()
    const server = deepServer(1)
    const { session } = await connect(server)
    renderLog(session, 'pipeline')
    server.handlers['GET /history/events'] = () => ({ status: 400, body: { detail: { rejection_reason: 'invalid_tick_range' } } })

    await user.click(olderButton())
    await settle()
    expect(feeIds()).toEqual(['fee_t7', 'fee_t8', 'fee_t9'])
    await waitFor(() => expect(olderButton()).toBeEnabled())
    // The failure is logged with its reason (spec 60 §Stage 3).
    const logged = session.getState().logs.logs.map((line) => line.text)
    expect(logged.some((text) => text.includes('Older failed (Pipeline)') && text.includes('invalid_tick_range'))).toBe(true)
    session.stop()
  })

  it('reaches Older, Live, the filters, the list and the detail pane by keyboard, in that order', async () => {
    const user = userEvent.setup()
    const server = deepServer(1)
    const { session } = await connect(server)
    renderLog(session, 'pipeline')

    await user.tab()
    expect(olderButton()).toHaveFocus()
    await user.tab()
    expect(liveButton()).toHaveFocus()
    // Handoff 94: the filter bar sits between the two controls and the list.
    // Clear filters is disabled while no filter is set, so Tab passes it.
    const filters = within(screen.getByRole('group', { name: 'Pipeline filters' }))
    for (const name of ['Product', 'Counterparty', 'Kind', 'Root kind', 'Message kind', 'Category', 'Status', 'Root intent']) {
      await user.tab()
      expect(filters.getByRole('combobox', { name })).toHaveFocus()
    }
    for (const name of ['Tick from', 'Tick to', 'Text']) {
      await user.tab()
      expect(filters.getByLabelText(name)).toHaveFocus()
    }
    expect(filters.getByRole('button', { name: 'Clear filters' })).toBeDisabled()
    await user.tab()
    expect(list()).toHaveFocus()
    await user.tab()
    expect(pane()).toHaveFocus()

    // Older works from the keyboard.
    olderButton().focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(feeIds()).toHaveLength(6))
    session.stop()
  })
})

// Handoff 93 review follow-up 1 (2026-12-28). Spec 60 §Web client, Shell:
// "While no stream is live, including after Exit, between retries and while
// offline, ... Older [is] disabled." Live is client-local and stays.
describe('LogSection: Older while no stream is live (review follow-up 1)', () => {
  beforeEach(() => MockEventSource.reset())

  const reconnect = async (session: Session) => {
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await settle()
  }

  it.each<LogId>(['pipeline', 'books', 'accounts', 'logs'])(
    '%s: after Exit Older is disabled with the reason beside it, Live is not, and Reconnect enables Older again',
    async (log) => {
      const user = userEvent.setup()
      const server = deepServer(1)
      const { session } = await connect(server)
      renderLog(session, log)
      const note = screen.getByTestId(`older-note-${log}`)
      expect(olderButton()).toBeEnabled()
      expect(note).toHaveTextContent('Older fetches ticks 4–6')

      session.exit()
      await waitFor(() => expect(olderButton()).toBeDisabled())
      expect(note).toHaveTextContent(/^Older disabled: no live stream$/)
      expect(liveButton()).toBeEnabled()

      // A press on the disabled button fetches nothing.
      const calls = server.calls.length
      await user.click(olderButton())
      await settle()
      expect(server.calls).toHaveLength(calls)

      await reconnect(session)
      await waitFor(() => expect(olderButton()).toBeEnabled())
      expect(note).toHaveTextContent('Older fetches ticks 4–6')
      expect(note).not.toHaveTextContent('no live stream')
      session.stop()
    },
  )

  it('keeps a fetched block after Exit and names it; Live still returns to the window without a request', async () => {
    const user = userEvent.setup()
    const server = deepServer(1)
    const { session } = await connect(server)
    renderLog(session, 'pipeline')
    const note = screen.getByTestId('older-note-pipeline')
    await user.click(olderButton())
    await waitFor(() => expect(feeIds()).toEqual(['fee_t4', 'fee_t5', 'fee_t6', 'fee_t7', 'fee_t8', 'fee_t9']))

    session.exit()
    await waitFor(() => expect(olderButton()).toBeDisabled())
    expect(note).toHaveTextContent(/^Older disabled: no live stream · holding 3 older lines$/)
    expect(feeIds()).toEqual(['fee_t4', 'fee_t5', 'fee_t6', 'fee_t7', 'fee_t8', 'fee_t9'])

    const calls = server.calls.length
    expect(liveButton()).toBeEnabled()
    await user.click(liveButton())
    await waitFor(() => expect(feeIds()).toEqual(['fee_t7', 'fee_t8', 'fee_t9']))
    expect(note).toHaveTextContent(/^Older disabled: no live stream$/)
    expect(olderButton()).toBeDisabled()
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })

  it.each([
    ['between retries', 60_000, 'waiting'],
    ['while offline', 0, 'offline'],
  ])('disables Older %s too, and leaves Live enabled', async (_when, reconnectAfterMs, conn) => {
    const server = deepServer(1)
    const { session, es } = await connect(server, { maxAttemptsNoRestart: 1 })
    renderLog(session, 'pipeline')
    const note = screen.getByTestId('older-note-pipeline')
    expect(olderButton()).toBeEnabled()

    es.emit({
      event: 'server_shutdown',
      data: { reason: 'manual_shutdown', grace_period_ms: 0, reconnect_after_ms: reconnectAfterMs, will_restart: false },
    })
    // Announced, and the stream is still open: Older still works.
    await settle()
    expect(olderButton()).toBeEnabled()

    server.down = new Error('connection refused')
    es.fail()
    await waitFor(() => expect(session.getState().conn).toBe(conn))
    await waitFor(() => expect(olderButton()).toBeDisabled())
    expect(note).toHaveTextContent(/^Older disabled: no live stream$/)
    expect(liveButton()).toBeEnabled()
    session.stop()
  })

  it('selecting a line and reading its detail work without a stream', async () => {
    const user = userEvent.setup()
    const server = deepServer(7)
    const { session } = await connect(server)
    renderLog(session, 'pipeline')
    session.exit()
    await waitFor(() => expect(olderButton()).toBeDisabled())

    const calls = server.calls.length
    await user.click(rows()[1])
    expect(rows()[1]).toHaveAttribute('aria-selected', 'true')
    expect(pane()).toHaveTextContent('fee_id: fee_t8')
    list().focus()
    await user.keyboard('{ArrowDown}')
    expect(rows()[2]).toHaveAttribute('aria-selected', 'true')
    expect(server.calls).toHaveLength(calls)
    session.stop()
  })
})

// Handoff 92 payloads in the shared lists (spec 52 §Money storage): a
// backing-cash `value_transfer_event` names only the side whose cash moved,
// and a `settlement_resolution_event` carries `transfer_ids`.
describe('LogSection: money storage payloads (spec 52 §Money storage)', () => {
  beforeEach(() => MockEventSource.reset())

  const leg = (extra: Payload): Payload => ({
    tick_id: 5,
    transfer_id: 'xfer-backing',
    pipeline_profile_id: 'bank_profile',
    trigger_id: 'sd_load_pop_to_rail',
    amount: { amount: '40.00', currency: 'USD' },
    status: 'executed',
    ...extra,
  })

  it.each([
    ['source', { source_container_path: null, destination_container_path: '[Cash][p_rail]' }, '- -> [Cash][p_rail] amt='],
    ['destination', { source_container_path: '[Cash][p_bank]', destination_container_path: null }, '[Cash][p_bank] -> - amt='],
    ['source (absent)', { destination_container_path: '[Cash][p_rail]' }, '- -> [Cash][p_rail] amt='],
    ['destination (empty)', { source_container_path: '[Cash][p_bank]', destination_container_path: '' }, '[Cash][p_bank] -> - amt='],
    ['source and destination', { source_container_path: null, destination_container_path: null }, '- -> - amt='],
  ])('a transfer that names no %s shows "-" for that end', async (_which, ends, expected) => {
    const server = createServer()
    const { session, es } = await connect(server)
    renderLog(session, 'accounts')
    es.emit({ event: 'value_transfer_event', data: leg(ends), seq: 1 })
    await waitFor(() => expect(rows()).toHaveLength(1))

    const [text] = rowTexts()
    expect(text).toBe(`xfer T5 prof=bank_profile id=xfer-backing trig=sd_load_pop_to_rail ${expected}40.00 USD status=executed`)
    expect(text).not.toMatch(/None|null|undefined/)
    session.stop()
  })

  it('a transfer that names both ends is unchanged, and a failed one keeps its reason', async () => {
    const server = createServer()
    const { session, es } = await connect(server)
    renderLog(session, 'accounts')
    es.emit({
      event: 'value_transfer_event',
      data: leg({ source_container_path: '[Cash][p_bank]', destination_container_path: '[Cash][p_rail]' }),
      seq: 1,
    })
    es.emit({
      event: 'value_transfer_event',
      data: leg({ source_container_path: '[Cash][p_bank]', destination_container_path: null, status: 'failed', reason_code: 'insufficient_funds' }),
      seq: 2,
    })
    await waitFor(() => expect(rows()).toHaveLength(2))
    expect(rowTexts()[0]).toContain('[Cash][p_bank] -> [Cash][p_rail] amt=40.00 USD status=executed')
    expect(rowTexts()[1]).toContain('[Cash][p_bank] -> - amt=40.00 USD status=failed reason=insufficient_funds')
    session.stop()
  })

  it('renders the one-sided transfer the same from the fill, from Older and from the stream', async () => {
    const user = userEvent.setup()
    const oneSided = (id: string, tick: number) =>
      leg({ tick_id: tick, transfer_id: id, source_container_path: null, destination_container_path: '[Cash][p_rail]' })
    const records = [
      rec(1, 5, 'value_transfer_event', oneSided('xfer-older', 5)),
      rec(2, 5, 'tick_committed', {}),
      rec(3, 7, 'value_transfer_event', oneSided('xfer-fill', 7)),
      rec(4, 7, 'tick_committed', {}),
    ]
    const server = createServer({ snapshot: makeSnapshot({ tick_id: 9, last_event_seq: 4 }), records })
    const { session, es } = await connect(server)
    renderLog(session, 'accounts')
    es.emit({ event: 'value_transfer_event', data: oneSided('xfer-live', 9), seq: 5 })
    await waitFor(() => expect(rows()).toHaveLength(2))
    expect(screen.getByTestId('older-note-accounts')).toHaveTextContent('Older fetches ticks 4–6')
    await user.click(olderButton())
    await waitFor(() => expect(rows()).toHaveLength(3))

    expect(rowTexts().map((text) => /^xfer (T\d+) .* id=(\S+)/.exec(text)?.slice(1))).toEqual([
      ['T5', 'xfer-older'],
      ['T7', 'xfer-fill'],
      ['T9', 'xfer-live'],
    ])
    const shape = (text: string) => text.replace(/^xfer T\d+ /, '').replace(/id=\S+/, 'id=*')
    expect(new Set(rowTexts().map(shape))).toEqual(
      new Set(['prof=bank_profile id=* trig=sd_load_pop_to_rail - -> [Cash][p_rail] amt=40.00 USD status=executed']),
    )
    session.stop()
  })

  it('shows the absent end as the payload has it in the detail pane', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    renderLog(session, 'accounts')
    es.emit({
      event: 'value_transfer_event',
      data: leg({
        source_container_path: null,
        destination_container_path: '[Deposits][p_bank][pop_a][main]',
        destination_holder_id: 'pop_a',
        destination_claim_ref: 'main',
      }),
      seq: 1,
    })
    await waitFor(() => expect(rows()).toHaveLength(1))
    await user.click(rows()[0])
    // The pane is the record, field by field: nothing is left out or renamed.
    expect(paneLines()).toEqual([
      'value_transfer_event',
      '  amount: {"amount": "40.00", "currency": "USD"}',
      '  destination_claim_ref: main',
      '  destination_container_path: [Deposits][p_bank][pop_a][main]',
      '  destination_holder_id: pop_a',
      '  pipeline_profile_id: bank_profile',
      '  source_container_path: null',
      '  status: executed',
      '  tick_id: 5',
      '  transfer_id: xfer-backing',
      '  trigger_id: sd_load_pop_to_rail',
    ])
    session.stop()
  })

  it('a settlement resolution that carries transfer_ids still renders its line, and the pane shows the array', async () => {
    const user = userEvent.setup()
    const server = createServer()
    const { session, es } = await connect(server)
    renderLog(session, 'books')
    es.emit({
      event: 'settlement_resolution_event',
      data: {
        tick_id: 5,
        invoice_id: 'inv_load_1',
        invoice_category: 'settlement_demand',
        mode: 'autopay',
        settled_amount: { amount: '40.00', currency: 'USD' },
        residual_amount: { amount: '0.00', currency: 'USD' },
        final_status: 'paid',
        // Claim backing cash first, then the Pop's cash.
        transfer_ids: ['xfer-claim', 'xfer-cash'],
      },
      seq: 1,
    })
    es.emit({
      event: 'settlement_resolution_event',
      data: {
        tick_id: 5,
        invoice_id: 'inv_fee_9',
        mode: 'autopay',
        settled_amount: { amount: '0.00', currency: 'USD' },
        residual_amount: { amount: '7.00', currency: 'USD' },
        final_status: 'failed',
        transfer_ids: [],
      },
      seq: 2,
    })
    await waitFor(() => expect(rows()).toHaveLength(2))
    expect(rowTexts()).toEqual([
      'settle T5 inv=inv_load_1 category=settlement_demand mode=autopay settled=40.00 USD residual=0.00 USD final=paid',
      'settle T5 inv=inv_fee_9 category=fee mode=autopay settled=0.00 USD residual=7.00 USD final=failed',
    ])

    await user.click(rows()[0])
    expect(paneLines()[0]).toBe('settlement_resolution_event')
    expect(paneLines()).toContain('  transfer_ids: ["xfer-claim", "xfer-cash"]')
    await user.click(rows()[1])
    expect(paneLines()).toContain('  transfer_ids: []')
    session.stop()
  })
})

// Handoff 93 review follow-up 2 (2026-12-28). Spec 60 §Web client, Sections:
// "A successful drill-through moves keyboard focus to the Obligations list."
// The section reaches the list element through `listRef`.
describe('SelectList: listRef', () => {
  const ITEMS = [0, 1, 2, 3].map((i) => ({ key: i, text: `line ${i}` }))

  function Probe({ listRef, count = ITEMS.length }: { listRef?: { current: HTMLDivElement | null }; count?: number }) {
    const [selected, setSelected] = useState<number | null>(null)
    const [, repaint] = useState(0)
    return (
      <>
        <button type="button" onClick={() => repaint((n) => n + 1)}>
          repaint
        </button>
        <SelectList
          label="Probe list"
          items={ITEMS.slice(0, count)}
          selectedKey={selected}
          onSelect={setSelected}
          placeholder="(empty)"
          listRef={listRef}
        />
      </>
    )
  }

  const box = () => screen.getByRole('listbox', { name: 'Probe list' })
  const selectedRows = () =>
    within(box())
      .getAllByRole('option')
      .map((row) => row.getAttribute('aria-selected'))

  it('hands the listbox element to the ref, and focusing it puts the keyboard in the list', async () => {
    const user = userEvent.setup()
    const listRef: { current: HTMLDivElement | null } = { current: null }
    render(<Probe listRef={listRef} />)
    expect(listRef.current).toBe(box())
    expect(listRef.current).toHaveAttribute('role', 'listbox')
    expect(document.body).toHaveFocus()

    listRef.current?.focus()
    expect(box()).toHaveFocus()
    // The keys of the list work from there, with no click and no Tab.
    await user.keyboard('{ArrowDown}')
    expect(selectedRows()).toEqual(['true', 'false', 'false', 'false'])
    await user.keyboard('{End}')
    expect(selectedRows()).toEqual(['false', 'false', 'false', 'true'])
    expect(box()).toHaveFocus()
  })

  it('keeps the ref on the same element across renders and clears it when the list is removed', async () => {
    const user = userEvent.setup()
    const listRef: { current: HTMLDivElement | null } = { current: null }
    const { unmount } = render(<Probe listRef={listRef} />)
    const element = box()
    listRef.current?.focus()

    await user.click(screen.getByRole('button', { name: 'repaint' }))
    await user.click(within(box()).getAllByRole('option')[2])
    expect(box()).toBe(element)
    expect(listRef.current).toBe(element)
    expect(selectedRows()).toEqual(['false', 'false', 'true', 'false'])

    unmount()
    expect(listRef.current).toBeNull()
  })

  it('hands over the list when it has no rows too', () => {
    const listRef: { current: HTMLDivElement | null } = { current: null }
    render(<Probe listRef={listRef} count={0} />)
    expect(listRef.current).toBe(box())
    expect(box()).toHaveTextContent('(empty)')
    listRef.current?.focus()
    expect(box()).toHaveFocus()
  })

  it('is the same list with and without a ref: role, name, tab stop, active row, keys and clicks', async () => {
    const user = userEvent.setup()
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {})
    const describeList = async (listRef?: { current: HTMLDivElement | null }) => {
      const { unmount } = render(<Probe listRef={listRef} />)
      const el = box()
      const seen: unknown[] = [el.getAttribute('role'), el.getAttribute('aria-label'), el.tabIndex, el.className]
      expect(el).not.toHaveAttribute('aria-activedescendant')
      await user.tab()
      await user.tab()
      seen.push(document.activeElement === el)
      await user.keyboard('{ArrowDown}{ArrowDown}')
      seen.push(selectedRows())
      // The list names its active row, and scrolls it into view itself.
      const active = el.getAttribute('aria-activedescendant')
      seen.push(active !== null && document.getElementById(active) === within(el).getAllByRole('option')[1])
      seen.push(scroll.mock.calls.length)
      await user.keyboard('{ArrowUp}')
      await user.click(within(el).getAllByRole('option')[3])
      seen.push(selectedRows())
      // Shift+Arrow is left to the shell.
      await user.keyboard('{Shift>}{ArrowUp}{/Shift}')
      seen.push(selectedRows())
      unmount()
      scroll.mockClear()
      return seen
    }
    const plain = await describeList()
    const withRef = await describeList({ current: null })
    expect(withRef).toEqual(plain)
    expect(plain).toEqual([
      'listbox',
      'Probe list',
      0,
      expect.any(String),
      true,
      ['false', 'true', 'false', 'false'],
      true,
      2,
      ['false', 'false', 'false', 'true'],
      ['false', 'false', 'false', 'true'],
    ])
  })
})

describe('SelectList: following the end of a log', () => {
  const ROW = 16
  const PAD = 4
  const VIEW = 160

  /** A list of `count` rows with a button that appends one more. */
  function Probe({ count, followEnd }: { count: number; followEnd: boolean }) {
    const [size, setSize] = useState(count)
    const [selected, setSelected] = useState<number | null>(null)
    const items = Array.from({ length: size }, (_, i) => ({ key: i, text: `line ${i}` }))
    return (
      <>
        <button type="button" onClick={() => setSize((n) => n + 1)}>
          append
        </button>
        <div style={{ height: VIEW }}>
          <SelectList label="Probe list" items={items} selectedKey={selected} onSelect={setSelected} placeholder="(empty)" followEnd={followEnd} />
        </div>
      </>
    )
  }

  /**
   * jsdom has no layout. Give the list one: rows of `ROW` px between `PAD` px
   * of padding, in a view of `VIEW` px. `scrollIntoView` moves the view the
   * least it can, as `block: 'nearest'` does, and fires no scroll event: in a
   * browser that event is delivered after the next render.
   */
  function withLayout(followEnd: boolean, count = 40) {
    let top = 0
    const state = { sets: 0 }
    const height = (el: Element) => el.querySelectorAll('[role="option"]').length * ROW + 2 * PAD
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) {
      const box = this.closest('[role="listbox"]')
      if (!box) return
      const index = [...box.querySelectorAll('[role="option"]')].indexOf(this)
      const rowTop = PAD + index * ROW
      if (rowTop < top) top = rowTop
      else if (rowTop + ROW > top + VIEW) top = rowTop + ROW - VIEW
    })
    // The properties must exist before the first layout effect runs.
    const proto = HTMLElement.prototype
    vi.spyOn(proto, 'scrollHeight', 'get').mockImplementation(function (this: HTMLElement) {
      return this.getAttribute('role') === 'listbox' ? height(this) : 0
    })
    vi.spyOn(proto, 'clientHeight', 'get').mockImplementation(function (this: HTMLElement) {
      return this.getAttribute('role') === 'listbox' ? VIEW : 0
    })
    vi.spyOn(proto, 'scrollTop', 'get').mockImplementation(function (this: HTMLElement) {
      return this.getAttribute('role') === 'listbox' ? top : 0
    })
    vi.spyOn(proto, 'scrollTop', 'set').mockImplementation(function (this: HTMLElement, value: number) {
      if (this.getAttribute('role') !== 'listbox') return
      state.sets += 1
      top = Math.max(0, Math.min(value, height(this) - VIEW))
    })
    render(<Probe count={count} followEnd={followEnd} />)
    const box = screen.getByRole('listbox', { name: 'Probe list' })
    return {
      box,
      state,
      top: () => top,
      end: () => height(box) - VIEW,
      /** The selected row lies wholly inside the view. */
      selectedInView: () => {
        const index = within(box)
          .getAllByRole('option')
          .findIndex((row) => row.getAttribute('aria-selected') === 'true')
        const rowTop = PAD + index * ROW
        return index >= 0 && rowTop >= top && rowTop + ROW <= top + VIEW
      },
    }
  }

  it('keeps the newest line in view while the operator is at the end', async () => {
    const user = userEvent.setup()
    const list = withLayout(true)
    expect(list.top()).toBe(list.end())
    await user.click(screen.getByRole('button', { name: 'append' }))
    expect(within(list.box).getAllByRole('option')).toHaveLength(41)
    expect(list.top()).toBe(list.end())
  })

  it('stops following once the operator has scrolled away, and resumes at the end', async () => {
    const user = userEvent.setup()
    const list = withLayout(true)
    list.box.scrollTop = 100
    fireEvent.scroll(list.box)
    await user.click(screen.getByRole('button', { name: 'append' }))
    expect(list.top()).toBe(100)

    list.box.scrollTop = list.end()
    fireEvent.scroll(list.box)
    await user.click(screen.getByRole('button', { name: 'append' }))
    expect(list.top()).toBe(list.end())
  })

  it('does not scroll a row selected by key out of view when the next line arrives', async () => {
    const user = userEvent.setup()
    const list = withLayout(true)
    list.box.focus()
    // From the end, up past the top of the view: the first move that scrolls
    // shifts the view by less than a row, the later ones by a whole row.
    for (let i = 0; i < 14; i++) {
      await user.keyboard('{ArrowUp}')
      expect(list.selectedInView(), `ArrowUp ${i + 1}`).toBe(true)
    }
    expect(list.top()).toBeLessThan(list.end())

    // The scroll event of that move arrives late, then a line arrives.
    fireEvent.scroll(list.box)
    await user.click(screen.getByRole('button', { name: 'append' }))
    expect(list.selectedInView()).toBe(true)

    // Home goes to the first line and stays there.
    list.box.focus()
    await user.keyboard('{Home}')
    expect(list.top()).toBe(PAD)
    await user.click(screen.getByRole('button', { name: 'append' }))
    expect(list.top()).toBe(PAD)
    expect(list.selectedInView()).toBe(true)

    // End returns to the newest line and follows it again.
    list.box.focus()
    await user.keyboard('{End}')
    expect(list.top()).toBe(list.end())
    expect(list.selectedInView()).toBe(true)
    fireEvent.scroll(list.box)
    await user.click(screen.getByRole('button', { name: 'append' }))
    expect(list.top()).toBe(list.end())
  })

  it('keeps following while the selection moves inside a view that stays at the end', async () => {
    const user = userEvent.setup()
    const list = withLayout(true)
    list.box.focus()
    await user.keyboard('{ArrowUp}')
    await user.keyboard('{ArrowUp}')
    expect(list.top()).toBe(list.end())
    await user.click(screen.getByRole('button', { name: 'append' }))
    expect(list.top()).toBe(list.end())
  })

  it('never moves the view of a list that does not follow its end', async () => {
    const user = userEvent.setup()
    const list = withLayout(false)
    expect(list.top()).toBe(0)
    await user.click(screen.getByRole('button', { name: 'append' }))
    expect(list.top()).toBe(0)
    expect(list.state.sets).toBe(0)
  })
})

describe('DetailPane (criterion 14)', () => {
  it('says that no row is selected when it has no title', () => {
    render(<DetailPane label="Probe detail" title={null} record={{ ignored: true }} />)
    const region = screen.getByRole('region', { name: 'Probe detail' })
    expect(region).toHaveTextContent(/^\(no row selected\)$/)
    // A scrollable region the keyboard can reach.
    expect(region).toHaveAttribute('tabindex', '0')
  })

  it('lists a record and further records under their headings, one field per line', () => {
    render(
      <DetailPane
        label="Probe detail"
        title="invoice inv_1"
        record={{ invoice_id: 'inv_1', amount: { amount: '42.10', currency: 'USD' }, on_hold: false, fee_id: null }}
        sections={[
          { heading: 'last_resolution', record: { mode: 'autopay', residual_amount: { amount: '0.00', currency: 'USD' } } },
          { heading: 'nothing yet', record: null },
        ]}
      />,
    )
    expect(paneLines()).toEqual([
      'invoice inv_1',
      '  amount: {"amount": "42.10", "currency": "USD"}',
      '  fee_id: null',
      '  invoice_id: inv_1',
      '  on_hold: false',
      'last_resolution',
      '  mode: autopay',
      '  residual_amount: {"amount": "0.00", "currency": "USD"}',
      'nothing yet',
      '  (none)',
    ])
  })

  it('shows a notice under the title and no field lines when there is no record', () => {
    render(<DetailPane label="Probe detail" title="a client line" notice="client notice: this line has no event payload" />)
    expect(paneLines()).toEqual(['a client line', 'client notice: this line has no event payload'])
  })
})

describe('LogSection: Open in Flows for the product of the selected line (handoff 103 criterion 8)', () => {
  beforeEach(() => MockEventSource.reset())

  function renderWithAction(session: Session, log: LogId = 'pipeline') {
    return render(
      <SessionContext.Provider value={session}>
        <LogSection log={log} label={LABEL} filterView={log} links flowProduct />
      </SessionContext.Provider>,
    )
  }
  const group = () => screen.getByRole('group', { name: 'Pipeline selected line' })
  const action = () => within(group()).getByRole('button')
  const note = () => screen.getByTestId('flow-product-pipeline')

  it.each<LogId>(['pipeline', 'books', 'accounts', 'logs'])('%s: a list that is not asked to offers no such action', async (log) => {
    const { session, es } = await connect(createServer())
    renderLog(session, log)
    es.emit({ event: 'fee_accrual_event', data: { tick_id: 5, fee_id: 'fee_one', product_id: 'p_scheme' }, seq: 1 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'post_one', product_id: 'p_scheme' }, seq: 2 })
    es.emit({ event: 'value_transfer_event', data: { tick_id: 5, transfer_id: 'xfer_one', product_id: 'p_scheme' }, seq: 3 })
    es.emit({ event: 'tick_intake_window_closed', data: { tick_id: 5 }, seq: 4 })
    await waitFor(() => expect(rows().length).toBeGreaterThan(0))
    await userEvent.setup().click(rows()[0])
    expect(screen.queryByRole('group', { name: /selected line$/ })).toBeNull()
    expect(document.querySelector('[data-flow-link]')).toBeNull()
    session.stop()
  })

  it('names the product of the selected line beside the action, between the list and the pane', async () => {
    const user = userEvent.setup()
    const { session, es } = await connect(createServer())
    renderWithAction(session)
    // Nothing selected: the action is there, blocked, and the pane says so.
    expect(note()).toHaveTextContent(/^No line selected\.$/)
    expect(action()).toHaveTextContent(/^Open in Flows$/)
    expect(action()).toHaveAttribute('aria-disabled', 'true')
    expect(action()).not.toBeDisabled()
    expect(action()).toHaveAccessibleDescription('No line selected.')
    expect(pane()).toHaveTextContent(/^\(no row selected\)$/)
    const follows = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    expect(follows(list(), group())).toBe(true)
    expect(follows(group(), pane())).toBe(true)
    expect(pane().contains(group())).toBe(false)

    es.emit({ event: 'fee_accrual_event', data: { tick_id: 5, fee_id: 'fee_one', product_id: 'p_scheme' }, seq: 1 })
    es.emit({ event: 'settlement_demand_event', data: { tick_id: 5, settlement_demand_id: 'sd_one', creditor_agent_id: 'v_scheme' }, seq: 2 })
    await waitFor(() => expect(rows()).toHaveLength(2))
    await user.click(rows()[0])
    expect(note()).toHaveTextContent(/^Product of the selected line: p_scheme$/)
    expect(action()).toHaveAccessibleName('Open in Flows: p_scheme')
    expect(action()).not.toHaveAttribute('aria-disabled')
    // The pane is the pane it was: the title, then one field per line.
    expect(paneLines()[0]).toBe('fee_accrual_event')
    expect(paneLines()).toContain('  fee_id: fee_one')

    // A line that names no product.
    await user.click(rows()[1])
    expect(note()).toHaveTextContent(/^The selected line names no product\.$/)
    expect(action()).toHaveAttribute('aria-disabled', 'true')
    expect(action()).toHaveAccessibleDescription('The selected line names no product.')

    await user.click(rows()[0])
    await user.click(action())
    expect(session.getState().ui.section).toBe('flows')
    expect(session.getState().flows.focus).toEqual({ kind: 'product', id: 'p_scheme' })
    expect(session.getState().flows.fitPending).toBe(true)
    session.stop()
  })

  it('shows a product id literally, and reads only a text id as a product', async () => {
    const user = userEvent.setup()
    const { session, es } = await connect(createServer())
    const { container } = renderWithAction(session)
    const hostile = '[A][<b>x</b>]<img src=x onerror=alert(1)>'
    es.emit({ event: 'fee_accrual_event', data: { tick_id: 5, fee_id: 'fee_one', product_id: hostile }, seq: 1 })
    es.emit({ event: 'fee_accrual_event', data: { tick_id: 5, fee_id: 'fee_two', product_id: { nested: 'p_scheme' } }, seq: 2 })
    es.emit({ event: 'fee_accrual_event', data: { tick_id: 5, fee_id: 'fee_three', product_id: '' }, seq: 3 })
    await waitFor(() => expect(rows()).toHaveLength(3))
    await user.click(rows()[0])
    expect(note().textContent).toBe(`Product of the selected line: ${hostile}`)
    expect(action()).toHaveAccessibleName(`Open in Flows: ${hostile}`)
    expect(container.querySelector('b, img')).toBeNull()
    for (const index of [1, 2]) {
      await user.click(rows()[index])
      expect(note()).toHaveTextContent(/^The selected line names no product\.$/)
      expect(action()).toHaveAttribute('aria-disabled', 'true')
    }
    session.stop()
  })

  it('keeps the action, and keyboard focus on it, when the selected line leaves the window', async () => {
    const user = userEvent.setup()
    const { session, es } = await connect(createServer())
    renderWithAction(session)
    es.emit({ event: 'fee_accrual_event', data: { tick_id: 5, fee_id: 'fee_one', product_id: 'p_scheme' }, seq: 1 })
    await waitFor(() => expect(rows()).toHaveLength(1))
    await user.click(rows()[0])
    const button = action()
    button.focus()
    expect(button).not.toHaveAttribute('aria-disabled')

    // The window holds three ticks: tick 5 leaves when tick 8 commits.
    const depth = session.getState().historyTicks
    es.emit({ event: 'fee_accrual_event', data: { tick_id: 5 + depth, fee_id: 'fee_late', product_id: 'p_card' }, seq: 2 })
    es.emit({ event: 'tick_committed', data: { tick_id: 5 + depth }, seq: 3 })
    await waitFor(() => expect(feeIds()).toEqual(['fee_late']))
    expect(note()).toHaveTextContent(/^No line selected\.$/)
    // The same button, still focused, now blocked: Enter does nothing.
    expect(action()).toBe(button)
    expect(button).toHaveFocus()
    expect(button).toHaveAttribute('aria-disabled', 'true')
    await user.keyboard('{Enter}')
    expect(session.getState().ui.section).toBe('world')
    expect(session.getState().flows.focus).toBeNull()
    expect(session.getState().linkNotice).toBeNull()
    session.stop()
  })
})
