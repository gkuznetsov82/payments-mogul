// Messages section (handoff 93 criterion 12; spec 60 View F, §Selected-row
// detail, §TUI history window). The ids are fixture data of the invented
// world in the harness.

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import App from '../App'
import { NO_ROW_SELECTED } from '../format'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, rec, settle } from '../test/harness'
import type { MockServer } from '../test/harness'
import type { Envelope, Payload } from '../types'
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
    expect(within(show).getAllByRole('option').map((o) => o.textContent)).toEqual(['All', 'Unread'])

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
    await userEvent.selectOptions(show, 'Unread')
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

  it('moves the agent filter to its default when the agent leaves the snapshot', async () => {
    const { session, es } = await mount()
    await emit(es, msg(1, 5, OVERDUE), msg(2, 5, PLAIN))
    const agent = screen.getByRole('combobox', { name: 'Agent' }) as HTMLSelectElement
    await userEvent.selectOptions(agent, 'v_scheme')
    await waitFor(() => expect(rows()).toHaveLength(1))

    const next = makeSnapshot({ last_event_seq: 2 })
    delete next.vendors?.v_scheme
    await emit(es, { event: 'state_snapshot', data: next, seq: 3 })
    await waitFor(() => expect(agent.value).not.toBe('v_scheme'))
    expect(within(agent).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'All agents',
      'v_issuer',
      'MAL_X',
      'pop_a',
    ])
    expect(rows()).toHaveLength(2)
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
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Show' }), 'Unread')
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
    expect((screen.getByRole('combobox', { name: 'Show' }) as HTMLSelectElement).value).toBe('all')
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

  it('leaves focus in Messages when the drill-through finds no open obligation', async () => {
    const { session, es, user } = await mountShell()
    await emit(es, msg(1, 5, { ...OVERDUE, message_id: 'm_paid', invoice_id: 'inv_already_paid' }))
    await clickRow(/m_paid/)
    drill().focus()
    await user.keyboard('{Enter}')
    expect(await screen.findByTestId('messages-drill-note')).toHaveTextContent('No open obligation matches inv_already_paid')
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

  it('says so when no open obligation matches, and stays in Messages', async () => {
    const { session, es } = await mount()
    session.setSection('messages')
    await emit(es, msg(1, 5, { ...OVERDUE, message_id: 'm_paid', invoice_id: 'inv_already_paid' }), msg(2, 5, HELD))
    await clickRow(/m_paid/)
    expect(screen.queryByTestId('messages-drill-note')).toBeNull()
    await userEvent.click(drill())
    const note = await screen.findByTestId('messages-drill-note')
    expect(note.textContent).toContain('No open obligation matches inv_already_paid')
    expect(session.getState().ui.section).toBe('messages')
    expect(session.getState().ui.selected.obligation).toBeNull()
    // The note belongs to that message only.
    await clickRow(/m_held/)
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
    expect(note.textContent).toContain('No open obligation matches inv_already_paid')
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
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Mark read', 'Open in Obligations'])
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
    expect(session.getState().ui.section).toBe('obligations')
    expect(session.getState().ui.selected.obligation).toBe('inv_sd_1')
    end(session)
  })
})
