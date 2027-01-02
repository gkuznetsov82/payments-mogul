// Messages section (handoff 93 criterion 12; handoff 94 criteria 4, 5, 7 and
// 10; spec 60 View F, §Web client filters and World layout, §In-app links,
// §Selected-row detail, §TUI history window). The ids are fixture data of the
// invented world in the harness.

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import App from '../App'
import { NO_ROW_SELECTED } from '../format'
import { SCOPE_ALL } from '../scope'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, rec, settle } from '../test/harness'
import type { MockServer } from '../test/harness'
import type { Envelope, HistoryRecord, Payload } from '../types'
import { Messages } from './Messages'

function msg(seq: number, tick: number, fields: Payload): Envelope {
  return {
    event: 'operator_message_event',
    seq,
    data: { tick_id: tick, simulation_date: '2030-03-06', invoice_id: null, settlement_demand_id: null, ...fields },
  }
}

const OVERDUE: Payload = {
  message_id: 'm_overdue',
  severity: 'warning',
  message_type: 'payment_overdue',
  agent_id: 'v_issuer',
  invoice_id: 'inv_fee_1',
  body: 'fee invoice is past its due date',
}
const HELD: Payload = {
  message_id: 'm_held',
  severity: 'info',
  message_type: 'autopay_skipped_hold',
  agent_id: 'v_issuer',
  settlement_demand_id: 'sd_clearing',
  body: 'autopay skipped: the item is on hold',
}
const PLAIN: Payload = {
  message_id: 'm_plain',
  severity: 'critical',
  message_type: 'advisement_unmapped',
  agent_id: 'v_scheme',
  body: 'unsolicited advisement with no mapping',
}

async function mount(server: MockServer = createServer()) {
  const { session, es } = await connect(server)
  const view = render(
    <SessionContext.Provider value={session}>
      <Messages />
    </SessionContext.Provider>,
  )
  return { session, es, server, view }
}

async function emit(es: MockEventSource, ...envelopes: Envelope[]) {
  for (const envelope of envelopes) es.emit(envelope)
  await settle()
}

const list = () => screen.getByRole('listbox', { name: 'Messages' })
const rows = () => within(list()).queryAllByRole('option')
const rowTexts = () => rows().map((row) => row.textContent ?? '')
const detail = () => screen.getByRole('region', { name: 'Messages detail' })
/** Handoff 103 (spec 60 §Open in Flows): a party id or a product id of a
 *  detail pane is followed by a second action, `Open in Flows`. */
const isFlowLink = (el: Element) => el.hasAttribute('data-flow-link')
/** The accessible names of the `Open in Flows` actions of the detail pane, in order. */
const flowLinkNames = () =>
  within(detail())
    .getAllByRole('button')
    .filter(isFlowLink)
    .map((b) => b.getAttribute('aria-label'))
const flowLink = (id: string) => within(detail()).getByRole<HTMLButtonElement>('button', { name: `Open in Flows: ${id}` })
const markRead = () => screen.getByRole('button', { name: 'Mark read' })
const drill = () => screen.getByRole('button', { name: 'Open in Obligations' })
// The selected row of whichever section list is shown.
const selectedListRow = () => document.querySelector('[role="listbox"] [role="option"][aria-selected="true"]')

async function clickRow(pattern: RegExp) {
  const row = await within(list()).findByText(pattern)
  await userEvent.click(row)
}

function end(session: Session) {
  session.stop()
}

/** The closed-obligation read of the session: both event names. */
const closedReads = (server: MockServer) =>
  server.calls.filter(
    (c) => c.path === '/history/events' && c.query.getAll('event').join() === 'invoice_transaction_event,settlement_resolution_event',
  )

// The shell, as the page renders it (spec 60 §Web client, Sections).
const obligationsList = () => screen.getByRole('listbox', { name: 'Obligations' })
const obligationRows = () => within(obligationsList()).queryAllByRole('option')
const selectedObligation = () => obligationRows().find((row) => row.getAttribute('aria-selected') === 'true')?.textContent ?? null
const sectionTab = (name: RegExp) => screen.getByRole('tab', { name })

/** The shell on a connected session, opened on Messages. */
async function mountShell(server: MockServer = createServer()) {
  const { session, es } = await connect(server)
  session.setSection('messages')
  const view = render(<App session={session} />)
  return { session, es, server, view, user: userEvent.setup() }
}

describe('Messages section', () => {
  beforeEach(() => MockEventSource.reset())

  it('lists messages from the history fill and from the stream, newest last', async () => {
    const server = createServer({
      snapshot: makeSnapshot({ last_event_seq: 1 }),
      records: [rec(1, 4, 'operator_message_event', { ...OVERDUE, settlement_demand_id: null })],
    })
    const { session, es } = await mount(server)
    await waitFor(() => expect(rows()).toHaveLength(1))

    await emit(es, msg(2, 5, HELD), msg(3, 5, PLAIN))
    await waitFor(() => expect(rows()).toHaveLength(3))

    const texts = rowTexts()
    expect(texts[0]).toContain('warning · payment_overdue · agent=v_issuer · entity=inv_fee_1 · T4')
    expect(texts[0]).toContain('id=m_overdue')
    expect(texts[0]).toContain('fee invoice is past its due date')
    // A settlement-demand correlation is the entity when there is no invoice id.
    expect(texts[1]).toContain('info · autopay_skipped_hold · agent=v_issuer · entity=sd_clearing · T5')
    // No correlation id at all.
    expect(texts[2]).toContain('critical · advisement_unmapped · agent=v_scheme · entity=- · T5')
    expect(texts.some((t) => t.includes('(read)'))).toBe(false)
    expect(screen.getByTestId('messages-counts').textContent).toBe('3 shown · 3 unread · 3 held')

    // Tone follows severity.
    expect(rows()[0].className).toContain('tone-warning')
    expect(rows()[1].className).toContain('tone-accent')
    expect(rows()[2].className).toContain('tone-alert')
    end(session)
  })

  it('applies a message once when the stream repeats a filled record', async () => {
    const server = createServer({
      snapshot: makeSnapshot({ last_event_seq: 1 }),
      records: [rec(1, 5, 'operator_message_event', OVERDUE)],
    })
    const { session, es } = await mount(server)
    await waitFor(() => expect(rows()).toHaveLength(1))
    // The repeat is skipped; the next event shows the stream is being applied.
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, HELD))
    await waitFor(() => expect(rows()).toHaveLength(2))
    expect(rowTexts().filter((t) => t.includes('m_overdue'))).toHaveLength(1)
    end(session)
  })

  it('filters by severity, agent and unread, with agent options built from the snapshot', async () => {
    const { session, es } = await mount()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, HELD), msg(3, 5, PLAIN))
    await waitFor(() => expect(rows()).toHaveLength(3))

    const severity = screen.getByRole('combobox', { name: 'Severity' })
    const agent = screen.getByRole('combobox', { name: 'Agent' })
    const show = screen.getByRole('combobox', { name: 'Show' })

    expect(within(severity).getAllByRole('option').map((o) => o.textContent)).toEqual(['All', 'info', 'warning', 'critical'])
    // Vendors, then MAL, then Pops: every id is read from the snapshot.
    expect(within(agent).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'All agents',
      'v_issuer',
      'v_scheme',
      'MAL_X',
      'pop_a',
    ])
    expect(within(show).getAllByRole('option').map((o) => o.textContent)).toEqual(['All', 'unread'])

    await userEvent.selectOptions(severity, 'warning')
    await waitFor(() => expect(rows()).toHaveLength(1))
    expect(rowTexts()[0]).toContain('m_overdue')
    // The filter is session state: it survives leaving the section.
    expect(session.getState().ui.scope.messagesSeverity).toBe('warning')

    await userEvent.selectOptions(severity, 'All')
    await userEvent.selectOptions(agent, 'v_scheme')
    await waitFor(() => expect(rows()).toHaveLength(1))
    expect(rowTexts()[0]).toContain('m_plain')
    expect(session.getState().ui.scope.messagesAgent).toBe('v_scheme')

    await userEvent.selectOptions(agent, 'pop_a')
    await waitFor(() => expect(rows()).toHaveLength(0))
    expect(list().textContent).toContain('(no messages matching current filters)')

    await userEvent.selectOptions(agent, 'All agents')
    await waitFor(() => expect(rows()).toHaveLength(3))
    await clickRow(/m_held/)
    await userEvent.click(markRead())
    await userEvent.selectOptions(show, 'unread')
    await waitFor(() => expect(rows()).toHaveLength(2))
    expect(session.getState().ui.scope.messagesRead).toBe('unread')
    expect(rowTexts().some((t) => t.includes('m_held'))).toBe(false)
    expect(screen.getByTestId('messages-counts').textContent).toBe('2 shown · 2 unread · 3 held')
    end(session)
  })

  it('keeps the filters when the section is left and shown again', async () => {
    const { session, es, view } = await mount()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, PLAIN))
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Severity' }), 'critical')
    await waitFor(() => expect(rows()).toHaveLength(1))
    view.unmount()
    render(
      <SessionContext.Provider value={session}>
        <Messages />
      </SessionContext.Provider>,
    )
    expect((screen.getByRole('combobox', { name: 'Severity' }) as HTMLSelectElement).value).toBe('critical')
    expect(rowTexts()).toHaveLength(1)
    expect(rowTexts()[0]).toContain('m_plain')
    end(session)
  })

  it('moves the agent filter to its default when the agent leaves the snapshot and the held messages', async () => {
    const { session, es } = await mount()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, PLAIN))
    const agent = screen.getByRole('combobox', { name: 'Agent' }) as HTMLSelectElement
    await userEvent.selectOptions(agent, 'pop_a')
    await waitFor(() => expect(rows()).toHaveLength(0))

    const next = makeSnapshot({ last_event_seq: 2, pops: {} })
    await emit(es, { event: 'state_snapshot', data: next, seq: 3 })
    await waitFor(() => expect(agent.value).toBe(SCOPE_ALL))
    expect(within(agent).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'All agents',
      'v_issuer',
      'v_scheme',
      'MAL_X',
    ])
    expect(rows()).toHaveLength(2)
    expect(session.getState().ui.scope.messagesAgent).toBeUndefined()
    end(session)
  })

  it('keeps offering an agent that left the snapshot while a held message names it', async () => {
    // Spec 60 §Filter rules: options are built from the held rows and from
    // the snapshot. The snapshot's parties come first, in its order.
    const { session, es } = await mount()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, PLAIN), msg(3, 5, { ...PLAIN, message_id: 'm_other', agent_id: 'a_former' }))
    const agent = screen.getByRole('combobox', { name: 'Agent' }) as HTMLSelectElement
    await userEvent.selectOptions(agent, 'v_scheme')
    await waitFor(() => expect(rows()).toHaveLength(1))

    const next = makeSnapshot({ last_event_seq: 3 })
    delete next.vendors?.v_scheme
    await emit(es, { event: 'state_snapshot', data: next, seq: 4 })
    await waitFor(() =>
      expect(within(agent).getAllByRole('option').map((o) => o.textContent)).toEqual([
        'All agents',
        'v_issuer',
        'MAL_X',
        'pop_a',
        'a_former',
        'v_scheme',
      ]),
    )
    expect(agent.value).toBe('v_scheme')
    expect(rowTexts()).toHaveLength(1)
    expect(rowTexts()[0]).toContain('m_plain')
    end(session)
  })

  it('marks read locally: no request, survives new events, cleared by a world reset', async () => {
    const { session, es, server } = await mount()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, HELD))
    await waitFor(() => expect(rows()).toHaveLength(2))

    // Selection-scoped: nothing to act on before a row is selected.
    expect(markRead()).toBeDisabled()
    expect(markRead()).toHaveAttribute('aria-disabled', 'true')
    await clickRow(/m_overdue/)
    expect(markRead()).toBeEnabled()
    expect(markRead()).toHaveAttribute('aria-disabled', 'false')

    const callsBefore = server.calls.length
    await userEvent.click(markRead())
    await waitFor(() => expect(rowTexts()[0]).toContain('(read)'))
    expect(server.calls).toHaveLength(callsBefore)
    expect(rows()[0].className).toContain('tone-muted')
    expect(rowTexts()[1]).not.toContain('(read)')
    // Already read: the control has nothing left to do. It says so with
    // aria-disabled and stays focusable, so the keyboard keeps its place.
    expect(markRead()).toHaveAttribute('aria-disabled', 'true')
    expect(markRead()).not.toBeDisabled()
    expect(detail().textContent).toContain('read: true')
    // A further press sends nothing and changes nothing.
    const stateBefore = session.getState()
    const textsBefore = rowTexts()
    await userEvent.click(markRead())
    await settle()
    expect(server.calls).toHaveLength(callsBefore)
    expect(session.getState()).toBe(stateBefore)
    expect(rowTexts()).toEqual(textsBefore)
    expect(screen.getByTestId('messages-counts').textContent).toBe('2 shown · 1 unread · 2 held')
    // Another unread row makes the control live again.
    await clickRow(/m_held/)
    expect(markRead()).toHaveAttribute('aria-disabled', 'false')
    await clickRow(/m_overdue/)
    expect(markRead()).toHaveAttribute('aria-disabled', 'true')

    // New events and a new snapshot leave the read mark in place.
    await emit(
      es,
      msg(3, 6, PLAIN),
      { event: 'tick_committed', data: { tick_id: 6 }, seq: 4 },
      { event: 'state_snapshot', data: makeSnapshot({ tick_id: 6, last_event_seq: 4 }), seq: 5 },
    )
    await waitFor(() => expect(rows()).toHaveLength(3))
    expect(rowTexts()[0]).toContain('m_overdue')
    expect(rowTexts()[0]).toContain('(read)')
    expect(server.calls).toHaveLength(callsBefore)

    // A world reset clears the list, the selection and the read state.
    await emit(es, {
      event: 'world_restarted',
      seq: 1,
      data: {
        world_generation: 1,
        tick_id: 0,
        snapshot: makeSnapshot({ world_generation: 1, tick_id: 0, last_event_seq: 0 }),
      },
    })
    await waitFor(() => expect(rows()).toHaveLength(0))
    expect(list().textContent).toContain('(no messages)')
    expect(detail().textContent).toContain(NO_ROW_SELECTED)
    expect(markRead()).toBeDisabled()

    // The same message id in the new world is unread again.
    await emit(es, msg(2, 0, OVERDUE))
    await waitFor(() => expect(rows()).toHaveLength(1))
    expect(rowTexts()[0]).toContain('m_overdue')
    expect(rowTexts()[0]).not.toContain('(read)')
    end(session)
  })

  it('clears the filters on a world reset', async () => {
    const { session, es } = await mount()
    await emit(es, msg(1, 5, OVERDUE))
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Severity' }), 'critical')
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Show' }), 'unread')
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Agent' }), 'v_scheme')
    await emit(es, {
      event: 'world_restarted',
      seq: 1,
      data: { world_generation: 1, tick_id: 0, snapshot: makeSnapshot({ world_generation: 1, tick_id: 0 }) },
    })
    await waitFor(() =>
      expect((screen.getByRole('combobox', { name: 'Severity' }) as HTMLSelectElement).selectedOptions[0].textContent).toBe(
        'All',
      ),
    )
    expect((screen.getByRole('combobox', { name: 'Show' }) as HTMLSelectElement).value).toBe(SCOPE_ALL)
    expect((screen.getByRole('combobox', { name: 'Agent' }) as HTMLSelectElement).selectedOptions[0].textContent).toBe(
      'All agents',
    )
    expect(session.getState().ui.scope).toEqual({})
    end(session)
  })

  it('keeps unread messages past the window and lets read ones leave with it', async () => {
    // The fixture depth is 3 ticks: a commit of tick 8 drops entries of ticks <= 5.
    const { session, es } = await mount()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, HELD))
    await clickRow(/m_overdue/)
    await userEvent.click(markRead())
    await waitFor(() => expect(rowTexts()[0]).toContain('(read)'))
    const note = screen.getByTestId('messages-window-note').textContent ?? ''
    expect(note).toContain('last 3 ticks')
    expect(note).toContain('at most 2,000 messages')

    await emit(es, { event: 'tick_committed', data: { tick_id: 8 }, seq: 3 })
    await waitFor(() => expect(rows()).toHaveLength(1))
    expect(rowTexts()[0]).toContain('m_held')
    // The selected row left the list: the pane returns to no selection.
    expect(detail().textContent).toContain(NO_ROW_SELECTED)
    end(session)
  })

  it('drills through an invoice_id correlation to Obligations with that obligation selected', async () => {
    const { session, es, server } = await mount()
    await emit(es, msg(1, 5, OVERDUE))
    await clickRow(/m_overdue/)
    expect(drill()).toBeEnabled()
    const callsBefore = server.calls.length
    await userEvent.click(drill())
    const ui = session.getState().ui
    expect(ui.section).toBe('obligations')
    expect(ui.selected.obligation).toBe('inv_fee_1')
    // Navigation only: the drill-through sends nothing.
    expect(server.calls).toHaveLength(callsBefore)
    end(session)
  })

  it('drills through a settlement_demand_id correlation to the invoice of that demand', async () => {
    const { session, es } = await mount()
    await emit(es, msg(1, 5, HELD))
    await clickRow(/m_held/)
    expect(drill()).toBeEnabled()
    await userEvent.click(drill())
    const ui = session.getState().ui
    expect(ui.section).toBe('obligations')
    expect(ui.selected.obligation).toBe('inv_sd_1')
    end(session)
  })

  it('switches the shell to the Obligations section on drill-through', async () => {
    const { session, es } = await connect(createServer())
    session.setSection('messages')
    render(<App session={session} />)
    await emit(es, msg(1, 5, OVERDUE))
    await clickRow(/m_overdue/)
    await userEvent.click(drill())
    await waitFor(() => expect(screen.getByRole('tab', { name: /Obligations/ })).toHaveAttribute('aria-selected', 'true'))
    expect(screen.getByRole('tab', { name: /Messages/ })).toHaveAttribute('aria-selected', 'false')
    expect(screen.queryByRole('listbox', { name: 'Messages' })).toBeNull()
    expect(session.getState().ui.selected.obligation).toBe('inv_fee_1')
    // The correlated obligation is the selected row of the section that opened.
    await waitFor(() => expect(selectedListRow()?.textContent).toContain('inv_fee_1'))
    end(session)
  })

  it('opens Obligations on the invoice of a settlement_demand_id correlation', async () => {
    const { session, es } = await connect(createServer())
    session.setSection('messages')
    // An Obligations scope that would hide the target must not survive the drill.
    session.setScope('obligationsRole', 'debtor')
    session.setScope('obligationsQueue', 'issued')
    session.setScope('obligationsAgent', 'v_scheme')
    render(<App session={session} />)
    await emit(es, msg(1, 5, HELD))
    await clickRow(/m_held/)
    await userEvent.click(drill())
    await waitFor(() => expect(screen.getByRole('tab', { name: /Obligations/ })).toHaveAttribute('aria-selected', 'true'))
    await waitFor(() => expect(selectedListRow()?.textContent).toContain('inv_sd_1'))
    end(session)
  })

  it('moves keyboard focus to the Obligations list after a drill-through by click', async () => {
    // Spec 60 §Web client, Sections (handoff 93 review follow-up 2).
    const { session, es, user } = await mountShell()
    await emit(es, msg(1, 5, HELD))
    await clickRow(/m_held/)
    await user.click(drill())

    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(screen.queryByRole('listbox', { name: 'Messages' })).toBeNull()
    expect(selectedObligation()).toContain('inv_sd_1')
    expect(document.activeElement).toBe(obligationsList())

    // The keyboard continues from the selected row, with focus still on the list.
    const before = obligationRows().findIndex((row) => row.getAttribute('aria-selected') === 'true')
    expect(obligationRows().length).toBeGreaterThan(before + 1)
    await user.keyboard('{ArrowDown}')
    await waitFor(() => expect(obligationRows()[before + 1]).toHaveAttribute('aria-selected', 'true'))
    expect(session.getState().ui.selected.obligation).not.toBe('inv_sd_1')
    expect(document.activeElement).toBe(obligationsList())
    end(session)
  })

  it('moves keyboard focus to the Obligations list after a drill-through by keyboard', async () => {
    const { session, es, user } = await mountShell()
    await emit(es, msg(1, 5, OVERDUE))
    await clickRow(/m_overdue/)
    drill().focus()
    expect(drill()).toHaveFocus()
    await user.keyboard('{Enter}')

    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(selectedObligation()).toContain('inv_fee_1')
    expect(document.activeElement).toBe(obligationsList())
    // Focus did not fall to the page when the button that held it went away.
    expect(document.activeElement).not.toBe(document.body)

    await user.keyboard('{Home}')
    await waitFor(() => expect(obligationRows()[0]).toHaveAttribute('aria-selected', 'true'))
    expect(document.activeElement).toBe(obligationsList())
    // The section keys still work from the list: it is not a text entry.
    await user.keyboard('6')
    await waitFor(() => expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true'))
    end(session)
  })

  it('moves keyboard focus to the Obligations list under StrictMode, as the page entry point renders the app', async () => {
    // frontend/src/main.tsx wraps the app in StrictMode: effects run twice on
    // mount in development. The focus request is taken once all the same.
    const server = createServer()
    const session = newSession(server)
    session.setSection('messages')
    render(
      <StrictMode>
        <App session={session} />
      </StrictMode>,
    )
    await settle()
    const es = MockEventSource.last
    es.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    await emit(es, msg(1, 5, OVERDUE))
    await clickRow(/m_overdue/)
    await userEvent.click(drill())
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(selectedObligation()).toContain('inv_fee_1')
    expect(document.activeElement).toBe(obligationsList())
    end(session)
  })

  it('leaves focus in Messages when the drill-through finds no obligation, open or closed', async () => {
    const { session, es, user } = await mountShell()
    await emit(es, msg(1, 5, { ...OVERDUE, message_id: 'm_paid', invoice_id: 'inv_already_paid' }))
    await clickRow(/m_paid/)
    drill().focus()
    await user.keyboard('{Enter}')
    expect(await screen.findByTestId('messages-drill-note')).toHaveTextContent(
      'No obligation matches inv_already_paid: it is not open and retained history does not hold it.',
    )
    // The shell says the same where every in-app link reports a miss.
    expect(screen.getByTestId('link-notice')).toHaveTextContent('inv_already_paid')
    expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('listbox', { name: 'Obligations' })).toBeNull()
    // Focus stays on the control the operator used, inside Messages.
    expect(document.activeElement).toBe(drill())
    expect(selectedListRow()?.textContent).toContain('m_paid')

    // The miss asked for no focus: opening Obligations afterwards takes none.
    drill().blur()
    await user.keyboard('5')
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(document.activeElement).not.toBe(obligationsList())
    expect(obligationsList().contains(document.activeElement)).toBe(false)
    expect(selectedObligation()).toBeNull()
    end(session)
  })

  it('does not move focus into the list when Obligations is opened by key 5 or by its tab', async () => {
    const { session, user } = await mountShell()
    await user.keyboard('5')
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(document.activeElement).toBe(document.body)
    expect(document.activeElement).not.toBe(obligationsList())

    await user.keyboard('6')
    await waitFor(() => expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true'))
    await user.click(sectionTab(/Obligations/))
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    // A click leaves focus on the tab that was clicked.
    expect(document.activeElement).toBe(sectionTab(/Obligations/))
    expect(document.activeElement).not.toBe(obligationsList())
    end(session)
  })

  it('takes focus once per drill-through: a later visit to Obligations does not steal it', async () => {
    const { session, es, user } = await mountShell()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, HELD))
    await clickRow(/m_overdue/)
    await user.click(drill())
    await waitFor(() => expect(document.activeElement).toBe(obligationsList()))

    // Back to Messages and to Obligations again by key: no drill, no focus move.
    await user.keyboard('6')
    await waitFor(() => expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true'))
    await user.keyboard('5')
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(document.activeElement).not.toBe(obligationsList())
    // The row the drill-through selected is still the selected row.
    expect(selectedObligation()).toContain('inv_fee_1')

    // By the section tab, with focus held by that tab.
    await user.click(sectionTab(/Messages/))
    await user.click(sectionTab(/Obligations/))
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(document.activeElement).toBe(sectionTab(/Obligations/))

    // A second drill-through is a new request and moves focus again.
    await user.click(sectionTab(/Messages/))
    await clickRow(/m_held/)
    await user.click(drill())
    await waitFor(() => expect(document.activeElement).toBe(obligationsList()))
    expect(selectedObligation()).toContain('inv_sd_1')

    // And a drill-through to the row that is already selected does too.
    await user.click(sectionTab(/Messages/))
    await clickRow(/m_held/)
    drill().focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(document.activeElement).toBe(obligationsList()))
    expect(selectedObligation()).toContain('inv_sd_1')
    end(session)
  })

  it('keeps Mark read and Open in Obligations available while no stream is live', async () => {
    // Spec 60 §Web client, Shell (handoff 93 review follow-up 1): only
    // commands are disabled without a stream. These two are client-local.
    const { session, es, server, user } = await mountShell()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, PLAIN))
    await clickRow(/m_overdue/)

    session.exit()
    await settle()
    expect(session.getState().conn).toBe('exited')
    expect(markRead()).toBeEnabled()
    expect(markRead()).not.toHaveAttribute('aria-disabled', 'true')
    expect(drill()).toBeEnabled()
    // The filters and the list are usable too.
    for (const name of ['Severity', 'Agent', 'Show']) expect(screen.getByRole('combobox', { name })).toBeEnabled()
    await clickRow(/m_plain/)
    expect(detail().textContent).toContain('m_plain')
    expect(drill()).toBeDisabled()
    await clickRow(/m_overdue/)

    const callsBefore = server.calls.length
    await user.click(markRead())
    await waitFor(() => expect(rowTexts()[0]).toContain('(read)'))
    expect(session.getState().messages[0].message.read).toBe(true)

    await user.click(drill())
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(selectedObligation()).toContain('inv_fee_1')
    expect(document.activeElement).toBe(obligationsList())
    // Nothing was sent, and the session is still closed.
    expect(server.calls).toHaveLength(callsBefore)
    expect(session.getState().conn).toBe('exited')
    // In Obligations the row is selected and shown, and its actions are disabled.
    for (const name of ['Pay now', 'Hold', 'Release hold']) expect(screen.getByRole('button', { name })).toBeDisabled()
    expect(screen.getByRole('region', { name: 'Obligations detail' }).textContent).toContain('inv_fee_1')
    end(session)
  })

  it('disables drill-through for a message without correlation ids and with no selection', async () => {
    const { session, es } = await mount()
    expect(drill()).toBeDisabled()
    expect(markRead()).toBeDisabled()
    await emit(es, msg(1, 5, PLAIN), msg(2, 5, OVERDUE))
    await clickRow(/m_plain/)
    expect(markRead()).toBeEnabled()
    expect(drill()).toBeDisabled()
    await clickRow(/m_overdue/)
    expect(drill()).toBeEnabled()
    end(session)
  })

  it('invents nothing for a message that carries no severity, agent or correlation keys', async () => {
    const { session, es } = await mount()
    // The payload has only what it has: no key is filled in for it.
    await emit(
      es,
      { event: 'operator_message_event', seq: 1, data: { tick_id: 5, message_id: 'm_bare', body: 'bare notice' } },
      msg(2, 5, { ...OVERDUE, agent_id: '' }),
    )
    await waitFor(() => expect(rows()).toHaveLength(2))
    expect(rowTexts()[0]).toBe('- · - · agent=- · entity=- · T5 · id=m_bare · bare notice')
    expect(rowTexts()[1]).toContain('agent=- · entity=inv_fee_1')

    await clickRow(/m_bare/)
    expect(markRead()).toBeEnabled()
    expect(drill()).toBeDisabled()
    const text = detail().textContent ?? ''
    expect(text).toContain('message_id: m_bare')
    expect(text).toContain('read: false')
    expect(text).not.toContain('severity')
    expect(text).not.toContain('agent_id')
    expect(text).not.toContain('invoice_id')
    expect(text).not.toContain('settlement_demand_id')

    // No severity: listed under All only, never under an invented default.
    const severity = screen.getByRole('combobox', { name: 'Severity' })
    for (const value of ['info', 'warning', 'critical']) {
      await userEvent.selectOptions(severity, value)
      await waitFor(() => expect(rowTexts().some((t) => t.includes('m_bare'))).toBe(false))
    }
    await userEvent.selectOptions(severity, 'All')
    await waitFor(() => expect(rows()).toHaveLength(2))
    end(session)
  })

  it('shows the invoice as the entity when a message carries both correlation ids', async () => {
    const { session, es } = await mount()
    await emit(es, msg(1, 5, { ...HELD, message_id: 'm_both', invoice_id: 'inv_sd_1' }))
    await waitFor(() => expect(rows()).toHaveLength(1))
    expect(rowTexts()[0]).toContain('entity=inv_sd_1')
    await clickRow(/m_both/)
    // The row stays compact; the pane has both ids.
    expect(detail().textContent).toContain('invoice_id: inv_sd_1')
    expect(detail().textContent).toContain('settlement_demand_id: sd_clearing')
    end(session)
  })

  it('says so when no obligation matches, and stays in Messages', async () => {
    const { session, es, server } = await mount()
    session.setSection('messages')
    await emit(es, msg(1, 5, { ...OVERDUE, message_id: 'm_paid', invoice_id: 'inv_already_paid' }), msg(2, 5, HELD))
    await clickRow(/m_paid/)
    expect(screen.queryByTestId('messages-drill-note')).toBeNull()
    const reads = closedReads(server).length
    await userEvent.click(drill())
    const note = await screen.findByTestId('messages-drill-note')
    expect(note.textContent).toBe('No obligation matches inv_already_paid: it is not open and retained history does not hold it.')
    // The held closed rows did not have it, so retained history was read once more.
    expect(closedReads(server)).toHaveLength(reads + 1)
    expect(session.getState().ui.section).toBe('messages')
    expect(session.getState().ui.selected.obligation).toBeNull()
    // The note belongs to that message only.
    await clickRow(/m_held/)
    expect(screen.queryByTestId('messages-drill-note')).toBeNull()
    // It is the note of one attempt: selecting the message again does not
    // bring it back.
    await clickRow(/m_paid/)
    expect(selectedListRow()?.textContent).toContain('m_paid')
    expect(screen.queryByTestId('messages-drill-note')).toBeNull()
    end(session)
  })

  it('does not fall back to the settlement demand when the invoice a message names is no longer open', async () => {
    // The demand id is shared by many invoices: `sd_clearing` is open as
    // `inv_sd_1`, which is another invoice than the one this message names.
    const { session, es } = await mount()
    session.setSection('messages')
    await emit(es, msg(1, 5, { ...HELD, message_id: 'm_closed', invoice_id: 'inv_already_paid' }))
    await clickRow(/m_closed/)
    expect(rowTexts()[0]).toContain('entity=inv_already_paid')
    expect(drill()).toBeEnabled()
    await userEvent.click(drill())
    const note = await screen.findByTestId('messages-drill-note')
    expect(note.textContent).toContain('No obligation matches inv_already_paid')
    expect(session.getState().ui.section).toBe('messages')
    expect(session.getState().ui.selected.obligation).toBeNull()
    expect(session.getState().ui.scope).toEqual({})
    // The message is still the selected row of the list that is still shown.
    expect(selectedListRow()?.textContent).toContain('m_closed')
    end(session)
  })

  it('keeps keyboard focus on Mark read after it marks the message read', async () => {
    // Criterion 18. A native `disabled` button cannot hold focus: the browser
    // drops it to the page. (jsdom leaves `activeElement` on a disabled
    // button, so the attribute is asserted as well.)
    const { session, es, server } = await mount()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, HELD))
    await clickRow(/m_overdue/)
    const control = markRead()
    control.focus()
    expect(control).toHaveFocus()

    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(rowTexts()[0]).toContain('(read)'))
    expect(markRead()).toBe(control)
    expect(document.activeElement).toBe(control)
    expect(control).not.toBeDisabled()
    expect(control).toHaveAttribute('aria-disabled', 'true')
    expect(control.tabIndex).toBe(0)

    // A second Enter on the read message does nothing, and focus stays.
    const stateBefore = session.getState()
    const callsBefore = server.calls.length
    await userEvent.keyboard('{Enter}')
    await userEvent.keyboard(' ')
    await settle()
    expect(session.getState()).toBe(stateBefore)
    expect(server.calls).toHaveLength(callsBefore)
    expect(document.activeElement).toBe(control)

    // The keyboard goes on from the button: the next stop is the other action.
    await userEvent.tab()
    expect(drill()).toHaveFocus()
    end(session)
  })

  it('offers no payment or control action', async () => {
    const { session, es, server } = await mount()
    await emit(es, msg(1, 5, OVERDUE))
    await clickRow(/m_overdue/)
    expect(screen.queryByRole('button', { name: /pay now/i })).toBeNull()
    expect(screen.queryByRole('button', { name: /hold/i })).toBeNull()
    // The controls are the filter reset and the two message actions; every
    // other button is an in-app link of the detail pane.
    const buttons = screen.getAllByRole('button')
    expect(buttons.filter((b) => !b.classList.contains('link')).map((b) => b.textContent)).toEqual([
      'Clear filters',
      'Mark read',
      'Open in Obligations',
    ])
    const links = buttons.filter((b) => b.classList.contains('link') && !isFlowLink(b))
    expect(links.map((b) => [b.textContent, b.getAttribute('data-link-kind')])).toEqual([
      ['v_issuer', 'party'],
      ['inv_fee_1', 'invoice'],
    ])
    for (const link of links) expect(detail()).toContainElement(link)
    // Handoff 103: the party id is followed by `Open in Flows`. An invoice
    // is no node of the diagram, so it has no such action.
    const flowLinks = buttons.filter(isFlowLink)
    expect(flowLinks.map((b) => [b.textContent, b.getAttribute('aria-label')])).toEqual([['Open in Flows', 'Open in Flows: v_issuer']])
    for (const link of flowLinks) expect(detail()).toContainElement(link)
    await userEvent.click(markRead())
    await settle()
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    end(session)
  })

  it('shows every field of the selected message in the detail pane', async () => {
    const { session, es } = await mount()
    expect(detail().textContent).toContain(NO_ROW_SELECTED)
    await emit(es, msg(1, 5, { ...OVERDUE, unpaid_aggregate: { amount: '42.10', currency: 'USD' } }), msg(2, 5, HELD))
    // Messages arrived, none selected yet.
    expect(detail().textContent).toContain(NO_ROW_SELECTED)

    await clickRow(/m_overdue/)
    await waitFor(() => expect(detail().textContent).not.toContain(NO_ROW_SELECTED))
    const text = detail().textContent ?? ''
    expect(text).toContain('payment_overdue m_overdue')
    expect(text).toContain('body: fee invoice is past its due date')
    expect(text).toContain('read: false')
    expect(text).toContain('invoice_id: inv_fee_1')
    expect(text).toContain('settlement_demand_id: null')
    expect(text).toContain('message_id: m_overdue')
    expect(text).toContain('severity: warning')
    expect(text).toContain('agent_id: v_issuer')
    expect(text).toContain('arrival_tick: 5')
    // Nested values are shown in full.
    expect(text).toContain('unpaid_aggregate: {"amount": "42.10", "currency": "USD"}')

    // Selecting another row replaces the pane.
    await clickRow(/m_held/)
    await waitFor(() => expect(detail().textContent).toContain('autopay_skipped_hold m_held'))
    expect(detail().textContent).toContain('settlement_demand_id: sd_clearing')
    expect(detail().textContent).not.toContain('m_overdue')
    end(session)
  })

  it('treats a selection the filters hide as no selection', async () => {
    const { session, es } = await mount()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, PLAIN))
    await clickRow(/m_overdue/)
    expect(drill()).toBeEnabled()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Severity' }), 'critical')
    await waitFor(() => expect(rows()).toHaveLength(1))
    expect(detail().textContent).toContain(NO_ROW_SELECTED)
    expect(markRead()).toBeDisabled()
    expect(drill()).toBeDisabled()
    expect(rows()[0]).toHaveAttribute('aria-selected', 'false')
    end(session)
  })

  it('renders payload text literally, never as markup', async () => {
    const { session, es } = await mount()
    await emit(es, msg(1, 5, { ...PLAIN, body: '<b>bold</b> [Payables][x] & <script>bad()</script>' }))
    await clickRow(/m_plain/)
    expect(rowTexts()[0]).toContain('<b>bold</b> [Payables][x] & <script>bad()</script>')
    expect(detail().textContent).toContain('body: <b>bold</b> [Payables][x] & <script>bad()</script>')
    expect(document.querySelector('b')).toBeNull()
    expect(document.querySelector('script')).toBeNull()
    end(session)
  })

  it('is operable from the keyboard', async () => {
    const { session, es } = await mount()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, HELD))
    await waitFor(() => expect(rows()).toHaveLength(2))

    // Filters, both buttons, the list and the pane are in the tab order.
    for (const name of ['Severity', 'Agent', 'Show']) {
      expect(screen.getByRole('combobox', { name }).tagName).toBe('SELECT')
    }
    expect(markRead().tagName).toBe('BUTTON')
    expect(drill().tagName).toBe('BUTTON')
    expect(list()).toHaveAttribute('tabindex', '0')
    expect(detail()).toHaveAttribute('tabindex', '0')

    list().focus()
    fireEvent.keyDown(list(), { key: 'ArrowDown' })
    await waitFor(() => expect(rows()[0]).toHaveAttribute('aria-selected', 'true'))
    fireEvent.keyDown(list(), { key: 'ArrowDown' })
    await waitFor(() => expect(rows()[1]).toHaveAttribute('aria-selected', 'true'))
    expect(detail().textContent).toContain('m_held')

    markRead().focus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(rowTexts()[1]).toContain('(read)'))
    drill().focus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(session.getState().ui.section).toBe('obligations'))
    expect(session.getState().ui.selected.obligation).toBe('inv_sd_1')
    end(session)
  })
})

// ---------------------------------------------------------------- handoff 94

const OVERDUE_2: Payload = {
  message_id: 'm_overdue_2',
  severity: 'critical',
  message_type: 'payment_overdue',
  agent_id: 'v_scheme',
  invoice_id: 'inv_sd_1',
  settlement_demand_id: 'sd_clearing',
  body: 'Second NOTICE for the clearing invoice',
}
/** A message with no `tick_id` and no other optional key. */
const BARE: Envelope = { event: 'operator_message_event', seq: 5, data: { message_id: 'm_bare', body: 'bare notice' } }

/** Five held messages over ticks 3 to 5, one of them without a tick. */
async function mountFive() {
  const mounted = await mount()
  await emit(mounted.es, msg(1, 3, OVERDUE), msg(2, 4, HELD), msg(3, 5, PLAIN), msg(4, 5, OVERDUE_2), BARE)
  await waitFor(() => expect(rows()).toHaveLength(5))
  return mounted
}

const ALL_FIVE = ['m_overdue', 'm_held', 'm_plain', 'm_overdue_2', 'm_bare']
const ids = () => rowTexts().map((text) => /id=(\S+)/.exec(text)?.[1] ?? '')
const combo = (name: string) => screen.getByRole<HTMLSelectElement>('combobox', { name })
const optionTexts = (name: string) => within(combo(name)).getAllByRole('option').map((o) => o.textContent)
const tickBox = (name: string) => screen.getByRole<HTMLInputElement>('spinbutton', { name })
const textBox = () => screen.getByRole<HTMLInputElement>('searchbox', { name: 'Text' })
const clear = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Clear filters' })
const paneLink = (name: string) => within(detail()).getByRole<HTMLButtonElement>('button', { name })
const statusSwitch = () => screen.getByRole<HTMLSelectElement>('combobox', { name: 'Status' })

function type(el: HTMLElement, value: string) {
  fireEvent.change(el, { target: { value } })
}

/** Retained history with one invoice that was paid: a closed obligation. */
function closedHistory(): HistoryRecord[] {
  return [
    rec(1, 3, 'invoice_transaction_event', {
      invoice_id: 'inv_old',
      invoice_category: 'fee',
      fee_id: 'fee_scheme',
      invoice_issue_date: '2030-03-04',
      payment_due_date: '2030-03-05',
      creditor_agent_id: 'v_scheme',
      debtor_agent_id: 'v_issuer',
      amount: { amount: '3.00', currency: 'USD' },
      payable: true,
    }),
    rec(2, 4, 'settlement_resolution_event', { invoice_id: 'inv_old', mode: 'manual', final_status: 'paid' }),
  ]
}
const closedServer = () => createServer({ snapshot: makeSnapshot({ last_event_seq: 2 }), records: closedHistory() })
const OLD: Payload = { ...OVERDUE, message_id: 'm_old', invoice_id: 'inv_old', body: 'an invoice that has since been paid' }

describe('Messages section: filters, closed drill-through and links (handoff 94)', () => {
  beforeEach(() => MockEventSource.reset())

  it('filters by message type, with options built from the held messages', async () => {
    const { session, es } = await mountFive()
    expect(optionTexts('Message type')).toEqual(['All', 'advisement_unmapped', 'autopay_skipped_hold', 'payment_overdue'])
    await userEvent.selectOptions(combo('Message type'), 'payment_overdue')
    await waitFor(() => expect(ids()).toEqual(['m_overdue', 'm_overdue_2']))
    expect(session.getState().ui.scope['f:messages:type']).toBe('payment_overdue')
    await userEvent.selectOptions(combo('Message type'), 'advisement_unmapped')
    await waitFor(() => expect(ids()).toEqual(['m_plain']))
    // A type that arrives later is offered at once.
    await emit(es, msg(6, 5, { ...PLAIN, message_id: 'm_new', message_type: 'non_payment_warning' }))
    await waitFor(() => expect(optionTexts('Message type')).toContain('non_payment_warning'))
    expect(ids()).toEqual(['m_plain'])
    await userEvent.selectOptions(combo('Message type'), 'All')
    // A message that carries no type is listed under All only.
    await waitFor(() => expect(ids()).toEqual([...ALL_FIVE, 'm_new']))
    end(session)
  })

  it('filters by an inclusive tick range on the payload tick_id', async () => {
    const { session } = await mountFive()
    type(tickBox('Tick from'), '4')
    // The message with no tick_id is hidden while a bound is set.
    await waitFor(() => expect(ids()).toEqual(['m_held', 'm_plain', 'm_overdue_2']))
    type(tickBox('Tick to'), '4')
    await waitFor(() => expect(ids()).toEqual(['m_held']))
    type(tickBox('Tick from'), '')
    type(tickBox('Tick to'), '3')
    await waitFor(() => expect(ids()).toEqual(['m_overdue']))
    expect(session.getState().ui.scope['f:messages:tickTo']).toBe('3')
    type(tickBox('Tick to'), '')
    await waitFor(() => expect(ids()).toEqual(ALL_FIVE))
    end(session)
  })

  it('filters by correlation: with an invoice or demand, or without', async () => {
    const { session } = await mountFive()
    expect(optionTexts('Correlation')).toEqual(['All', 'with invoice or demand', 'without correlation'])
    await userEvent.selectOptions(combo('Correlation'), 'with invoice or demand')
    await waitFor(() => expect(ids()).toEqual(['m_overdue', 'm_held', 'm_overdue_2']))
    await userEvent.selectOptions(combo('Correlation'), 'without correlation')
    await waitFor(() => expect(ids()).toEqual(['m_plain', 'm_bare']))
    end(session)
  })

  it('filters by text on message type, body, invoice id, settlement demand id and message id', async () => {
    const { session } = await mountFive()
    const cases: [string, string[]][] = [
      // Message type; the match ignores case.
      ['ADVISEMENT_', ['m_plain']],
      // Body.
      ['on hold', ['m_held']],
      ['second notice', ['m_overdue_2']],
      // Invoice id.
      ['inv_fee', ['m_overdue']],
      // Settlement demand id: also of the row whose line shows its invoice.
      ['sd_clear', ['m_held', 'm_overdue_2']],
      // Message id.
      ['m_bare', ['m_bare']],
      ['no such text', []],
      ['', ALL_FIVE],
    ]
    for (const [text, expected] of cases) {
      type(textBox(), text)
      await waitFor(() => expect(ids()).toEqual(expected))
    }
    end(session)
  })

  it('filters by text on the visible line: tokens no searched payload field carries', async () => {
    // Spec 60 Filter rules: the text box matches the row's visible line as
    // well as the payload ids named for the view. Each token below is on the
    // line only: `agent_id`, `severity`, `tick_id` and `simulation_date` are
    // not text fields of Messages, and the tags are the line's own.
    const { session } = await mountFive()
    expect(rowTexts()[2]).toBe(
      'critical · advisement_unmapped · agent=v_scheme · entity=- · T5 [2030-03-06] · id=m_plain · unsolicited advisement with no mapping',
    )
    const cases: [string, string[]][] = [
      // The agent tag; the match ignores case.
      ['agent=v_scheme', ['m_plain', 'm_overdue_2']],
      ['AGENT=V_ISS', ['m_overdue', 'm_held']],
      // A message that names no agent shows `agent=-`.
      ['agent=-', ['m_bare']],
      // The entity tag of an uncorrelated message.
      ['entity=-', ['m_plain', 'm_bare']],
      // The entity tag shows the invoice when a message carries both ids, so
      // the demand's tag is on one line though two payloads name the demand.
      ['entity=sd_clearing', ['m_held']],
      // The tick tag and the date beside it.
      ['t4 [2030-03-06]', ['m_held']],
      ['· T3 ', ['m_overdue']],
      // The severity column.
      ['critical · ', ['m_plain', 'm_overdue_2']],
      // The separator between the id tag and the body.
      ['id=m_held · autopay', ['m_held']],
      // No line says `(read)` yet.
      ['(read)', []],
      ['', ALL_FIVE],
    ]
    for (const [text, expected] of cases) {
      type(textBox(), text)
      await waitFor(() => expect(ids()).toEqual(expected))
    }
    // `(read)` is client-local and written on the line alone: no payload
    // field carries it.
    await clickRow(/id=m_held/)
    await userEvent.click(markRead())
    await waitFor(() => expect(rowTexts()[1]).toContain('(read)'))
    type(textBox(), '(READ)')
    await waitFor(() => expect(ids()).toEqual(['m_held']))
    expect(session.getState().messages.find((entry) => entry.message.message_id === 'm_held')?.message.read).toBe(true)
    type(textBox(), '')
    await waitFor(() => expect(ids()).toEqual(ALL_FIVE))
    end(session)
  })

  it('gives the list and the detail pane grid tracks with real minimums, so neither runs under the other', async () => {
    // LAY-1. jsdom has no layout: this pins the classes. The track minimums
    // are those of the list (`min-h-32` = 8rem) and the pane (`min-h-24` =
    // 6rem); the same grid as LogSection and Obligations.
    const { session } = await mountFive()
    const grid = list().parentElement as HTMLElement
    expect(Array.from(grid.children)).toEqual([list(), detail()])
    expect(grid).toHaveClass('grid', 'grid-rows-[minmax(8rem,3fr)_minmax(6rem,2fr)]')
    expect(grid.className).not.toContain('minmax(0,')
    expect(list()).toHaveClass('min-h-32', 'overflow-auto')
    expect(detail()).toHaveClass('min-h-24', 'overflow-auto')
    end(session)
  })

  it('combines the filters and resets all of them with Clear filters', async () => {
    const { session, es } = await mountFive()
    expect(clear()).toBeDisabled()
    await clickRow(/m_held/)
    await userEvent.click(markRead())
    await userEvent.selectOptions(combo('Severity'), 'critical')
    await userEvent.selectOptions(combo('Agent'), 'v_scheme')
    await userEvent.selectOptions(combo('Show'), 'unread')
    await userEvent.selectOptions(combo('Message type'), 'payment_overdue')
    await userEvent.selectOptions(combo('Correlation'), 'with invoice or demand')
    type(tickBox('Tick from'), '5')
    type(tickBox('Tick to'), '5')
    type(textBox(), 'clearing')
    await waitFor(() => expect(ids()).toEqual(['m_overdue_2']))
    expect(screen.getByTestId('messages-counts').textContent).toBe('1 shown · 4 unread · 5 held')
    expect(session.getState().ui.scope).toEqual({
      messagesSeverity: 'critical',
      messagesAgent: 'v_scheme',
      messagesRead: 'unread',
      'f:messages:type': 'payment_overdue',
      'f:messages:correlation': 'with',
      'f:messages:tickFrom': '5',
      'f:messages:tickTo': '5',
      'f:messages:text': 'clearing',
    })

    expect(clear()).toBeEnabled()
    await userEvent.click(clear())
    await waitFor(() => expect(ids()).toEqual(ALL_FIVE))
    for (const name of ['Severity', 'Show', 'Message type', 'Correlation']) {
      expect(combo(name).selectedOptions[0].textContent).toBe('All')
    }
    expect(combo('Agent').selectedOptions[0].textContent).toBe('All agents')
    expect(tickBox('Tick from').value).toBe('')
    expect(tickBox('Tick to').value).toBe('')
    expect(textBox().value).toBe('')
    expect(Object.values(session.getState().ui.scope).filter((v) => v !== undefined)).toEqual([])
    expect(clear()).toBeDisabled()
    // Clearing the filters is not a world reset: the read mark stays.
    expect(rowTexts()[1]).toContain('(read)')
    // A new message is shown under the cleared filters.
    await emit(es, msg(6, 5, { ...PLAIN, message_id: 'm_new' }))
    await waitFor(() => expect(ids()).toEqual([...ALL_FIVE, 'm_new']))
    end(session)
  })

  it('makes no request and changes nothing held when a filter changes', async () => {
    // Criterion 7.
    const { session, server } = await mountFive()
    const calls = server.calls.length
    const before = session.getState()
    await userEvent.selectOptions(combo('Severity'), 'warning')
    await userEvent.selectOptions(combo('Message type'), 'payment_overdue')
    await userEvent.selectOptions(combo('Correlation'), 'with invoice or demand')
    type(tickBox('Tick from'), '1')
    type(textBox(), 'fee')
    await waitFor(() => expect(ids()).toEqual(['m_overdue']))
    expect(screen.getByTestId('messages-counts').textContent).toBe('1 shown · 5 unread · 5 held')
    await userEvent.click(clear())
    await waitFor(() => expect(ids()).toEqual(ALL_FIVE))
    expect(server.calls).toHaveLength(calls)
    const after = session.getState()
    expect(after.snapshot).toBe(before.snapshot)
    expect(after.messages).toBe(before.messages)
    expect(after.closed).toBe(before.closed)
    end(session)
  })

  it('shows a selection a filter hides as no selection, and returns it when the filter is cleared', async () => {
    const { session } = await mountFive()
    await clickRow(/id=m_overdue ·/)
    expect(drill()).toBeEnabled()
    expect(detail().textContent).toContain('message_id: m_overdue')

    type(textBox(), 'advisement')
    await waitFor(() => expect(ids()).toEqual(['m_plain']))
    expect(rows()[0]).toHaveAttribute('aria-selected', 'false')
    expect(detail().textContent).toContain(NO_ROW_SELECTED)
    expect(markRead()).toBeDisabled()
    expect(drill()).toBeDisabled()
    // The stored selection is untouched.
    const stored = session.getState().ui.selected.message
    expect(stored).not.toBeNull()

    await userEvent.click(clear())
    await waitFor(() => expect(ids()).toEqual(ALL_FIVE))
    expect(session.getState().ui.selected.message).toBe(stored)
    expect(rows()[0]).toHaveAttribute('aria-selected', 'true')
    expect(detail().textContent).toContain('message_id: m_overdue')
    expect(markRead()).toBeEnabled()
    expect(drill()).toBeEnabled()
    end(session)
  })

  it('keeps every filter a real, labelled control inside the filter bar', async () => {
    const { session } = await mountFive()
    const bar = screen.getByRole('group', { name: 'Messages filters' })
    for (const name of ['Severity', 'Show', 'Message type', 'Correlation']) {
      expect(combo(name).tagName).toBe('SELECT')
      expect(bar).toContainElement(combo(name))
    }
    expect(combo('Agent').tagName).toBe('SELECT')
    expect(bar).toContainElement(tickBox('Tick from'))
    expect(bar).toContainElement(tickBox('Tick to'))
    expect(bar).toContainElement(textBox())
    expect(bar).toContainElement(clear())
    // By keyboard: type in the text box, then Clear filters with Enter.
    const user = userEvent.setup()
    textBox().focus()
    await user.keyboard('bare')
    await waitFor(() => expect(ids()).toEqual(['m_bare']))
    await user.tab()
    expect(clear()).toHaveFocus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(ids()).toEqual(ALL_FIVE))
    end(session)
  })

  it('drills through to a closed retained obligation: Obligations moves to Closed and selects it', async () => {
    // Spec 60 §Web client, Sections: after handoff 94 a closed retained
    // obligation is a match.
    const { session, es, user } = await mountShell(closedServer())
    await emit(es, msg(3, 5, OLD))
    await clickRow(/m_old/)
    expect(session.getState().ui.scope.obligationsStatus).toBeUndefined()
    await user.click(drill())

    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(screen.queryByRole('listbox', { name: 'Messages' })).toBeNull()
    expect(statusSwitch().value).toBe('closed')
    expect(selectedObligation()).toContain('inv_old · closed · ')
    expect(session.getState().ui.selected.obligation).toBe('inv_old')
    // The scope moved to where the row is listed.
    expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Agent' }).value).toBe('v_scheme')
    expect(document.activeElement).toBe(obligationsList())
    // A closed row has no payment action.
    for (const name of ['Pay now', 'Hold', 'Release hold']) expect(screen.getByRole('button', { name })).toBeDisabled()
    expect(screen.getByRole('region', { name: 'Obligations detail' }).textContent).toContain('final_status: paid')
    end(session)
  })

  it('stays on All when All was selected, for a closed and for an open obligation', async () => {
    const { session, es, user } = await mountShell(closedServer())
    await emit(es, msg(3, 5, OLD), msg(4, 5, OVERDUE))
    session.setObligationStatus('all')
    await settle()

    await clickRow(/m_old/)
    await user.click(drill())
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(statusSwitch().value).toBe('all')
    expect(selectedObligation()).toContain('inv_old · closed · ')
    expect(document.activeElement).toBe(obligationsList())

    await user.click(sectionTab(/Messages/))
    await clickRow(/m_overdue/)
    await user.click(drill())
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(statusSwitch().value).toBe('all')
    expect(selectedObligation()).toContain('inv_fee_1 · open · ')
    expect(document.activeElement).toBe(obligationsList())
    end(session)
  })

  it('moves Obligations from Closed to Open for an open obligation', async () => {
    const { session, es, user } = await mountShell(closedServer())
    await emit(es, msg(3, 5, OVERDUE))
    session.setObligationStatus('closed')
    await settle()
    await clickRow(/m_overdue/)
    await user.click(drill())
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(statusSwitch().value).toBe('open')
    expect(selectedObligation()).toContain('inv_fee_1 · open · ')
    expect(document.activeElement).toBe(obligationsList())
    end(session)
  })

  it('reads retained history once more for an obligation closed since the last read', async () => {
    const server = closedServer()
    const { session, es, user } = await mountShell(server)
    const reads = closedReads(server).length
    expect(reads).toBe(1)
    // Closed after the connect read: the held closed rows do not have it.
    server.records.push(
      rec(3, 5, 'invoice_transaction_event', {
        invoice_id: 'inv_recent',
        creditor_agent_id: 'v_issuer',
        debtor_agent_id: 'v_scheme',
        payable: true,
      }),
      rec(4, 5, 'settlement_resolution_event', { invoice_id: 'inv_recent', final_status: 'paid' }),
    )
    await emit(es, msg(5, 5, { ...OLD, message_id: 'm_recent', invoice_id: 'inv_recent' }))
    await clickRow(/m_recent/)
    await user.click(drill())
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(closedReads(server).length).toBeGreaterThan(reads)
    expect(statusSwitch().value).toBe('closed')
    await waitFor(() => expect(selectedObligation()).toContain('inv_recent · closed'))
    expect(document.activeElement).toBe(obligationsList())
    expect(screen.queryByTestId('link-notice')).toBeNull()
    end(session)
  })

  it('says why when a drill-through misses while no stream is live, and sends nothing', async () => {
    const server = closedServer()
    const { session, es, user } = await mountShell(server)
    await emit(es, msg(3, 5, { ...OLD, message_id: 'm_unknown', invoice_id: 'inv_unknown' }), msg(4, 5, OLD))
    session.exit()
    await settle()
    const calls = server.calls.length
    await clickRow(/m_unknown/)
    await user.click(drill())
    expect(await screen.findByTestId('messages-drill-note')).toHaveTextContent(
      'No obligation matches inv_unknown: it is not open, and closed obligations are not read while no stream is live.',
    )
    expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true')
    // A closed obligation read before the stream went is still a match.
    await clickRow(/m_old/)
    expect(screen.queryByTestId('messages-drill-note')).toBeNull()
    await user.click(drill())
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(selectedObligation()).toContain('inv_old · closed')
    expect(server.calls).toHaveLength(calls)
    end(session)
  })

  it('says that closed obligations could not be read when a drill-through misses after a failed read', async () => {
    const server = closedServer()
    const { session, es, user } = await mountShell(server)
    await emit(es, msg(3, 5, { ...OLD, message_id: 'm_unknown', invoice_id: 'inv_unknown' }))
    // The held rows do not have the invoice, so retained history is read
    // again, and that read fails.
    server.handlers['GET /history/events'] = () => ({ status: 503, body: { detail: { rejection_reason: 'history_unavailable' } } })
    const reads = closedReads(server).length
    await clickRow(/m_unknown/)
    await user.click(drill())
    expect(await screen.findByTestId('messages-drill-note')).toHaveTextContent(
      'No obligation matches inv_unknown: it is not open, and closed obligations could not be read.',
    )
    expect(closedReads(server)).toHaveLength(reads + 1)
    expect(session.getState().closed.status).toBe('failed')
    expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true')
    expect(selectedListRow()?.textContent).toContain('m_unknown')
    end(session)
  })

  it('keeps the reason of the attempt: a Reconnect does not turn the note into a claim about retained history', async () => {
    const server = closedServer()
    const { session, es, user } = await mountShell(server)
    // Closed after the connect read: the held closed rows do not have it.
    const RECENT: Payload = { ...OLD, message_id: 'm_recent', invoice_id: 'inv_recent' }
    server.records.push(
      rec(3, 5, 'invoice_transaction_event', {
        invoice_id: 'inv_recent',
        creditor_agent_id: 'v_issuer',
        debtor_agent_id: 'v_scheme',
        payable: true,
      }),
      rec(4, 5, 'settlement_resolution_event', { invoice_id: 'inv_recent', final_status: 'paid' }),
      rec(5, 5, 'operator_message_event', msg(5, 5, RECENT).data),
    )
    server.snapshot = makeSnapshot({ last_event_seq: 5 })
    await emit(es, msg(5, 5, RECENT))
    session.exit()
    await settle()
    await clickRow(/m_recent/)
    await user.click(drill())
    const noStream = 'No obligation matches inv_recent: it is not open, and closed obligations are not read while no stream is live.'
    expect(await screen.findByTestId('messages-drill-note')).toHaveTextContent(noStream)

    // Reconnect reads retained history, which now holds the paid invoice. The
    // note is still that of the attempt made without a stream: it does not
    // say that retained history was looked at and held nothing.
    session.reconnect()
    await settle()
    MockEventSource.last.open()
    await waitFor(() => expect(session.getState().closed.records.some((r) => r.invoice.invoice_id === 'inv_recent')).toBe(true))
    expect(session.getState().conn).toBe('live')
    expect(selectedListRow()?.textContent).toContain('m_recent')
    expect(screen.getByTestId('messages-drill-note')).toHaveTextContent(noStream)
    expect(screen.getByTestId('messages-drill-note').textContent).not.toContain('retained history does not hold it')

    // The next attempt finds it.
    await user.click(drill())
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(statusSwitch().value).toBe('closed')
    expect(selectedObligation()).toContain('inv_recent · closed')
    end(session)
  })

  it('makes the invoice id of the detail pane the same drill-through', async () => {
    // Spec 60 §In-app links, Detail panes.
    const { session, es, server, user } = await mountShell(closedServer())
    await emit(es, msg(3, 5, OVERDUE), msg(4, 5, OLD), msg(5, 5, { ...OLD, message_id: 'm_unknown', invoice_id: 'inv_unknown' }))

    // An open obligation, by keyboard.
    await clickRow(/m_overdue/)
    expect(detail().textContent).toContain('invoice_id: inv_fee_1')
    expect(paneLink('inv_fee_1')).toHaveAttribute('data-link-kind', 'invoice')
    paneLink('inv_fee_1').focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(statusSwitch().value).toBe('open')
    expect(selectedObligation()).toContain('inv_fee_1 · open')
    expect(document.activeElement).toBe(obligationsList())

    // A closed retained obligation, by click.
    await user.click(sectionTab(/Messages/))
    await clickRow(/m_old/)
    await user.click(paneLink('inv_old'))
    await waitFor(() => expect(sectionTab(/Obligations/)).toHaveAttribute('aria-selected', 'true'))
    expect(statusSwitch().value).toBe('closed')
    expect(selectedObligation()).toContain('inv_old · closed')
    expect(document.activeElement).toBe(obligationsList())

    // No match: the page stays in Messages and says so.
    await user.click(sectionTab(/Messages/))
    await clickRow(/m_unknown/)
    await user.click(paneLink('inv_unknown'))
    expect(await screen.findByTestId('link-notice')).toHaveTextContent('inv_unknown')
    expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true')
    expect(selectedListRow()?.textContent).toContain('m_unknown')
    // A link navigates; it is never a payment or control request.
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    end(session)
  })

  it('makes party and product ids of the detail pane links to the World view', async () => {
    const { session, es, server } = await mount()
    session.setSection('messages')
    await emit(
      es,
      msg(1, 5, { ...PLAIN, product_id: 'p_card' }),
      msg(2, 5, { ...PLAIN, message_id: 'm_pop', agent_id: 'pop_a' }),
      msg(3, 5, { ...PLAIN, message_id: 'm_mal', agent_id: 'MAL_X' }),
    )
    const calls = server.calls.length
    await clickRow(/id=m_plain/)
    // The pane text is the literal record, links or not.
    expect(detail().textContent).toContain('agent_id: v_scheme')
    expect(detail().textContent).toContain('product_id: p_card')
    expect(
      within(detail())
        .getAllByRole('button')
        .filter((b) => !isFlowLink(b))
        .map((b) => [b.textContent, b.getAttribute('data-link-kind')]),
    ).toEqual([
      ['v_scheme', 'party'],
      ['p_card', 'product'],
    ])
    // Handoff 103: each is followed by `Open in Flows`. The World link stays.
    expect(flowLinkNames()).toEqual(['Open in Flows: v_scheme', 'Open in Flows: p_card'])

    // A vendor opens World / Agents on that vendor.
    await userEvent.click(paneLink('v_scheme'))
    let ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('agents')
    expect(ui.scope.worldAgent).toBe('v_scheme')
    expect(ui.scope.worldProduct).toBeUndefined()

    // A product opens World / Agents on its vendor with the product selected.
    session.setSection('messages')
    await userEvent.click(paneLink('p_card'))
    ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('agents')
    expect(ui.scope.worldAgent).toBe('v_issuer')
    expect(ui.scope.worldProduct).toBe('p_card')
    expect(session.consumeFocus('world-agents')).toBe(true)

    // A Pop opens World / Pops; MAL opens World / Agents.
    session.setSection('messages')
    await clickRow(/id=m_pop/)
    await userEvent.click(paneLink('pop_a'))
    ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('pops')
    expect(ui.scope.worldPop).toBe('pop_a')

    session.setSection('messages')
    await clickRow(/id=m_mal/)
    await userEvent.click(paneLink('MAL_X'))
    ui = session.getState().ui
    expect(ui.section).toBe('world')
    expect(ui.subtab.world).toBe('agents')
    expect(ui.scope.worldAgent).toBe('MAL_X')
    // The message is still the selected one, and nothing was sent.
    expect(ui.selected.message).not.toBeNull()
    expect(server.calls).toHaveLength(calls)
    end(session)
  })

  it('offers Open in Flows beside a party id and a product id of the detail pane (handoff 103 criterion 8)', async () => {
    // Spec 60 §Open in Flows: a party id or a product id in a detail pane
    // that handoff 94 already makes a link. It opens Flows with that node as
    // the focus, keeps the hop count and fits the view.
    const { session, es, server } = await mount()
    session.setSection('messages')
    await emit(
      es,
      msg(1, 5, { ...PLAIN, product_id: 'p_card' }),
      msg(2, 5, { ...PLAIN, message_id: 'm_pop', agent_id: 'pop_a' }),
      msg(3, 5, { ...PLAIN, message_id: 'm_mal', agent_id: 'MAL_X' }),
    )
    const calls = server.calls.length
    const opened = async (row: RegExp, id: string) => {
      session.setSection('messages')
      await clickRow(row)
      session.setFlowView({ x: 0, y: 0, zoom: 1 })
      expect(session.getState().flows.fitPending).toBe(false)
      await userEvent.click(flowLink(id))
      const st = session.getState()
      expect(st.ui.section).toBe('flows')
      expect(st.flows.fitPending).toBe(true)
      expect(st.flows.hops).toBe(1)
      expect(st.linkNotice).toBeNull()
      return st.flows.focus
    }
    expect(await opened(/id=m_plain/, 'v_scheme')).toEqual({ kind: 'vendor', id: 'v_scheme' })
    expect(await opened(/id=m_plain/, 'p_card')).toEqual({ kind: 'product', id: 'p_card' })
    expect(await opened(/id=m_pop/, 'pop_a')).toEqual({ kind: 'pop', id: 'pop_a' })
    expect(await opened(/id=m_mal/, 'MAL_X')).toEqual({ kind: 'mal', id: 'MAL_X' })
    // The message is still the selected one, and nothing was sent.
    expect(session.getState().ui.selected.message).not.toBeNull()
    expect(server.calls).toHaveLength(calls)
    end(session)
  })

  it('Open in Flows on an id the snapshot does not carry stays in Messages and says so (handoff 103)', async () => {
    const { session, es, user } = await mountShell()
    await emit(es, msg(1, 5, { ...PLAIN, agent_id: 'v_left', product_id: 'p_left' }))
    await clickRow(/m_plain/)
    const flows = session.getState().flows
    await user.click(flowLink('v_left'))
    expect(await screen.findByTestId('link-notice')).toHaveTextContent('v_left is not in the snapshot')
    expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true')
    await user.click(flowLink('p_left'))
    await waitFor(() => expect(screen.getByTestId('link-notice')).toHaveTextContent('p_left is not in the snapshot'))
    expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true')
    expect(selectedListRow()?.textContent).toContain('m_plain')
    expect(session.getState().flows).toBe(flows)
    end(session)
  })

  it('opens Flows from Open in Flows of the detail pane, by keyboard, in the shell (handoff 103)', async () => {
    const { session, es, server, user } = await mountShell()
    await emit(es, msg(1, 5, PLAIN))
    await clickRow(/id=m_plain/)
    const calls = server.calls.length
    const action = flowLink('v_scheme')
    // It is the stop after the id link it stands beside.
    paneLink('v_scheme').focus()
    await user.tab()
    expect(action).toHaveFocus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(sectionTab(/Flows/)).toHaveAttribute('aria-selected', 'true'))
    expect(screen.queryByRole('listbox', { name: 'Messages' })).toBeNull()
    expect(screen.queryByTestId('link-notice')).toBeNull()
    expect(session.getState().flows.focus).toEqual({ kind: 'vendor', id: 'v_scheme' })
    // The message is still the selected one when the operator returns.
    await user.click(sectionTab(/Messages/))
    expect(selectedListRow()?.textContent).toContain('m_plain')
    expect(server.calls).toHaveLength(calls)
    end(session)
  })

  it('stays in Messages and says so when a party or product id is not in the snapshot', async () => {
    const { session, es, user } = await mountShell()
    await emit(es, msg(1, 5, { ...PLAIN, agent_id: 'v_left', product_id: 'p_left' }))
    await clickRow(/m_plain/)
    await user.click(paneLink('v_left'))
    expect(await screen.findByTestId('link-notice')).toHaveTextContent('v_left is not in the snapshot')
    expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true')
    await user.click(paneLink('p_left'))
    await waitFor(() => expect(screen.getByTestId('link-notice')).toHaveTextContent('p_left is not in the snapshot'))
    expect(sectionTab(/Messages/)).toHaveAttribute('aria-selected', 'true')
    expect(selectedListRow()?.textContent).toContain('m_plain')
    expect(session.getState().ui.scope).toEqual({})
    end(session)
  })

  it('opens the World section from a party link of the detail pane, by keyboard, in the shell', async () => {
    // Spec 60 §In-app links: a link is keyboard reachable and Enter activates it.
    const { session, es, server, user } = await mountShell()
    await emit(es, msg(1, 5, PLAIN))
    await clickRow(/m_plain/)
    const calls = server.calls.length
    paneLink('v_scheme').focus()
    expect(paneLink('v_scheme')).toHaveFocus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(sectionTab(/World/)).toHaveAttribute('aria-selected', 'true'))
    expect(screen.queryByRole('listbox', { name: 'Messages' })).toBeNull()
    expect(screen.queryByTestId('link-notice')).toBeNull()
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope.worldAgent).toBe('v_scheme')
    // The message is still the selected one when the operator returns.
    await user.click(sectionTab(/Messages/))
    expect(selectedListRow()?.textContent).toContain('m_plain')
    expect(server.calls).toHaveLength(calls)
    end(session)
  })

  it('links no field that names no party, product or invoice', async () => {
    const { session, es } = await mount()
    await emit(es, msg(1, 5, HELD))
    await clickRow(/m_held/)
    // `settlement_demand_id` and `message_id` are plain text; the demand is
    // reached with Open in Obligations.
    expect(
      within(detail())
        .getAllByRole('button')
        .filter((b) => !isFlowLink(b))
        .map((b) => b.textContent),
    ).toEqual(['v_issuer'])
    // Handoff 103: `Open in Flows` follows the party id, and no other field.
    expect(flowLinkNames()).toEqual(['Open in Flows: v_issuer'])
    expect(detail().textContent).toContain('settlement_demand_id: sd_clearing')
    expect(detail().textContent).toContain('invoice_id: null')
    expect(drill()).toBeEnabled()
    end(session)
  })
})
