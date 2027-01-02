// World section. Handoff 93 criterion 7 (criteria 14–18 as they apply) and
// handoff 94 criteria 8 and 10: three sub-tabs, the gate panel on the selected
// product of Agents, the World links and the product jumps (spec 60 §World /
// Agents on the web client, §In-app links). Handoff 96 criteria 1–4, 7 and 11:
// the two named gate groups, the blocked current action, and the three Pop
// figures that open their rows in Accounts / Balances (spec 60 §Gate actions
// and container kinds). Handoff 103 criterion 8: `Open in Flows` for the
// selected vendor, the selected product, `MAL` when it is selected, and the
// selected Pop (spec 60 §Open in Flows).
// The ids below are fixture data of an invented world (src/test/harness.ts).

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { rowKey } from '../containers'
import { filterKey, filterKeys } from '../filters'
import { SCOPE_ALL, SCOPE_NONE } from '../scope'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, settle } from '../test/harness'
import type { ContainerRow, FlowNodeRef, Snapshot } from '../types'
import { World } from './World'

function show(session: Session) {
  return render(
    <SessionContext.Provider value={session}>
      <World />
    </SessionContext.Provider>,
  )
}

async function mount(snapshot: Snapshot = makeSnapshot()) {
  const server = createServer({ snapshot })
  const { session, es } = await connect(server)
  const view = show(session)
  return { server, session, es, view, user: userEvent.setup() }
}

/** The whole page, for what leaves World: the product jumps, the link notice
 *  and the section switcher. */
async function mountApp(snapshot: Snapshot = makeSnapshot()) {
  const server = createServer({ snapshot })
  const { session, es } = await connect(server)
  const view = render(<App session={session} />)
  return { server, session, es, view, user: userEvent.setup() }
}

/** The value shown beside a field label inside one block; null when the
 *  label is not rendered there. */
function field(scope: HTMLElement, label: string): string | null {
  const dt = within(scope).queryByText(label, { selector: 'dt' })
  return dt ? (dt.parentElement?.querySelector('dd')?.textContent ?? null) : null
}

function block(name: string): HTMLElement {
  return screen.getByRole('region', { name })
}

function select(name: string): HTMLSelectElement {
  return screen.getByRole('combobox', { name }) as HTMLSelectElement
}

function optionValues(el: HTMLSelectElement): string[] {
  return [...el.options].map((o) => o.value)
}

type User = ReturnType<typeof userEvent.setup>

async function openTab(user: User, name: string) {
  await user.click(screen.getByRole('tab', { name }))
  await settle()
}

/** Select a product of the shown vendor by its heading button. */
async function pick(user: User, heading: string) {
  await user.click(screen.getByRole('button', { name: heading }))
  await settle()
}

/** An in-app link: a button whose text is the literal id. */
function link(scope: HTMLElement, id: string): HTMLElement {
  return within(scope).getByRole('button', { name: id })
}

function panel(tab: string): HTMLElement {
  return screen.getByRole('tabpanel', { name: `World ${tab}` })
}

const before = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)

const money = (amount: string) => ({ amount, currency: 'USD' })

/** Manual reconnect on the mocked server: the attempt reads the snapshot and
 *  opens a new stream, which the test accepts. */
async function reconnect(session: Session) {
  session.reconnect()
  await settle()
  MockEventSource.last.open()
  await settle()
}

/** The invented world with a second product on the first vendor and a second
 *  Pop, for what needs two of a kind. */
function twoProducts(): Snapshot {
  const snapshot = makeSnapshot()
  snapshot.vendors!.v_issuer.products!.p_card_b = {
    product_id: 'p_card_b',
    product_label: 'Card Two',
    product_class: 'RetailPayment-Card-Prepaid',
    accepting_onboard: false,
    accepting_transact: true,
    disabled_counterparties: [],
  }
  snapshot.pops!.pop_b = { pop_id: 'pop_b', pop_label: 'Pop B', pop_count: 250 }
  return snapshot
}

const CARD = 'Card One (p_card)'
const CARD_B = 'Card Two (p_card_b)'
const SCHEME = 'Scheme Access (p_scheme)'

// Spec 60 §Gate actions: the two groups and the labels that name their scope.
const EVERYONE = 'This product, every counterparty'
const ONE_PARTY = 'This product, one counterparty'
const OPEN_ONBOARD = 'Open onboarding for everyone'
const CLOSE_ONBOARD = 'Close onboarding for everyone'
const OPEN_TRANSACT = 'Open transacting for everyone'
const CLOSE_TRANSACT = 'Close transacting for everyone'
const PRODUCT_BUTTONS = [OPEN_ONBOARD, CLOSE_ONBOARD, OPEN_TRANSACT, CLOSE_TRANSACT]
/** The counterparty buttons name the selected counterparty, or the scope alone. */
const disableFor = (id?: string) => `Disable transactions with ${id ?? 'one counterparty'}`
const enableFor = (id?: string) => `Enable transactions with ${id ?? 'one counterparty'}`
const gateButtons = (id?: string) => [...PRODUCT_BUTTONS, disableFor(id), enableFor(id)]
/** The labels handoff 96 retires. */
const OLD_LABELS = ['Open Onboarding', 'Close Onboarding', 'Open Transacting', 'Close Transacting', 'Disable Tx', 'Enable Tx']
const SELECT_PARTY_NOTE = 'Select a counterparty'

function gate(name: string): HTMLElement {
  return screen.getByRole('button', { name })
}

/** Blocked: `aria-disabled`, never the native attribute, so the label stays
 *  readable and the button keeps keyboard focus. */
function expectBlocked(...names: string[]) {
  for (const name of names) {
    expect(gate(name), name).toHaveAttribute('aria-disabled', 'true')
    expect(gate(name), name).not.toBeDisabled()
  }
}

function expectAvailable(...names: string[]) {
  for (const name of names) {
    expect(gate(name), name).not.toHaveAttribute('aria-disabled')
    expect(gate(name), name).not.toBeDisabled()
  }
}

/** The gate buttons that are blocked now, by label. */
function blockedGates(id?: string): string[] {
  return gateButtons(id).filter((name) => gate(name).getAttribute('aria-disabled') === 'true')
}

function gateGroup(heading: string): HTMLElement {
  return screen.getByRole('group', { name: heading })
}

/** What the one-counterparty group says of the gate of counterparty `id`:
 *  `allowed` or `disabled`, read beside `transactions with <id>`; null when
 *  the group makes no such statement. */
function partyGate(id: string): string | null {
  const dt = [...gateGroup(ONE_PARTY).querySelectorAll('dt')].find((el) => el.textContent === `transactions with ${id}`)
  return dt ? (dt.parentElement?.querySelector('dd')?.textContent ?? null) : null
}

/** The party links of one id inside a scope, in document order. */
function partyLinks(scope: HTMLElement, id: string): HTMLElement[] {
  return within(scope)
    .queryAllByRole('button', { name: id })
    .filter((el) => el.classList.contains('link') && el.dataset.linkKind === 'party')
}
const JUMP_BUTTONS = ['Pipeline', 'Books / Ledgers', 'Accounts / Balances']
/** `Open in Flows` (handoff 103): the visible words, and the accessible name
 *  of the action for one node, which adds what it opens. */
const OPEN_IN_FLOWS = 'Open in Flows'
const flowName = (what: string) => `${OPEN_IN_FLOWS}: ${what}`
/** Every `Open in Flows` action inside a scope, in document order. */
function flowLinks(scope: HTMLElement): HTMLElement[] {
  return [...scope.querySelectorAll<HTMLElement>('button[data-flow-link]')]
}
const NO_STREAM_NOTE = /No live stream: gate commands are disabled/
const NO_PRODUCT_NOTE = 'Select a product to open its gates.'
const ACK = 'Last command acknowledgement'

/** Accessible name of the MAL block. It names no id: the heading carries the
 *  world's own label and id (spec 60: no id is written into the client). */
const MAL_ROW = 'Market At Large row'

describe('World sub-tabs', () => {
  beforeEach(() => MockEventSource.reset())

  it('has Summary, Agents and Pops in order, no Controls sub-tab, and shows only the active one', async () => {
    // Spec 60 §World / Agents on the web client: three sub-tabs.
    const { session, user } = await mount()
    const tabs = within(screen.getByRole('tablist', { name: 'World sub-tabs' })).getAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual(['Summary', 'Agents', 'Pops'])
    expect(tabs.every((t) => t.tagName === 'BUTTON')).toBe(true)
    expect(screen.queryByRole('tab', { name: 'Controls' })).toBeNull()
    expect(screen.getByRole('tab', { name: 'Summary' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('region', { name: 'Simulation context' })).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).toBeNull()

    await openTab(user, 'Agents')
    expect(screen.getByRole('tab', { name: 'Agents' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('region', { name: 'Simulation context' })).toBeNull()
    expect(select('Agent')).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: 'Pop' })).toBeNull()
    session.stop()
  })

  it('keeps the active sub-tab in the store, so it survives leaving the section', async () => {
    const { session, user, view } = await mount()
    await openTab(user, 'Pops')
    expect(session.getState().ui.subtab.world).toBe('pops')

    view.unmount()
    show(session)
    expect(screen.getByRole('tab', { name: 'Pops' })).toHaveAttribute('aria-selected', 'true')
    expect(select('Pop')).toBeInTheDocument()
    session.stop()
  })

  it('says that no snapshot has been received on every sub-tab', async () => {
    const session = newSession(createServer())
    show(session)
    const user = userEvent.setup()
    for (const name of ['Summary', 'Agents', 'Pops']) {
      await openTab(user, name)
      expect(screen.getByText('No snapshot has been received.')).toBeInTheDocument()
    }
    session.stop()
  })

  it('reaches the sub-tab bar, the selector, product headings, links and gate buttons with the keyboard', async () => {
    const { session, user } = await mount(twoProducts())
    await user.tab()
    expect(screen.getByRole('tab', { name: 'Summary' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('tab', { name: 'Agents' })).toHaveFocus()
    await user.keyboard('{Enter}')
    await settle()
    await user.tab()
    expect(screen.getByRole('tab', { name: 'Pops' })).toHaveFocus()

    // The panel itself takes focus so a tall sub-tab can be scrolled by keys.
    await user.tab()
    expect(panel('Agents')).toHaveFocus()
    await user.tab()
    expect(select('Agent')).toHaveFocus()
    await user.tab()
    expect(link(block('Vendor v_issuer'), 'v_issuer')).toHaveFocus()
    // The vendor's `Open in Flows` follows its id.
    await user.tab()
    expect(within(block('Vendor v_issuer')).getByRole('button', { name: flowName('v_issuer (vendor)') })).toHaveFocus()

    // A product heading is a button: Enter selects the product, and the next
    // stops are that product's own link and then its gate panel.
    await user.tab()
    const heading = screen.getByRole('button', { name: CARD })
    expect(heading).toHaveFocus()
    expect(heading).toHaveAttribute('aria-pressed', 'false')
    await user.keyboard('{Enter}')
    await settle()
    expect(session.getState().ui.scope.worldProduct).toBe('p_card')
    expect(screen.getByRole('button', { name: CARD })).toHaveFocus()
    expect(screen.getByRole('button', { name: CARD })).toHaveAttribute('aria-pressed', 'true')

    await user.tab()
    expect(link(block('Product p_card'), 'pop_a')).toHaveFocus()
    const gates = block('Gate panel p_card')
    // Every gate button is a tab stop, the blocked ones too: two of these
    // four are the current state of the product.
    expect(blockedGates()).toContain(OPEN_ONBOARD)
    for (const name of PRODUCT_BUTTONS) {
      await user.tab()
      expect(within(gates).getByRole('button', { name })).toHaveFocus()
    }
    // In the counterparty group the selector comes first.
    await user.tab()
    expect(select('Counterparty')).toHaveFocus()
    await user.selectOptions(select('Counterparty'), 'pop · Pop A (pop_a)')
    await settle()
    // The group names the counterparty by a party link, then its two buttons.
    const [named, listed] = partyLinks(gates, 'pop_a')
    await user.tab()
    expect(named).toHaveFocus()
    for (const name of [disableFor('pop_a'), enableFor('pop_a')]) {
      await user.tab()
      expect(within(gates).getByRole('button', { name })).toHaveFocus()
    }
    // Then the disabled-counterparty list of that group, then the jumps.
    await user.tab()
    expect(listed).toHaveFocus()
    for (const name of JUMP_BUTTONS) {
      await user.tab()
      expect(within(gates).getByRole('button', { name })).toHaveFocus()
    }
    // `Open in Flows` closes the row of jumps.
    await user.tab()
    expect(within(gates).getByRole('button', { name: flowName('p_card') })).toHaveFocus()
    // The panel is followed by the next product of the list.
    await user.tab()
    expect(screen.getByRole('button', { name: CARD_B })).toHaveFocus()

    // Enter activates a link: the party link of the panel opens that Pop.
    listed.focus()
    await user.keyboard('{Enter}')
    await settle()
    expect(session.getState().ui.subtab.world).toBe('pops')
    expect(select('Pop').value).toBe('pop_a')
    expect(panel('Pops')).toHaveFocus()
    session.stop()
  })
})

describe('World / Summary', () => {
  beforeEach(() => MockEventSource.reset())

  it('shows simulation context, world totals and the MAL row from the snapshot', async () => {
    const { session } = await mount()
    const context = block('Simulation context')
    expect(field(context, 'tick')).toBe('5')
    expect(field(context, 'date')).toBe('2030-03-06')
    expect(field(context, 'start date')).toBe('2030-03-01')
    expect(field(context, 'mode')).toBe('paused')
    expect(field(context, 'speed')).toBe('1×')
    expect(field(context, 'currency')).toBe('USD')
    expect(field(context, 'generation')).toBe('0')

    const totals = block('World totals')
    expect(field(totals, 'vendors')).toBe('2')
    expect(field(totals, 'pops')).toBe('1')
    expect(field(totals, 'population')).toBe('1,000')
    expect(field(totals, 'onboarded')).toBe('420')

    // The region name is fixed; the heading is the world's label and id.
    const mal = block(MAL_ROW)
    expect(within(mal).getByRole('heading')).toHaveTextContent(/^Market At Large \(MAL_X\)$/)
    expect(field(mal, 'label')).toBe('Market At Large')
    expect(field(mal, 'id')).toBe('MAL_X')
    expect(field(mal, 'role')).toBe('terminal sink, no gates')
    expect(field(mal, 'absorbed')).toBe('700 / 14,000.00 USD')
    expect(field(mal, 'absorbed this tick')).toBe('70 / 1,400.00 USD')
    expect(field(mal, 'sink balance')).toBe('14,000.00 USD')
    // No gates and no product jump: its only control is the party link of
    // its own id (spec 60 §In-app links, World). `Open in Flows` is offered
    // where `MAL` is the selected agent, on Agents, not on Summary.
    expect(within(mal).getAllByRole('button').map((el) => el.textContent)).toEqual(['MAL_X'])
    expect(flowLinks(mal)).toHaveLength(0)
    expect(within(mal).queryByRole('combobox')).toBeNull()

    // No tick has committed in this session yet.
    expect(screen.queryByRole('region', { name: 'Last committed tick' })).toBeNull()
    session.stop()
  })

  it('marks the mode as last known while no stream is live, and shows it as the mode again after Reconnect', async () => {
    // Handoff 93 review follow-up 1: a stale `running` mode is not presented
    // as live. The world was running when this browser session left it.
    const { session } = await mount(makeSnapshot({ run_mode: 'running', engine_state: 'running' }))
    expect(session.getState().conn).toBe('live')
    expect(field(block('Simulation context'), 'mode')).toBe('running')
    expect(field(block('Simulation context'), 'mode (last known, no live stream)')).toBeNull()

    session.exit()
    await settle()
    const context = block('Simulation context')
    // No field named plain "mode" claims that the world is running now.
    expect(field(context, 'mode')).toBeNull()
    expect(field(context, 'mode (last known, no live stream)')).toBe('running')
    // The snapshot fields beside it are still the last snapshot's.
    expect(field(context, 'tick')).toBe('5')
    expect(field(context, 'currency')).toBe('USD')

    await reconnect(session)
    expect(session.getState().conn).toBe('live')
    expect(field(block('Simulation context'), 'mode')).toBe('running')
    expect(field(block('Simulation context'), 'mode (last known, no live stream)')).toBeNull()
    session.stop()
  })

  it('marks the mode as last known between retries after the stream is lost', async () => {
    const { session, es } = await mount(makeSnapshot({ run_mode: 'running', engine_state: 'running' }))
    es.fail()
    await settle()
    expect(session.getState().conn).toBe('waiting')
    expect(field(block('Simulation context'), 'mode')).toBeNull()
    expect(field(block('Simulation context'), 'mode (last known, no live stream)')).toBe('running')
    session.stop()
  })

  it('sums population over every Pop and onboarded over every product', async () => {
    const snapshot = makeSnapshot()
    snapshot.pops!.pop_b = { pop_id: 'pop_b', pop_label: 'Pop B', pop_count: 250 }
    snapshot.vendors!.v_scheme.products!.p_scheme.onboarded_pop_count = 30
    const { session } = await mount(snapshot)
    const totals = block('World totals')
    expect(field(totals, 'vendors')).toBe('2')
    expect(field(totals, 'pops')).toBe('2')
    expect(field(totals, 'population')).toBe('1,250')
    expect(field(totals, 'onboarded')).toBe('450')
    session.stop()
  })

  it('shows the figures of the last tick_committed, each when the event carries it', async () => {
    const { session, es } = await mount()
    es.emit({
      event: 'tick_committed',
      seq: 1,
      data: {
        tick_id: 6,
        simulation_date: '2030-03-07',
        onboard_requested: 15,
        onboard_accepted: 12,
        onboard_rejected: 3,
        transact_requested: 36,
        transact_succeeded: 30,
        transact_failed: 6,
        transact_amount: money('900.00'),
        income_amount: money('5000.00'),
        loaded_count: 8,
        loaded_amount: money('800.00'),
        withdrawn_count: 2,
        withdrawn_amount: money('50.00'),
        absorbed_txn_count: 70,
        absorbed_amount: money('1400.00'),
        spend_authorized_count: 33,
        spend_authorized_amount: money('990.00'),
        spend_cleared_count: 30,
        spend_cleared_amount: money('900.00'),
        return_authorized_count: 1,
        return_authorized_amount: money('5.00'),
        return_cleared_count: 0,
        return_cleared_amount: money('0.00'),
      },
    })
    const tick = await screen.findByRole('region', { name: 'Last committed tick' })
    expect(field(tick, 'tick')).toBe('6')
    // Spec 60 View A: onboard and transact requested / accepted / failed.
    expect(field(tick, 'onboard requested')).toBe('15')
    expect(field(tick, 'onboard accepted')).toBe('12')
    expect(field(tick, 'onboard rejected')).toBe('3')
    expect(field(tick, 'transact requested')).toBe('36')
    expect(field(tick, 'transact succeeded')).toBe('30')
    expect(field(tick, 'transact failed')).toBe('6')
    expect(field(tick, 'transact amount')).toBe('900.00 USD')
    expect(field(tick, 'income')).toBe('5,000.00 USD')
    expect(field(tick, 'loaded')).toBe('8 / 800.00 USD')
    expect(field(tick, 'withdrawn')).toBe('2 / 50.00 USD')
    expect(field(tick, 'absorbed')).toBe('70 / 1,400.00 USD')
    expect(field(tick, 'spend authorized')).toBe('33 / 990.00 USD')
    expect(field(tick, 'spend cleared')).toBe('30 / 900.00 USD')
    expect(field(tick, 'return authorized')).toBe('1 / 5.00 USD')
    expect(field(tick, 'return cleared')).toBe('0 / 0.00 USD')

    // A later tick without the requested / rejected / failed counts and the
    // funding, absorption and message-pattern fields.
    es.emit({
      event: 'tick_committed',
      seq: 2,
      data: { tick_id: 7, onboard_accepted: 3, transact_succeeded: 4, transact_amount: 12.5 },
    })
    await settle()
    const next = block('Last committed tick')
    expect(field(next, 'tick')).toBe('7')
    expect(field(next, 'onboard accepted')).toBe('3')
    expect(field(next, 'transact succeeded')).toBe('4')
    expect(field(next, 'transact amount')).toBe('12.50 USD')
    for (const label of [
      'onboard requested',
      'onboard rejected',
      'transact requested',
      'transact failed',
      'income',
      'loaded',
      'withdrawn',
      'absorbed',
      'spend authorized',
      'spend cleared',
      'return authorized',
      'return cleared',
    ]) {
      expect(field(next, label), label).toBeNull()
    }
    // Only the amount of a pair is carried: the count is not invented.
    es.emit({ event: 'tick_committed', seq: 3, data: { tick_id: 8, loaded_amount: money('800.00'), withdrawn_count: 2 } })
    await settle()
    expect(field(block('Last committed tick'), 'loaded')).toBe('800.00 USD')
    expect(field(block('Last committed tick'), 'withdrawn')).toBe('2')
    session.stop()
  })

  it('omits the MAL row and the totals the snapshot does not support', async () => {
    const snapshot = makeSnapshot()
    delete snapshot.mal
    delete snapshot.scenario_start_date_resolved
    delete snapshot.pops?.pop_a.pop_count
    const { session } = await mount(snapshot)
    expect(screen.queryByRole('region', { name: MAL_ROW })).toBeNull()
    expect(field(block('Simulation context'), 'start date')).toBeNull()
    expect(field(block('World totals'), 'population')).toBeNull()
    expect(field(block('World totals'), 'onboarded')).toBe('420')
    session.stop()
  })

  it('heads the MAL row with the label and id the world gives it, in Summary and in Agents', async () => {
    // `world.mal` may rename MAL (spec 40); spec 60: no id is written into the client.
    const snapshot = makeSnapshot()
    snapshot.mal = { ...snapshot.mal, mal_id: 'ROTW_X', mal_label: 'Rest of the World' }
    const { session, user, view } = await mount(snapshot)

    const summary = block(MAL_ROW)
    expect(within(summary).getByRole('heading')).toHaveTextContent(/^Rest of the World \(ROTW_X\)$/)
    expect(field(summary, 'label')).toBe('Rest of the World')
    expect(field(summary, 'id')).toBe('ROTW_X')
    expect(field(summary, 'absorbed')).toBe('700 / 14,000.00 USD')
    // The default name and id are nowhere on the page.
    expect(view.container.textContent).not.toContain('Market At Large')
    expect(view.container.textContent).not.toMatch(/\bMAL\b/)

    await openTab(user, 'Agents')
    expect(optionValues(select('Agent'))).toEqual(['v_issuer', 'v_scheme', 'ROTW_X'])
    await user.selectOptions(select('Agent'), 'ROTW_X')
    await settle()
    const row = block(MAL_ROW)
    expect(within(row).getByRole('heading')).toHaveTextContent(/^Rest of the World \(ROTW_X\)$/)
    expect(field(row, 'id')).toBe('ROTW_X')
    expect(view.container.textContent).not.toContain('Market At Large')
    expect(row.textContent).not.toMatch(/\bMAL\b/)
    session.stop()
  })

  it('heads the MAL row with the id alone when the snapshot carries no label, or a label equal to the id', async () => {
    const snapshot = makeSnapshot()
    snapshot.mal = { ...snapshot.mal, mal_id: 'ROTW_X' }
    delete snapshot.mal.mal_label
    const { session, es } = await mount(snapshot)
    expect(within(block(MAL_ROW)).getByRole('heading')).toHaveTextContent(/^ROTW_X$/)
    expect(field(block(MAL_ROW), 'label')).toBeNull()

    const same = makeSnapshot({ tick_id: 6, last_event_seq: 0 })
    same.mal = { ...same.mal, mal_id: 'ROTW_X', mal_label: 'ROTW_X' }
    es.emit({ event: 'state_snapshot', seq: 1, data: same })
    await settle()
    expect(within(block(MAL_ROW)).getByRole('heading')).toHaveTextContent(/^ROTW_X$/)
    session.stop()
  })
})

describe('World / Agents', () => {
  beforeEach(() => MockEventSource.reset())

  it('lists the vendors and MAL from the snapshot and shows only the selected vendor', async () => {
    const { session, user } = await mount()
    await openTab(user, 'Agents')
    const agent = select('Agent')
    expect(optionValues(agent)).toEqual(['v_issuer', 'v_scheme', 'MAL_X'])
    // Default: the first vendor id in sort order.
    expect(agent.value).toBe('v_issuer')

    const vendor = block('Vendor v_issuer')
    expect(within(vendor).getByRole('heading')).toHaveTextContent('Issuer One (v_issuer)')
    expect(field(vendor, 'operational')).toBe('yes')
    expect(field(vendor, 'region')).toBeNull()

    const card = block('Product p_card')
    expect(within(card).getByRole('heading')).toHaveTextContent('Card One (p_card)')
    expect(field(card, 'class')).toBe('RetailPayment-Card-Prepaid')
    expect(field(card, 'profile')).toBe('card_profile')
    expect(field(card, 'onboarding')).toBe('open')
    expect(field(card, 'transacting')).toBe('closed')
    expect(field(card, 'onboarded')).toBe('420')
    expect(field(card, 'authorized')).toBe('40 / 1,500.00 USD')
    expect(field(card, 'cleared')).toBe('31 / 1,234.50 USD')
    expect(field(card, 'customer balance')).toBe('9,000.00 USD')
    expect(field(card, 'held')).toBe('265.50 USD')
    expect(field(card, 'tx disabled for')).toBe('pop_a')
    expect(within(card).getByText('pop_a')).toHaveClass('tone-alert')
    // Channel fields are not carried by an instrument row.
    expect(field(card, 'pattern')).toBeNull()
    expect(field(card, 'open auth')).toBeNull()
    expect(field(card, 'balance container')).toBeNull()

    // The other vendor and MAL are not shown.
    expect(screen.queryByRole('region', { name: 'Vendor v_scheme' })).toBeNull()
    expect(screen.queryByRole('region', { name: 'Product p_scheme' })).toBeNull()
    expect(screen.queryByRole('region', { name: MAL_ROW })).toBeNull()
    session.stop()
  })

  it('defaults to the first vendor id in sort order, whatever order the snapshot lists them in', async () => {
    const base = makeSnapshot()
    const snapshot = makeSnapshot({
      vendors: { v_scheme: base.vendors!.v_scheme, v_issuer: base.vendors!.v_issuer },
    })
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    expect(optionValues(select('Agent'))).toEqual(['v_issuer', 'v_scheme', 'MAL_X'])
    expect(select('Agent').value).toBe('v_issuer')
    expect(block('Vendor v_issuer')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Vendor v_scheme' })).toBeNull()
    // The default is derived, not stored: no id is written to the store.
    expect(session.getState().ui.scope.worldAgent).toBeUndefined()
    session.stop()
  })

  it('shows the channel fields of the selected vendor, then the MAL row', async () => {
    const snapshot = makeSnapshot()
    const channel = snapshot.vendors!.v_scheme.products!.p_scheme
    channel.capture_delay_days = 2
    channel.capture_rate = 0.95
    snapshot.vendors!.v_scheme.region_id = 'region_x'
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    await user.selectOptions(select('Agent'), 'v_scheme')
    await settle()

    expect(session.getState().ui.scope.worldAgent).toBe('v_scheme')
    expect(screen.queryByRole('region', { name: 'Vendor v_issuer' })).toBeNull()
    expect(screen.queryByRole('region', { name: 'Product p_card' })).toBeNull()
    expect(field(block('Vendor v_scheme'), 'region')).toBe('region_x')
    const product = block('Product p_scheme')
    expect(field(product, 'pattern')).toBe('dual_message')
    expect(field(product, 'open auth')).toBe('9 / 265.50 USD')
    expect(field(product, 'open refund auth')).toBe('1 / 5.00 USD')
    expect(field(product, 'capture delay days')).toBe('2')
    expect(field(product, 'capture rate')).toBe('0.95')
    expect(field(product, 'tx disabled for')).toBe('none')
    expect(within(product).getByText('none')).not.toHaveClass('tone-alert')
    expect(field(product, 'held')).toBeNull()
    expect(field(product, 'customer balance')).toBeNull()

    await user.selectOptions(select('Agent'), 'MAL_X')
    await settle()
    expect(field(block(MAL_ROW), 'id')).toBe('MAL_X')
    expect(within(block(MAL_ROW)).getByRole('heading')).toHaveTextContent(/^Market At Large \(MAL_X\)$/)
    expect(screen.queryByRole('region', { name: /^Vendor / })).toBeNull()
    expect(screen.queryByRole('region', { name: /^Product / })).toBeNull()
    session.stop()
  })

  it('omits a product field the snapshot does not carry and labels bare amounts', async () => {
    const snapshot = makeSnapshot()
    const card = snapshot.vendors!.v_issuer.products!.p_card
    delete card.held_amount
    delete card.pipeline_profile_id
    card.customer_balance_amount = 9000.5
    card.balance_container_ref = 'customer_funds'
    delete snapshot.mal
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    expect(optionValues(select('Agent'))).toEqual(['v_issuer', 'v_scheme'])
    const product = block('Product p_card')
    expect(field(product, 'held')).toBeNull()
    expect(field(product, 'profile')).toBeNull()
    // A bare number takes the default currency and amount_scale_dp.
    expect(field(product, 'customer balance')).toBe('9,000.50 USD')
    expect(field(product, 'balance container')).toBe('customer_funds')
    session.stop()
  })

  it('omits the disabled-counterparty list when the snapshot does not carry it, in the product row and in the gate panel', async () => {
    // Spec 60 §Web client, Sections: a field is shown when present and
    // omitted when absent; null counts as absent. An empty list is a value.
    const snapshot = twoProducts()
    delete snapshot.vendors!.v_issuer.products!.p_card.disabled_counterparties
    delete snapshot.vendors!.v_issuer.products!.p_card.accepting_onboard
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    await pick(user, CARD)
    for (const name of ['Product p_card', 'Gate panel p_card']) {
      expect(field(block(name), 'tx disabled for'), name).toBeNull()
      expect(field(block(name), 'onboarding'), name).toBeNull()
      expect(field(block(name), 'transacting'), name).toBe('closed')
      expect(within(block(name)).queryByRole('button', { name: 'pop_a' })).toBeNull()
    }
    // A state the snapshot does not carry blocks neither button of its pair.
    expectAvailable(OPEN_ONBOARD, CLOSE_ONBOARD)
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()
    expectAvailable(disableFor('pop_a'), enableFor('pop_a'))
    // The counterparty is named; its state is not stated.
    expect(field(gateGroup(ONE_PARTY), 'counterparty')).toBe('pop_a')
    expect(gateGroup(ONE_PARTY).textContent).not.toMatch(/allowed|disabled/)

    await pick(user, CARD_B)
    for (const name of ['Product p_card_b', 'Gate panel p_card_b']) {
      expect(field(block(name), 'tx disabled for'), name).toBe('none')
    }
    session.stop()
  })

  it('treats a null or empty field as absent and shows zero and false', async () => {
    // Spec 60 §Web client, Sections: a key whose value is null, undefined or
    // an empty string counts as absent. Zero and false are shown.
    const snapshot = makeSnapshot()
    Object.assign(snapshot.vendors!.v_issuer, { operational: false, region_id: null })
    Object.assign(snapshot.vendors!.v_issuer.products!.p_card, {
      pipeline_profile_id: null,
      message_pattern: '',
      capture_delay_days: null,
      held_amount: null,
      onboarded_pop_count: 0,
      accepting_onboard: false,
    })
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    expect(field(block('Vendor v_issuer'), 'operational')).toBe('no')
    expect(field(block('Vendor v_issuer'), 'region')).toBeNull()
    const product = block('Product p_card')
    for (const label of ['profile', 'pattern', 'capture delay days', 'held']) expect(field(product, label), label).toBeNull()
    expect(field(product, 'onboarded')).toBe('0')
    expect(field(product, 'onboarding')).toBe('closed')
    expect(panel('Agents').textContent).not.toMatch(/\[object Object\]|undefined|NaN|null/)
    session.stop()
  })

  it('renders a custodian product and a channel product of the snapshot shape after handoff 92 without a broken value', async () => {
    // The key sets are those of a server snapshot after handoff 92 (ADR-0008),
    // with the ids of an invented world. A custodian carries no field of its
    // own class; a channel carries lists and a nested table that no View A
    // field shows.
    const counters = {
      accepting_onboard: true,
      accepting_transact: true,
      onboarded_pop_count: 0,
      successful_transact_count: 0,
      successful_transact_amount: money('0.00'),
      authorized_transact_count: 0,
      authorized_transact_amount: money('0.00'),
      disabled_counterparties: [],
    }
    const snapshot = makeSnapshot({
      money_object_mode: true,
      vendors: {
        v_bank: {
          vendor_id: 'v_bank',
          vendor_label: 'Bank One',
          operational: true,
          products: {
            p_deposits: {
              product_id: 'p_deposits',
              product_label: 'Deposits One',
              product_class: 'CustodianProduct',
              ...counters,
            },
          },
        },
        v_merchants: {
          vendor_id: 'v_merchants',
          vendor_label: 'Merchants One',
          operational: true,
          products: {
            p_acceptance: {
              product_id: 'p_acceptance',
              product_label: 'Acceptance One',
              product_class: 'SinkChannelProduct',
              ...counters,
              accepted_instrument_classes: ['RetailPayment-Card-Prepaid'],
              message_pattern: 'dual_message',
              capture_delay_days: 1,
              capture_rate: 1.0,
              open_authorization_count: 142,
              open_authorization_amount: money('2543.22'),
              open_refund_authorization_count: 1,
              open_refund_authorization_amount: money('25.43'),
              served_needs: [{ geography: 'domestic', category: 'fnb', presence: 'in_person' }],
              coding_table: { default: { mcc: '5999', threeds_rate: 0 }, fnb: { mcc: '5812', threeds_rate: 0.1 } },
            },
          },
        },
      },
    })
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    expect(select('Agent').value).toBe('v_bank')

    const custodian = block('Product p_deposits')
    expect(within(custodian).getByRole('heading')).toHaveTextContent('Deposits One (p_deposits)')
    expect(field(custodian, 'class')).toBe('CustodianProduct')
    expect(field(custodian, 'onboarding')).toBe('open')
    expect(field(custodian, 'transacting')).toBe('open')
    expect(field(custodian, 'onboarded')).toBe('0')
    // Zero is shown; it is not an absent value.
    expect(field(custodian, 'authorized')).toBe('0 / 0.00 USD')
    expect(field(custodian, 'cleared')).toBe('0 / 0.00 USD')
    expect(field(custodian, 'tx disabled for')).toBe('none')
    // Not carried by a custodian row: omitted, never invented.
    for (const label of ['profile', 'pattern', 'open auth', 'customer balance', 'held', 'balance container']) {
      expect(field(custodian, label)).toBeNull()
    }

    await user.selectOptions(select('Agent'), 'v_merchants')
    await settle()
    const channel = block('Product p_acceptance')
    expect(field(channel, 'class')).toBe('SinkChannelProduct')
    expect(field(channel, 'pattern')).toBe('dual_message')
    expect(field(channel, 'capture delay days')).toBe('1')
    expect(field(channel, 'capture rate')).toBe('1')
    expect(field(channel, 'open auth')).toBe('142 / 2,543.22 USD')
    expect(field(channel, 'open refund auth')).toBe('1 / 25.43 USD')

    for (const el of [custodian, channel, screen.getByRole('tabpanel', { name: 'World Agents' })]) {
      expect(el.textContent).not.toMatch(/\[object Object\]|undefined|NaN|null/)
    }
    session.stop()
  })

  it('renders payload text literally, never as markup', async () => {
    const snapshot = makeSnapshot()
    snapshot.vendors!.v_issuer.vendor_label = '<b>[Issuer]</b>'
    const { session, user, view } = await mount(snapshot)
    await openTab(user, 'Agents')
    expect(within(block('Vendor v_issuer')).getByRole('heading')).toHaveTextContent('<b>[Issuer]</b> (v_issuer)')
    expect(view.container.querySelector('b')).toBeNull()
    session.stop()
  })
})

describe('World / Pops', () => {
  beforeEach(() => MockEventSource.reset())

  it('shows the selected Pop and its instrument links', async () => {
    const snapshot = makeSnapshot()
    const pop = snapshot.pops!.pop_a
    pop.product_links!.push({ vendor_id: 'v_gone', product_id: 'p_gone', known: false, onboarded_count: 7 })
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Pops')
    expect(optionValues(select('Pop'))).toEqual(['pop_a'])
    expect(select('Pop').value).toBe('pop_a')

    const head = block('Pop pop_a')
    expect(within(head).getByRole('heading')).toHaveTextContent('Pop A (pop_a)')
    expect(field(head, 'count')).toBe('1,000')
    expect(field(head, 'own funds')).toBe('50,000.00 USD')
    expect(field(head, 'wallet funds')).toBe('59,000.00 USD')
    expect(field(head, 'MAL wallet share')).toBe('84.8%')
    // Not carried by this snapshot (before handoff 92).
    expect(field(head, 'cash in hand')).toBeNull()
    expect(field(head, 'bank claim')).toBeNull()
    expect(field(head, 'daily income')).toBeNull()

    const link = block('Link v_issuer/p_card')
    expect(field(link, 'onboarded')).toBe('420')
    expect(field(link, 'active')).toBe('400')
    expect(field(link, 'dormant')).toBe('20')
    expect(field(link, 'balance')).toBe('9,000.00 USD')
    expect(field(link, 'available')).toBe('8,734.50 USD')
    expect(field(link, 'held')).toBe('265.50 USD')
    expect(field(link, 'wallet share')).toBe('15.3%')
    expect(field(link, 'loads/month')).toBeNull()
    expect(field(link, 'load target')).toBeNull()

    // A link whose target the world does not know is not listed.
    expect(screen.queryByRole('region', { name: 'Link v_gone/p_gone' })).toBeNull()
    // No channel_links in this snapshot.
    expect(screen.queryByRole('region', { name: 'Channel links' })).toBeNull()
    session.stop()
  })

  it('shows the ADR-0008 funds, the link cadence and the channel links when carried', async () => {
    const snapshot = makeSnapshot()
    snapshot.pops!.pop_b = {
      pop_id: 'pop_b',
      pop_label: 'Pop B',
      pop_count: 250,
      own_funds: money('700.00'),
      cash_in_hand: money('200.00'),
      bank_claim: money('500.00'),
      daily_income: 40,
      product_links: [
        {
          vendor_id: 'v_issuer',
          product_id: 'p_card',
          known: true,
          onboarded_count: 10,
          loads_per_month: 2,
          withdraws_per_month: 0,
          daily_attrition: 0.002,
          load_target_amount: 200,
        },
      ],
      channel_links: [{ vendor_id: 'v_scheme', product_id: 'p_scheme', known: true, spend_share: 0.6 }],
    }
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Pops')
    expect(optionValues(select('Pop'))).toEqual(['pop_a', 'pop_b'])
    await user.selectOptions(select('Pop'), 'pop_b')
    await settle()

    expect(screen.queryByRole('region', { name: 'Pop pop_a' })).toBeNull()
    const head = block('Pop pop_b')
    expect(field(head, 'count')).toBe('250')
    expect(field(head, 'own funds')).toBe('700.00 USD')
    expect(field(head, 'cash in hand')).toBe('200.00 USD')
    expect(field(head, 'bank claim')).toBe('500.00 USD')
    expect(field(head, 'daily income')).toBe('40.00 USD')
    expect(field(head, 'wallet funds')).toBeNull()
    expect(field(head, 'MAL wallet share')).toBeNull()

    const link = block('Link v_issuer/p_card')
    expect(field(link, 'onboarded')).toBe('10')
    expect(field(link, 'active')).toBeNull()
    expect(field(link, 'balance')).toBeNull()
    expect(field(link, 'loads/month')).toBe('2')
    expect(field(link, 'withdraws/month')).toBe('0')
    expect(field(link, 'daily attrition')).toBe('0.002')
    expect(field(link, 'load target')).toBe('200.00 USD')

    expect(field(block('Channel v_scheme/p_scheme'), 'spend share')).toBe('60.0%')
    session.stop()
  })

  it('shows the custodian as vendor/product when the snapshot carries it', async () => {
    // The Pop entry of a snapshot after handoff 92 (ADR-0008): cash in hand,
    // the claim at the custodian and the custodian itself. The income split
    // (`cash_share`) is not shown: the TUI does not show it (no new observability).
    const snapshot = makeSnapshot()
    snapshot.pops!.pop_a = {
      ...snapshot.pops!.pop_a,
      own_funds: money('3096403.32'),
      cash_in_hand: money('760000.00'),
      bank_claim: money('2336403.32'),
      custodian_vendor_id: 'v_bank',
      custodian_product_id: 'p_deposits',
      cash_share: 0.2,
      daily_income: money('30.00'),
    }
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Pops')
    const head = block('Pop pop_a')
    expect(field(head, 'own funds')).toBe('3,096,403.32 USD')
    expect(field(head, 'cash in hand')).toBe('760,000.00 USD')
    expect(field(head, 'bank claim')).toBe('2,336,403.32 USD')
    expect(field(head, 'custodian')).toBe('v_bank/p_deposits')
    expect(field(head, 'cash share')).toBeNull()
    expect(field(head, 'daily income')).toBe('30.00 USD')
    expect(screen.getByRole('tabpanel', { name: 'World Pops' }).textContent).not.toMatch(
      /\[object Object\]|undefined|NaN|null/,
    )
    session.stop()
  })

  it('omits the custodian when the snapshot names none, and still shows zero funds', async () => {
    const base = makeSnapshot()
    const popA = base.pops!.pop_a
    const pops = {
      // An unbanked Pop after handoff 92: the custodian keys are present and null.
      pop_a: {
        ...popA,
        cash_in_hand: money('50000.00'),
        bank_claim: money('0.00'),
        custodian_vendor_id: null,
        custodian_product_id: null,
        cash_share: 1,
      },
      // The keys are absent (a snapshot before handoff 92).
      pop_b: { pop_id: 'pop_b', pop_label: 'Pop B', pop_count: 250 },
      // An empty id is no custodian; zero amounts are values.
      pop_c: {
        pop_id: 'pop_c',
        pop_count: 5,
        own_funds: money('0.00'),
        cash_in_hand: money('0.00'),
        bank_claim: money('0.00'),
        custodian_vendor_id: 'v_bank',
        custodian_product_id: '',
        cash_share: 0,
      },
      // A custodian product named without its vendor is shown as the product.
      pop_d: { pop_id: 'pop_d', pop_count: 5, custodian_product_id: 'p_deposits', bank_claim: money('12.00') },
    }
    const { session, user } = await mount(makeSnapshot({ pops }))
    await openTab(user, 'Pops')

    let head = block('Pop pop_a')
    expect(field(head, 'custodian')).toBeNull()
    expect(field(head, 'cash in hand')).toBe('50,000.00 USD')
    expect(field(head, 'bank claim')).toBe('0.00 USD')

    await user.selectOptions(select('Pop'), 'pop_b')
    await settle()
    head = block('Pop pop_b')
    for (const label of ['own funds', 'cash in hand', 'bank claim', 'custodian', 'cash share']) {
      expect(field(head, label)).toBeNull()
    }

    await user.selectOptions(select('Pop'), 'pop_c')
    await settle()
    head = block('Pop pop_c')
    expect(field(head, 'custodian')).toBeNull()
    expect(field(head, 'own funds')).toBe('0.00 USD')
    expect(field(head, 'cash in hand')).toBe('0.00 USD')
    expect(field(head, 'bank claim')).toBe('0.00 USD')

    await user.selectOptions(select('Pop'), 'pop_d')
    await settle()
    head = block('Pop pop_d')
    expect(field(head, 'custodian')).toBe('p_deposits')
    expect(field(head, 'bank claim')).toBe('12.00 USD')
    expect(head.textContent).not.toMatch(/\[object Object\]|undefined|NaN|null/)
    session.stop()
  })

  it('defaults to the first Pop id in sort order and moves there when the selected Pop leaves the snapshot', async () => {
    const base = makeSnapshot()
    const popA = base.pops!.pop_a
    // A link that does not say whether its target is known is still a link.
    delete popA.product_links![0].known
    const popB = { pop_id: 'pop_b', pop_label: 'Pop B', pop_count: 250 }
    const { session, es, user } = await mount(makeSnapshot({ pops: { pop_b: popB, pop_a: popA } }))
    await openTab(user, 'Pops')
    expect(optionValues(select('Pop'))).toEqual(['pop_a', 'pop_b'])
    expect(select('Pop').value).toBe('pop_a')
    expect(block('Pop pop_a')).toBeInTheDocument()
    expect(field(block('Link v_issuer/p_card'), 'onboarded')).toBe('420')
    expect(screen.queryByRole('region', { name: 'Pop pop_b' })).toBeNull()

    await user.selectOptions(select('Pop'), 'pop_b')
    await settle()
    expect(session.getState().ui.scope.worldPop).toBe('pop_b')
    expect(block('Pop pop_b')).toBeInTheDocument()
    expect(screen.getByText('(no instrument links)')).toBeInTheDocument()

    // The next snapshot of the same world no longer carries that Pop.
    es.emit({
      event: 'state_snapshot',
      seq: 2,
      data: makeSnapshot({ tick_id: 6, last_event_seq: 1, pops: { pop_a: popA } }),
    })
    await settle()
    expect(optionValues(select('Pop'))).toEqual(['pop_a'])
    expect(select('Pop').value).toBe('pop_a')
    expect(block('Pop pop_a')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Pop pop_b' })).toBeNull()
    session.stop()
  })
})

describe('World / Agents gate panel', () => {
  beforeEach(() => MockEventSource.reset())

  it('selects no product when Agents opens: no gate panel and no gate button', async () => {
    const { session, user } = await mount(twoProducts())
    await openTab(user, 'Agents')
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()
    for (const name of [CARD, CARD_B]) {
      expect(screen.getByRole('button', { name })).toHaveAttribute('aria-pressed', 'false')
    }
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    expect(screen.getByText(NO_PRODUCT_NOTE)).toBeInTheDocument()
    // No gate button can be used: none is offered without a target.
    for (const name of [...gateButtons(), ...OLD_LABELS]) expect(screen.queryByRole('button', { name }), name).toBeNull()
    for (const name of [EVERYONE, ONE_PARTY]) expect(screen.queryByRole('group', { name })).toBeNull()
    for (const name of JUMP_BUTTONS) expect(screen.queryByRole('button', { name })).toBeNull()
    // With no product selected the one `Open in Flows` is the vendor's.
    expect(flowLinks(panel('Agents')).map((el) => el.getAttribute('aria-label'))).toEqual([flowName('v_issuer (vendor)')])
    expect(screen.queryByRole('combobox', { name: 'Counterparty' })).toBeNull()
    session.stop()
  })

  it('opens the gate panel of the selected product, right after that product, with no counterparty chosen', async () => {
    const { session, user } = await mount(twoProducts())
    await openTab(user, 'Agents')
    await pick(user, CARD)

    expect(session.getState().ui.scope.worldProduct).toBe('p_card')
    expect(screen.getByRole('button', { name: CARD })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: CARD_B })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByText(NO_PRODUCT_NOTE)).toBeNull()

    // The panel names the product and shows its gates from the snapshot.
    const gates = block('Gate panel p_card')
    expect(screen.getAllByRole('region', { name: /^Gate panel / })).toHaveLength(1)
    expect(within(gates).getByRole('heading', { level: 3 })).toHaveTextContent('Gates · Card One (p_card)')
    expect(field(gateGroup(EVERYONE), 'onboarding')).toBe('open')
    expect(field(gateGroup(EVERYONE), 'transacting')).toBe('closed')
    expect(field(gateGroup(ONE_PARTY), 'tx disabled for')).toBe('pop_a')
    expect(screen.getByText(/apply at a tick boundary/)).toBeInTheDocument()
    expect(screen.queryByRole('status', { name: ACK })).toBeNull()

    // The counterparty starts unselected. Vendors and Pops of the snapshot; never MAL.
    const party = select('Counterparty')
    expect(party.value).toBe(SCOPE_NONE)
    expect(party.options[0].textContent).toBe('(select a counterparty)')
    expect(optionValues(party).slice(1)).toEqual(['v_issuer', 'v_scheme', 'pop_a', 'pop_b'])
    expect(optionValues(party)).not.toContain('MAL_X')
    expect(session.getState().ui.scope.worldCounterparty).toBeUndefined()

    // The action that is the current state is the blocked one of its pair.
    expectBlocked(OPEN_ONBOARD, CLOSE_TRANSACT)
    expectAvailable(CLOSE_ONBOARD, OPEN_TRANSACT)
    expect(within(gates).getByText(SELECT_PARTY_NOTE)).toBeInTheDocument()
    expectBlocked(disableFor(), enableFor())
    for (const name of JUMP_BUTTONS) expect(within(gates).getByRole('button', { name })).toBeEnabled()
    // The four destinations are one row: the three jumps, then `Open in Flows`.
    const jumps = within(gates).getByRole('group', { name: 'Open this product in' })
    expect(within(jumps).getAllByRole('button').map((b) => b.textContent)).toEqual([...JUMP_BUTTONS, OPEN_IN_FLOWS])
    expect(within(jumps).getByRole('button', { name: flowName('p_card') })).toHaveClass('btn')

    // Document order: the product, its panel, the next product. On a narrow
    // page that puts the panel under the selected product.
    expect(before(block('Product p_card'), gates)).toBe(true)
    expect(before(gates, block('Product p_card_b'))).toBe(true)

    // The other product's panel replaces it, in its own place.
    await pick(user, CARD_B)
    expect(screen.queryByRole('region', { name: 'Gate panel p_card' })).toBeNull()
    const second = block('Gate panel p_card_b')
    expect(within(second).getByRole('heading', { level: 3 })).toHaveTextContent('Gates · Card Two (p_card_b)')
    expect(field(second, 'onboarding')).toBe('closed')
    expect(field(second, 'transacting')).toBe('open')
    expect(field(second, 'tx disabled for')).toBe('none')
    expectBlocked(CLOSE_ONBOARD, OPEN_TRANSACT)
    expectAvailable(OPEN_ONBOARD, CLOSE_TRANSACT)
    expect(before(block('Product p_card_b'), second)).toBe(true)
    session.stop()
  })

  it('places the gate panel in a second column on a wide page and leaves it under its product on a narrow one', async () => {
    // Spec 60 §World / Agents on the web client. The test page has no
    // stylesheet, so this pins the placement classes; document order (the
    // narrow page) is asserted above.
    const { session, user } = await mount(twoProducts())
    await openTab(user, 'Agents')
    // With no product selected the hint holds the place of the panel.
    const hint = screen.getByText(NO_PRODUCT_NOTE).parentElement as HTMLElement
    expect(hint).toHaveClass('lg:col-start-2', 'lg:row-start-1')
    const grid = hint.parentElement as HTMLElement
    expect(grid).toHaveClass('grid', 'grid-cols-1')
    expect(grid.className).toMatch(/(^| )lg:grid-cols-\[/)

    await pick(user, CARD_B)
    const slot = block('Gate panel p_card_b').parentElement as HTMLElement
    expect(slot.parentElement).toBe(grid)
    expect(slot).toHaveClass('lg:col-start-2', 'lg:row-start-1')
    // Every placement class of the slot is for the wide page only.
    expect(slot.className.split(' ').filter((c) => /^(col|row|-row|sticky|top)-/.test(c))).toEqual([])
    for (const name of ['Product p_card', 'Product p_card_b']) {
      expect(block(name).parentElement).toBe(grid)
      expect(block(name)).toHaveClass('lg:col-start-1')
    }
    // The selector cannot run past the edge of the narrower column.
    expect(select('Counterparty').closest('.max-w-full')).not.toBeNull()
    expect(grid.contains(select('Counterparty').closest('.max-w-full'))).toBe(true)
    session.stop()
  })

  // Spec 60 §Gate actions: the group names the selected counterparty, the
  // disabled-counterparty list stays, and the product label and id are in the
  // panel title. Ids are the world's own, of any length, with no space to
  // break at: they wrap inside the panel instead of running past its border.
  describe('ids of any length', () => {
    // No space, no hyphen: nothing a browser would break at by itself.
    const LONG_POP = 'pop_households_of_the_northern_metropolitan_region_segment_a'
    const LONG_PRODUCT = 'prod_prepaid_card_for_the_northern_metropolitan_region_'
    const LONG_HEADING = `Long Card (${LONG_PRODUCT})`
    const WRAP = '[overflow-wrap:anywhere]'
    /** Classes that would cut the text or keep it on one line. */
    const CUTS = /(^|\s)(truncate|text-ellipsis|line-clamp-\S+|whitespace-nowrap|overflow-hidden|overflow-x-hidden)(\s|$)/

    /** `disabled`: the product's `disabled_counterparties`; null when the snapshot carries no such list. */
    function longWorld(disabled: string[] | null = [LONG_POP, 'pop_a']): Snapshot {
      const snapshot = makeSnapshot()
      snapshot.vendors!.v_issuer.products![LONG_PRODUCT] = {
        product_id: LONG_PRODUCT,
        product_label: 'Long Card',
        product_class: 'RetailPayment-Card-Prepaid',
        accepting_onboard: true,
        accepting_transact: true,
        ...(disabled === null ? {} : { disabled_counterparties: disabled }),
      }
      snapshot.pops![LONG_POP] = { pop_id: LONG_POP, pop_label: 'Long Pop', pop_count: 10 }
      return snapshot
    }

    async function openLong(snapshot: Snapshot = longWorld()) {
      const mounted = await mount(snapshot)
      await openTab(mounted.user, 'Agents')
      await pick(mounted.user, LONG_HEADING)
      await mounted.user.selectOptions(select('Counterparty'), LONG_POP)
      await settle()
      return mounted
    }

    /** Nothing from the element up to the gate panel cuts or pins its text. */
    function expectNotCut(el: HTMLElement, within_: HTMLElement) {
      for (let at: HTMLElement | null = el; at !== null && at !== within_.parentElement; at = at.parentElement) {
        expect(at.className, at.tagName).not.toMatch(CUTS)
        expect(at.style.whiteSpace).toBe('')
        expect(at.style.overflow).toBe('')
      }
      expect(within_.contains(el)).toBe(true)
    }

    it('is what the fixture says: about 60 and 55 characters with no break opportunity', () => {
      expect(LONG_POP).toHaveLength(60)
      expect(LONG_PRODUCT).toHaveLength(55)
      for (const id of [LONG_POP, LONG_PRODUCT]) expect(id).toMatch(/^[a-z0-9_]+$/)
    })

    it('wraps the panel title, the counterparty statement and the disabled-counterparty list inside the gate panel', async () => {
      const { session } = await openLong()
      const gatePanel = block(`Gate panel ${LONG_PRODUCT}`)

      // The panel title: the product label and the whole id, in a heading that wraps.
      const title = within(gatePanel).getByRole('heading', { level: 3 })
      expect(title.textContent).toBe(`Gates · Long Card (${LONG_PRODUCT})`)
      expect(title).toHaveClass(WRAP)
      expectNotCut(title, gatePanel)

      // The statement: `transactions with <id>` and the state, the id a party link.
      const oneParty = gateGroup(ONE_PARTY)
      expect(partyGate(LONG_POP)).toBe('disabled')
      const links = partyLinks(oneParty, LONG_POP)
      expect(links).toHaveLength(2)
      const [named, listed] = links
      expect(named.closest('dt')?.textContent).toBe(`transactions with ${LONG_POP}`)
      expect(named.textContent).toBe(LONG_POP)
      expect(named.closest('dl')).toHaveClass(WRAP)
      expect(named.closest('dl')).toHaveClass('flex-wrap')
      expectNotCut(named, gatePanel)

      // The list: every id in full, each a party link, in a list that wraps.
      expect(field(oneParty, 'tx disabled for')).toBe(`${LONG_POP}, pop_a`)
      expect(listed.closest('dd')?.textContent).toBe(`${LONG_POP}, pop_a`)
      expect(listed.textContent).toBe(LONG_POP)
      expect(listed.closest('dl')).toHaveClass(WRAP)
      expect(listed.closest('dl')).not.toBe(named.closest('dl'))
      expectNotCut(listed, gatePanel)
      // The link is the `.link` button: it takes its wrapping from the list.
      for (const el of links) {
        expect(el).toHaveClass('link')
        expect(el.getAttribute('title')).toBeNull()
      }

      // Every list of fields and every heading of the panel wraps, and so do
      // the two buttons that name the counterparty.
      const lists = [...gatePanel.querySelectorAll('dl')]
      expect(lists.length).toBeGreaterThanOrEqual(4)
      for (const dl of lists) expect(dl).toHaveClass(WRAP)
      for (const name of [disableFor(LONG_POP), enableFor(LONG_POP)]) {
        expect(gate(name)).toHaveClass(WRAP, 'whitespace-normal', 'max-w-full')
        expect(gate(name).textContent).toBe(name)
      }
      session.stop()
    })

    it('wraps the same ids in the product row beside the panel', async () => {
      const { session } = await openLong()
      const product = block(`Product ${LONG_PRODUCT}`)
      // The heading button of the product names it in full and wraps.
      expect(within(product).getByRole('heading', { level: 3 })).toHaveClass(WRAP)
      expect(gate(LONG_HEADING).textContent).toBe(LONG_HEADING)
      // Its disabled-counterparty list is the same field in the same list.
      const [listed] = partyLinks(product, LONG_POP)
      expect(listed.textContent).toBe(LONG_POP)
      expect(listed.closest('dl')).toHaveClass(WRAP)
      expect(field(product, 'tx disabled for')).toBe(`${LONG_POP}, pop_a`)
      expectNotCut(listed, product)
      session.stop()
    })

    it('wraps the statement of an allowed counterparty', async () => {
      // Allowed: the list does not name the selected counterparty.
      const { session } = await openLong(longWorld(['pop_a']))
      const oneParty = gateGroup(ONE_PARTY)
      expect(partyGate(LONG_POP)).toBe('allowed')
      const links = partyLinks(oneParty, LONG_POP)
      expect(links).toHaveLength(1)
      expect(links[0].textContent).toBe(LONG_POP)
      expect(links[0].closest('dl')).toHaveClass(WRAP)
      expectNotCut(links[0], block(`Gate panel ${LONG_PRODUCT}`))
      session.stop()
    })

    it('wraps the counterparty named with no state, when the snapshot carries no disabled-counterparty list', async () => {
      const { session } = await openLong(longWorld(null))
      const oneParty = gateGroup(ONE_PARTY)
      expect(partyGate(LONG_POP)).toBeNull()
      expect(field(oneParty, 'counterparty')).toBe(LONG_POP)
      const links = partyLinks(oneParty, LONG_POP)
      expect(links).toHaveLength(1)
      expect(links[0].closest('dl')).toHaveClass(WRAP)
      expectNotCut(links[0], block(`Gate panel ${LONG_PRODUCT}`))
      session.stop()
    })
  })

  it('has two groups, each named by its heading, and every button names its scope', async () => {
    // Handoff 96 criteria 1 and 2. Spec 60 §Gate actions: a product-wide close
    // and a counterparty disable are never shown as the same kind of control.
    const { session, user } = await mount()
    await openTab(user, 'Agents')
    await pick(user, CARD)
    const gates = block('Gate panel p_card')
    const everyone = gateGroup(EVERYONE)
    const oneParty = gateGroup(ONE_PARTY)
    expect(within(gates).getAllByRole('group').slice(0, 2)).toEqual([everyone, oneParty])
    expect(within(everyone).getByRole('heading', { name: EVERYONE })).toBeInTheDocument()
    expect(within(oneParty).getByRole('heading', { name: ONE_PARTY })).toBeInTheDocument()
    // Two separate bordered groups, neither inside the other.
    expect(everyone.contains(oneParty) || oneParty.contains(everyone)).toBe(false)
    for (const group of [everyone, oneParty]) expect(group).toHaveClass('border')

    const labels = (group: HTMLElement) => within(group).getAllByRole('button').map((b) => b.textContent)
    expect(labels(everyone)).toEqual(PRODUCT_BUTTONS)
    for (const label of labels(everyone)) expect(label).toMatch(/ for everyone$/)
    // The party link of the disabled-counterparty list follows the two buttons.
    expect(labels(oneParty)).toEqual([disableFor(), enableFor(), 'pop_a'])
    // The selector belongs to the counterparty group and comes before its buttons.
    expect(oneParty.contains(select('Counterparty'))).toBe(true)
    expect(before(select('Counterparty'), gate(disableFor()))).toBe(true)
    expect(before(within(oneParty).getByText(SELECT_PARTY_NOTE), gate(disableFor()))).toBe(true)

    // With a counterparty the two buttons name it.
    await user.selectOptions(select('Counterparty'), 'v_scheme')
    await settle()
    // The group names it first, by its party link.
    expect(labels(oneParty)).toEqual(['v_scheme', disableFor('v_scheme'), enableFor('v_scheme'), 'pop_a'])

    // No button of the page carries a retired label, in any World sub-tab.
    for (const tab of ['Agents', 'Summary', 'Pops']) {
      await openTab(user, tab)
      const names = screen.getAllByRole('button').map((b) => b.textContent ?? '')
      for (const old of OLD_LABELS) expect(names.filter((n) => n.toLowerCase() === old.toLowerCase()), `${tab} ${old}`).toEqual([])
    }
    session.stop()
  })

  it('writes none of the retired gate labels into the client', async () => {
    // Handoff 96 criterion 2, checked on the sources: the old labels are in
    // no file of the client outside its tests. The Node modules are loaded by
    // a computed name because the project carries no Node typings.
    interface Fs {
      readFileSync(path: string, encoding: 'utf8'): string
      readdirSync(path: string, options: { withFileTypes: true }): { name: string; isDirectory(): boolean }[]
    }
    const node = async <T,>(name: string): Promise<T> => (await import(/* @vite-ignore */ `node:${name}`)) as T
    const fs = await node<Fs>('fs')
    const path = await node<{ dirname(p: string): string; join(...parts: string[]): string }>('path')
    const url = await node<{ fileURLToPath(u: string): string }>('url')
    const srcDir = path.dirname(path.dirname(url.fileURLToPath(import.meta.url)))
    const found: string[] = []
    let scanned = 0
    const walk = (dir: string, prefix: string): void => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const key = `${prefix}/${entry.name}`
        if (entry.isDirectory()) {
          if (key !== 'src/test') walk(path.join(dir, entry.name), key)
        } else if (/\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name)) {
          scanned += 1
          const text = fs.readFileSync(path.join(dir, entry.name), 'utf8')
          for (const old of OLD_LABELS) if (text.includes(old)) found.push(`${key}: ${old}`)
        }
      }
    }
    walk(srcDir, 'src')
    expect(scanned).toBeGreaterThan(20)
    expect(found).toEqual([])
  })

  it.each([
    { flag: 'accepting_onboard', value: true, current: OPEN_ONBOARD, other: CLOSE_ONBOARD, type: 'CloseOnboarding' },
    { flag: 'accepting_onboard', value: false, current: CLOSE_ONBOARD, other: OPEN_ONBOARD, type: 'OpenOnboarding' },
    { flag: 'accepting_transact', value: true, current: OPEN_TRANSACT, other: CLOSE_TRANSACT, type: 'CloseTransacting' },
    { flag: 'accepting_transact', value: false, current: CLOSE_TRANSACT, other: OPEN_TRANSACT, type: 'OpenTransacting' },
  ])('blocks "$current" while $flag is $value and sends $type from the other button', async ({ flag, value, current, other, type }) => {
    // Handoff 96 criterion 3. The current state is the disabled action.
    const snapshot = makeSnapshot()
    snapshot.vendors!.v_issuer.products!.p_card[flag] = value
    const { session, server, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    await pick(user, CARD)
    const noun = flag === 'accepting_onboard' ? 'onboarding' : 'transacting'
    expect(field(gateGroup(EVERYONE), noun)).toBe(value ? 'open' : 'closed')
    expectBlocked(current)
    expectAvailable(other)
    // The blocked label is still on the page, as text.
    expect(gate(current)).toBeVisible()
    expect(gate(current)).toHaveTextContent(current)

    // A press on the blocked button sends nothing, by pointer or by keyboard.
    await user.click(gate(current))
    gate(current).focus()
    await user.keyboard('{Enter}')
    await user.keyboard(' ')
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(0)
    expect(screen.queryByRole('status', { name: ACK })).toBeNull()

    await user.click(gate(other))
    await settle()
    const calls = server.callsTo('POST', '/command')
    expect(calls).toHaveLength(1)
    const body = calls[0].body ?? {}
    expect(Object.keys(body).sort()).toEqual(['command_id', 'command_type', 'product_id', 'vendor_id'])
    expect(body).toMatchObject({ command_type: type, vendor_id: 'v_issuer', product_id: 'p_card' })
    session.stop()
  })

  it('blocks neither button of a pair whose flag the snapshot does not carry', async () => {
    // Spec 60 §Web client, Sections: a field is shown when present; null
    // counts as absent. An unknown state is not stated and blocks nothing.
    const snapshot = makeSnapshot()
    const card = snapshot.vendors!.v_issuer.products!.p_card
    delete card.accepting_onboard
    card.accepting_transact = null
    const { session, server, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    await pick(user, CARD)
    const everyone = gateGroup(EVERYONE)
    expect(field(everyone, 'onboarding')).toBeNull()
    expect(field(everyone, 'transacting')).toBeNull()
    expect(everyone.textContent).not.toMatch(/\bopen\b|\bclosed\b/)
    expectAvailable(...PRODUCT_BUTTONS)
    for (const name of PRODUCT_BUTTONS) await user.click(gate(name))
    await settle()
    expect(server.callsTo('POST', '/command').map((c) => c.body?.command_type)).toEqual([
      'OpenOnboarding',
      'CloseOnboarding',
      'OpenTransacting',
      'CloseTransacting',
    ])
    session.stop()
  })

  it('keeps both counterparty buttons blocked until a counterparty is selected, then names it and states its gate', async () => {
    // Handoff 96 criteria 3 and 4.
    const { session, server, user } = await mount()
    await openTab(user, 'Agents')
    await pick(user, CARD)
    const oneParty = gateGroup(ONE_PARTY)
    expect(within(oneParty).getByText(SELECT_PARTY_NOTE)).toBeInTheDocument()
    expect(oneParty.textContent).not.toMatch(/allowed/)
    // The labels name the scope without an id.
    expectBlocked(disableFor(), enableFor())
    expect(gate(disableFor())).toHaveTextContent('Disable transactions with one counterparty')
    expect(gate(enableFor())).toHaveTextContent('Enable transactions with one counterparty')
    for (const name of [disableFor(), enableFor()]) await user.click(gate(name))
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(0)
    // Each of the two points at the text that says why it is blocked.
    const needParty = within(oneParty).getByText(SELECT_PARTY_NOTE)
    expect(needParty.id).not.toBe('')
    for (const name of [disableFor(), enableFor()]) expect(gate(name)).toHaveAttribute('aria-describedby', needParty.id)
    // The product-wide group does not wait for a counterparty.
    expectAvailable(CLOSE_ONBOARD, OPEN_TRANSACT)
    for (const name of PRODUCT_BUTTONS) expect(gate(name)).not.toHaveAttribute('aria-describedby')

    // A counterparty the product has not disabled: allowed, so Enable is the
    // current state and Disable is the action on offer.
    await user.selectOptions(select('Counterparty'), 'v_scheme')
    await settle()
    expect(session.getState().ui.scope.worldCounterparty).toBe('v_scheme')
    expect(within(oneParty).queryByText(SELECT_PARTY_NOTE)).toBeNull()
    expect(partyGate('v_scheme')).toBe('allowed')
    expect(screen.queryByRole('button', { name: disableFor() })).toBeNull()
    for (const name of [disableFor('v_scheme'), enableFor('v_scheme')]) expect(gate(name)).not.toHaveAttribute('aria-describedby')
    expectBlocked(enableFor('v_scheme'))
    expectAvailable(disableFor('v_scheme'))
    await user.click(gate(enableFor('v_scheme')))
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(0)
    await user.click(gate(disableFor('v_scheme')))
    await settle()
    expect(server.callsTo('POST', '/command').map((c) => c.body)).toEqual([
      expect.objectContaining({
        command_type: 'DisableTx',
        vendor_id: 'v_issuer',
        product_id: 'p_card',
        counterparty_id: 'v_scheme',
      }),
    ])

    // A counterparty in `disabled_counterparties`: disabled, so Disable is
    // the current state and Enable is on offer.
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()
    expect(partyGate('pop_a')).toBe('disabled')
    expect(partyGate('v_scheme')).toBeNull()
    expectBlocked(disableFor('pop_a'))
    expectAvailable(enableFor('pop_a'))
    await user.click(gate(disableFor('pop_a')))
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(1)
    await user.click(gate(enableFor('pop_a')))
    await settle()
    const calls = server.callsTo('POST', '/command')
    expect(calls).toHaveLength(2)
    expect(Object.keys(calls[1].body ?? {}).sort()).toEqual([
      'command_id',
      'command_type',
      'counterparty_id',
      'product_id',
      'vendor_id',
    ])
    expect(calls[1].body).toMatchObject({
      command_type: 'EnableTx',
      vendor_id: 'v_issuer',
      product_id: 'p_card',
      counterparty_id: 'pop_a',
    })
    // The list of disabled counterparties stays, each id a party link.
    expect(field(oneParty, 'tx disabled for')).toBe('pop_a')
    // Two party links of that id: the counterparty the group names, and the list.
    expect(partyLinks(oneParty, 'pop_a')).toHaveLength(2)

    // Back to no counterparty: nothing is stored and the two close again.
    await user.selectOptions(select('Counterparty'), SCOPE_NONE)
    await settle()
    expect(session.getState().ui.scope.worldCounterparty).toBeUndefined()
    expect(within(oneParty).getByText(SELECT_PARTY_NOTE)).toBeInTheDocument()
    expectBlocked(disableFor(), enableFor())
    expectAvailable(CLOSE_ONBOARD)
    session.stop()
  })

  it('names the selected counterparty by a party link that opens its World view', async () => {
    // Spec 60 §In-app links, World: a vendor id or Pop id shown on Agents
    // opens that party. The counterparty the group names is such an id.
    const { session, es, user } = await mount(twoProducts())
    await openTab(user, 'Agents')
    await pick(user, CARD)
    const oneParty = gateGroup(ONE_PARTY)
    // No counterparty is named before one is selected: the only party link
    // of the group is the one of the disabled-counterparty list.
    expect(partyLinks(oneParty, 'pop_a')).toHaveLength(1)
    expect(partyLinks(oneParty, 'pop_b')).toHaveLength(0)

    await user.selectOptions(select('Counterparty'), 'pop_b')
    await settle()
    const [named] = partyLinks(oneParty, 'pop_b')
    expect(partyLinks(oneParty, 'pop_b')).toHaveLength(1)
    expect(named.tagName).toBe('BUTTON')
    expect(named.tabIndex).toBe(0)
    expect(named).toHaveTextContent(/^pop_b$/)
    // It sits in the statement, after the selector and before the two buttons.
    expect(before(select('Counterparty'), named)).toBe(true)
    expect(before(named, gate(disableFor('pop_b')))).toBe(true)
    expect(named.closest('dt')).toHaveTextContent('transactions with pop_b')
    expect(partyGate('pop_b')).toBe('allowed')
    // No interactive element is nested inside another.
    expect(named.querySelector('button, a, select, input')).toBeNull()
    expect(named.parentElement?.closest('button, a, select')).toBeNull()

    // A tick that closes the gate for it keeps the link, and focus on it.
    named.focus()
    const gated = twoProducts()
    Object.assign(gated, { tick_id: 6, last_event_seq: 1 })
    gated.vendors!.v_issuer.products!.p_card.disabled_counterparties = ['pop_a', 'pop_b']
    es.emit({ event: 'state_snapshot', data: gated, seq: 2 })
    await settle()
    expect(partyGate('pop_b')).toBe('disabled')
    expect(partyLinks(oneParty, 'pop_b')[0]).toBe(named)
    expect(named).toHaveFocus()

    // Enter opens the Pop on Pops.
    await user.keyboard('{Enter}')
    await settle()
    expect(session.getState().ui.subtab.world).toBe('pops')
    expect(session.getState().ui.scope.worldPop).toBe('pop_b')
    expect(block('Pop pop_b')).toBeInTheDocument()
    expect(panel('Pops')).toHaveFocus()

    // A vendor counterparty opens Agents on that vendor.
    await openTab(user, 'Agents')
    expect(select('Counterparty').value).toBe('pop_b')
    await user.selectOptions(select('Counterparty'), 'v_scheme')
    await settle()
    await user.click(partyLinks(gateGroup(ONE_PARTY), 'v_scheme')[0])
    await settle()
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope.worldAgent).toBe('v_scheme')
    expect(select('Agent').value).toBe('v_scheme')
    expect(block('Vendor v_scheme')).toBeInTheDocument()
    session.stop()
  })

  it('names the counterparty by its link and states nothing when the snapshot carries no disabled-counterparty list', async () => {
    const snapshot = twoProducts()
    delete snapshot.vendors!.v_issuer.products!.p_card.disabled_counterparties
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    await pick(user, CARD)
    await user.selectOptions(select('Counterparty'), 'pop_b')
    await settle()
    const oneParty = gateGroup(ONE_PARTY)
    expect(field(oneParty, 'counterparty')).toBe('pop_b')
    expect(partyLinks(oneParty, 'pop_b')).toHaveLength(1)
    expect(partyGate('pop_b')).toBeNull()
    expect(oneParty.textContent).not.toMatch(/allowed|disabled/)
    await user.click(partyLinks(oneParty, 'pop_b')[0])
    await settle()
    expect(session.getState().ui.subtab.world).toBe('pops')
    expect(session.getState().ui.scope.worldPop).toBe('pop_b')
    session.stop()
  })

  it('moves the block to the pressed button, which keeps keyboard focus, when the next snapshot shows the new state', async () => {
    // Handoff 96 criterion 3. The button is `aria-disabled`, not `disabled`:
    // a natively disabled button would drop focus to the page.
    const { session, server, es, user } = await mountApp()
    await openTab(user, 'Agents')
    await user.selectOptions(select('Agent'), 'v_scheme')
    await pick(user, SCHEME)
    await user.selectOptions(select('Counterparty'), 'v_issuer')
    await settle()
    expectBlocked(OPEN_TRANSACT, enableFor('v_issuer'))
    expectAvailable(CLOSE_TRANSACT, disableFor('v_issuer'))

    const close = gate(CLOSE_TRANSACT)
    close.focus()
    await user.keyboard('{Enter}')
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(1)
    expect(screen.getByRole('status', { name: ACK })).toHaveTextContent('CloseTransacting: OK T6')
    // The command changed nothing yet: it applies at a tick boundary.
    expectAvailable(CLOSE_TRANSACT)

    const closed = makeSnapshot({ tick_id: 6, last_event_seq: 1 })
    closed.vendors!.v_scheme.products!.p_scheme.accepting_transact = false
    es.emit({ event: 'state_snapshot', data: closed, seq: 2 })
    await settle()
    expect(field(gateGroup(EVERYONE), 'transacting')).toBe('closed')
    expectBlocked(CLOSE_TRANSACT)
    expectAvailable(OPEN_TRANSACT)
    // The same element, still focused.
    expect(gate(CLOSE_TRANSACT)).toBe(close)
    expect(close).toHaveFocus()
    expect(document.body).not.toHaveFocus()
    // Enter on it now sends nothing.
    await user.keyboard('{Enter}')
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(1)

    // The same for the counterparty pair.
    const disable = gate(disableFor('v_issuer'))
    disable.focus()
    await user.keyboard('{Enter}')
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(2)
    const gated = makeSnapshot({ tick_id: 7, last_event_seq: 2 })
    Object.assign(gated.vendors!.v_scheme.products!.p_scheme, { accepting_transact: false, disabled_counterparties: ['v_issuer'] })
    es.emit({ event: 'state_snapshot', data: gated, seq: 3 })
    await settle()
    expect(partyGate('v_issuer')).toBe('disabled')
    expectBlocked(disableFor('v_issuer'))
    expectAvailable(enableFor('v_issuer'))
    expect(gate(disableFor('v_issuer'))).toBe(disable)
    expect(disable).toHaveFocus()
    session.stop()
  })

  it('posts each of the six commands to POST /command for the selected product', async () => {
    // A product whose snapshot states no gate: no action is the current state,
    // so each of the six buttons sends its command.
    const snapshot = makeSnapshot()
    const card = snapshot.vendors!.v_issuer.products!.p_card
    delete card.accepting_onboard
    delete card.accepting_transact
    delete card.disabled_counterparties
    const { session, server, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    await pick(user, CARD)
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()
    expect(screen.queryByRole('status', { name: ACK })).toBeNull()

    const gates: [string, string][] = [
      [OPEN_ONBOARD, 'OpenOnboarding'],
      [CLOSE_ONBOARD, 'CloseOnboarding'],
      [OPEN_TRANSACT, 'OpenTransacting'],
      [CLOSE_TRANSACT, 'CloseTransacting'],
    ]
    for (const [name, type] of gates) {
      await user.click(screen.getByRole('button', { name }))
      await settle()
      const calls = server.callsTo('POST', '/command')
      const body = calls[calls.length - 1].body ?? {}
      // No counterparty on the four gate commands, even with one chosen.
      expect(Object.keys(body).sort()).toEqual(['command_id', 'command_type', 'product_id', 'vendor_id'])
      expect(body).toMatchObject({ command_type: type, vendor_id: 'v_issuer', product_id: 'p_card' })
      expect(typeof body.command_id).toBe('string')
      expect(screen.getByRole('status', { name: ACK })).toHaveTextContent(`${type}: OK T6`)
    }

    const partyGates: [string, string][] = [
      [disableFor('pop_a'), 'DisableTx'],
      [enableFor('pop_a'), 'EnableTx'],
    ]
    for (const [name, type] of partyGates) {
      await user.click(screen.getByRole('button', { name }))
      await settle()
      const calls = server.callsTo('POST', '/command')
      const body = calls[calls.length - 1].body ?? {}
      expect(Object.keys(body).sort()).toEqual([
        'command_id',
        'command_type',
        'counterparty_id',
        'product_id',
        'vendor_id',
      ])
      expect(body).toMatchObject({
        command_type: type,
        vendor_id: 'v_issuer',
        product_id: 'p_card',
        counterparty_id: 'pop_a',
      })
    }
    expect(server.callsTo('POST', '/command')).toHaveLength(6)
    // A gate command only posts the command: no other endpoint is touched.
    expect(server.calls.filter((c) => c.method === 'POST').every((c) => c.path === '/command')).toBe(true)

    // The acknowledgement of the last command stays on the page when the
    // vendor changes and no product is selected.
    await user.selectOptions(select('Agent'), 'v_scheme')
    await settle()
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    expect(screen.getByRole('status', { name: ACK })).toHaveTextContent('EnableTx: OK T6')
    session.stop()
  })

  it('names the vendor and product of the panel in the command, whichever vendor is selected', async () => {
    const { session, server, user } = await mount()
    await openTab(user, 'Agents')
    await user.selectOptions(select('Agent'), 'v_scheme')
    await pick(user, SCHEME)
    await user.selectOptions(select('Counterparty'), 'v_issuer')
    await user.click(gate(CLOSE_TRANSACT))
    await user.click(gate(disableFor('v_issuer')))
    await settle()
    const bodies = server.callsTo('POST', '/command').map((c) => c.body ?? {})
    expect(bodies).toHaveLength(2)
    expect(bodies[0]).toMatchObject({ command_type: 'CloseTransacting', vendor_id: 'v_scheme', product_id: 'p_scheme' })
    expect(bodies[0]).not.toHaveProperty('counterparty_id')
    expect(bodies[1]).toMatchObject({
      command_type: 'DisableTx',
      vendor_id: 'v_scheme',
      product_id: 'p_scheme',
      counterparty_id: 'v_issuer',
    })
    session.stop()
  })

  it('disables the six gate commands while no stream is live and sends nothing, until Reconnect', async () => {
    // Spec 60 §Web client, Shell; §World / Agents on the web client: gate
    // commands stay disabled while no stream is live.
    const { session, server, user } = await mount()
    await openTab(user, 'Agents')
    await pick(user, CARD)
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()
    // Live: only the three actions that are the current state are blocked.
    const byState = [OPEN_ONBOARD, CLOSE_TRANSACT, disableFor('pop_a')]
    expect(blockedGates('pop_a')).toEqual(byState)
    expect(screen.queryByText(NO_STREAM_NOTE)).toBeNull()
    for (const name of gateButtons('pop_a')) expect(gate(name)).not.toHaveAttribute('aria-describedby')

    session.exit()
    await settle()
    expect(session.getState().conn).toBe('exited')
    expectBlocked(...gateButtons('pop_a'))
    // The reason is on the page, in the panel, and every button points at it.
    const note = within(block('Gate panel p_card')).getByText(NO_STREAM_NOTE)
    expect(note.id).not.toBe('')
    for (const name of gateButtons('pop_a')) expect(gate(name)).toHaveAttribute('aria-describedby', note.id)
    // The state is still shown: it is the last snapshot.
    expect(field(gateGroup(EVERYONE), 'onboarding')).toBe('open')
    expect(partyGate('pop_a')).toBe('disabled')
    for (const name of gateButtons('pop_a')) await user.click(gate(name))
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(0)
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    expect(screen.queryByRole('status', { name: ACK })).toBeNull()

    // Selection, the selectors, the links and the jumps are client-local:
    // they stay usable and keep their values.
    expect(select('Agent')).toBeEnabled()
    expect(select('Counterparty')).toBeEnabled()
    expect(select('Counterparty').value).toBe('pop_a')
    expect(screen.getByRole('button', { name: CARD })).toBeEnabled()
    for (const name of JUMP_BUTTONS) expect(screen.getByRole('button', { name })).toBeEnabled()
    for (const el of partyLinks(block('Gate panel p_card'), 'pop_a')) expect(el).toBeEnabled()
    expect(partyLinks(block('Gate panel p_card'), 'pop_a')).toHaveLength(2)

    await user.selectOptions(select('Agent'), 'v_scheme')
    await settle()
    for (const name of [...gateButtons(), ...gateButtons('pop_a')]) expect(screen.queryByRole('button', { name })).toBeNull()
    await pick(user, SCHEME)
    // No stream and no counterparty: the two counterparty buttons point at
    // both reasons, the product-wide ones at the stream alone.
    const offline = within(block('Gate panel p_scheme')).getByText(NO_STREAM_NOTE)
    const needParty = within(gateGroup(ONE_PARTY)).getByText(SELECT_PARTY_NOTE)
    expectBlocked(...gateButtons())
    for (const name of PRODUCT_BUTTONS) expect(gate(name)).toHaveAttribute('aria-describedby', offline.id)
    for (const name of [disableFor(), enableFor()]) {
      expect(gate(name).getAttribute('aria-describedby')?.split(' ').sort()).toEqual([offline.id, needParty.id].sort())
    }
    await user.selectOptions(select('Counterparty'), 'v_issuer')
    await settle()
    expect(session.getState().ui.scope).toMatchObject({
      worldAgent: 'v_scheme',
      worldProduct: 'p_scheme',
      worldCounterparty: 'v_issuer',
    })
    // A complete selection still enables nothing without a stream.
    expectBlocked(...gateButtons('v_issuer'))
    for (const name of gateButtons('v_issuer')) await user.click(gate(name))
    await settle()
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)

    await reconnect(session)
    expect(session.getState().conn).toBe('live')
    expect(screen.queryByText(NO_STREAM_NOTE)).toBeNull()
    // Enabled again by state: this product is open to everyone and has
    // disabled no counterparty.
    expect(blockedGates('v_issuer')).toEqual([OPEN_ONBOARD, OPEN_TRANSACT, enableFor('v_issuer')])
    for (const name of gateButtons('v_issuer')) expect(gate(name)).not.toHaveAttribute('aria-describedby')
    // The selection made without a stream is the one the command names.
    await user.click(gate(disableFor('v_issuer')))
    await settle()
    const calls = server.callsTo('POST', '/command')
    expect(calls).toHaveLength(1)
    expect(calls[0].body).toMatchObject({
      command_type: 'DisableTx',
      vendor_id: 'v_scheme',
      product_id: 'p_scheme',
      counterparty_id: 'v_issuer',
    })
    session.stop()
  })

  it('disables the gate commands between retries and while a reconnect attempt is running', async () => {
    const { session, server, es, user } = await mount()
    await openTab(user, 'Agents')
    await pick(user, CARD)
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()
    const byState = [OPEN_ONBOARD, CLOSE_TRANSACT, disableFor('pop_a')]
    expect(blockedGates('pop_a')).toEqual(byState)

    // The stream is lost: the client waits for its next automatic attempt.
    es.fail()
    await settle()
    expect(session.getState().conn).toBe('waiting')
    expectBlocked(...gateButtons('pop_a'))
    expect(screen.getByText(NO_STREAM_NOTE)).toBeInTheDocument()

    // The attempt has read the snapshot but its stream is not open yet.
    session.reconnect()
    await settle()
    expect(session.getState().conn).toBe('connecting')
    expectBlocked(...gateButtons('pop_a'))
    for (const name of gateButtons('pop_a')) await user.click(gate(name))
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(0)

    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    expect(blockedGates('pop_a')).toEqual(byState)
    expect(screen.queryByText(NO_STREAM_NOTE)).toBeNull()
    // The product and the counterparty outlived the lost stream.
    expect(block('Gate panel p_card')).toBeInTheDocument()
    expect(select('Counterparty').value).toBe('pop_a')
    session.stop()
  })

  it('shows a rejected command acknowledgement', async () => {
    const { session, server, user } = await mount()
    server.handlers['POST /command'] = (call) => ({
      body: { command_id: call.body?.command_id, accepted: false, target_tick: null, rejection_reason: 'unknown_counterparty' },
    })
    await openTab(user, 'Agents')
    await user.selectOptions(select('Agent'), 'v_scheme')
    await pick(user, SCHEME)
    await user.selectOptions(select('Counterparty'), 'v_issuer')
    await user.click(gate(disableFor('v_issuer')))
    await settle()
    expect(screen.getByRole('status', { name: ACK })).toHaveTextContent('DisableTx: REJECTED T- (unknown_counterparty)')
    session.stop()
  })

  it('clears the counterparty when another product is selected, and the product and counterparty when the vendor changes', async () => {
    const { session, user } = await mount(twoProducts())
    await openTab(user, 'Agents')
    await pick(user, CARD)
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()
    expect(session.getState().ui.scope).toMatchObject({ worldProduct: 'p_card', worldCounterparty: 'pop_a' })

    await pick(user, CARD_B)
    expect(session.getState().ui.scope.worldProduct).toBe('p_card_b')
    expect(session.getState().ui.scope.worldCounterparty).toBeUndefined()
    expect(select('Counterparty').value).toBe(SCOPE_NONE)
    expect(screen.getByText(SELECT_PARTY_NOTE)).toBeInTheDocument()
    expectBlocked(disableFor(), enableFor())
    expectAvailable(OPEN_ONBOARD)

    await user.selectOptions(select('Counterparty'), 'v_scheme')
    await user.selectOptions(select('Agent'), 'v_scheme')
    await settle()
    expect(session.getState().ui.scope.worldAgent).toBe('v_scheme')
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()
    expect(session.getState().ui.scope.worldCounterparty).toBeUndefined()
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    expect(screen.getByRole('button', { name: SCHEME })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByText(NO_PRODUCT_NOTE)).toBeInTheDocument()

    // Returning to the first vendor does not bring its product back.
    await user.selectOptions(select('Agent'), 'v_issuer')
    await settle()
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()
    expect(screen.getByRole('button', { name: CARD })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByRole('button', { name: CARD_B })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    session.stop()
  })

  it('shows MAL with no product rows, no gate panel and no jump', async () => {
    const { session, user } = await mount()
    await openTab(user, 'Agents')
    await pick(user, CARD)
    expect(block('Gate panel p_card')).toBeInTheDocument()

    await user.selectOptions(select('Agent'), 'MAL_X')
    await settle()
    expect(field(block(MAL_ROW), 'id')).toBe('MAL_X')
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()
    expect(screen.queryByRole('region', { name: /^Product / })).toBeNull()
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    expect(screen.queryByText(NO_PRODUCT_NOTE)).toBeNull()
    expect(screen.queryByRole('combobox', { name: 'Counterparty' })).toBeNull()
    for (const name of [...gateButtons(), ...OLD_LABELS, ...JUMP_BUTTONS]) expect(screen.queryByRole('button', { name })).toBeNull()
    for (const name of [EVERYONE, ONE_PARTY]) expect(screen.queryByRole('group', { name })).toBeNull()
    // Its controls are the party link of its own id and `Open in Flows`.
    expect(within(panel('Agents')).getAllByRole('button').map((b) => b.textContent)).toEqual(['MAL_X', OPEN_IN_FLOWS])
    expect(flowLinks(block(MAL_ROW)).map((el) => el.getAttribute('aria-label'))).toEqual([flowName('MAL_X (MAL)')])
    session.stop()
  })

  it('offers no product to select on a vendor without products', async () => {
    const snapshot = makeSnapshot()
    snapshot.vendors!.v_empty = { vendor_id: 'v_empty', vendor_label: 'Empty One', operational: true, products: {} }
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    await user.selectOptions(select('Agent'), 'v_empty')
    await settle()
    expect(block('Vendor v_empty')).toBeInTheDocument()
    expect(screen.getByText('(no products)')).toBeInTheDocument()
    expect(screen.queryByText(NO_PRODUCT_NOTE)).toBeNull()
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    session.stop()
  })

  it('keeps the selected product and counterparty when the operator leaves World and returns', async () => {
    const { session, user } = await mountApp()
    await openTab(user, 'Agents')
    await pick(user, CARD)
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()

    await user.click(screen.getByRole('tab', { name: /Logs/ }))
    await settle()
    expect(session.getState().ui.section).toBe('logs')
    expect(screen.queryByRole('region', { name: 'Gate panel p_card' })).toBeNull()

    await user.click(screen.getByRole('tab', { name: /World/ }))
    await settle()
    expect(screen.getByRole('tab', { name: 'Agents' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('button', { name: CARD })).toHaveAttribute('aria-pressed', 'true')
    expect(block('Gate panel p_card')).toBeInTheDocument()
    expect(select('Counterparty').value).toBe('pop_a')
    expectBlocked(disableFor('pop_a'))
    expectAvailable(enableFor('pop_a'))

    // The same holds across the World sub-tabs.
    await openTab(user, 'Summary')
    await openTab(user, 'Agents')
    expect(block('Gate panel p_card')).toBeInTheDocument()
    expect(select('Counterparty').value).toBe('pop_a')
    session.stop()
  })
})

describe('World selectors follow the snapshot', () => {
  beforeEach(() => MockEventSource.reset())

  it('moves the vendor to its default and drops the product and counterparty when the vendor leaves the snapshot', async () => {
    const { session, es, user } = await mount()
    await openTab(user, 'Agents')
    await user.selectOptions(select('Agent'), 'v_scheme')
    await pick(user, SCHEME)
    await user.selectOptions(select('Counterparty'), 'v_scheme')
    await settle()
    expectAvailable(disableFor('v_scheme'))

    // The next snapshot of the same world no longer carries that vendor.
    const without = makeSnapshot({ tick_id: 6, last_event_seq: 1 })
    delete without.vendors!.v_scheme
    es.emit({ event: 'state_snapshot', data: without, seq: 2 })
    await settle()

    expect(select('Agent').value).toBe('v_issuer')
    expect(block('Vendor v_issuer')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    expect(screen.getByRole('button', { name: CARD })).toHaveAttribute('aria-pressed', 'false')
    for (const name of [...gateButtons(), ...gateButtons('v_scheme')]) expect(screen.queryByRole('button', { name })).toBeNull()
    expect(session.getState().ui.scope.worldAgent).toBeUndefined()
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()
    expect(session.getState().ui.scope.worldCounterparty).toBeUndefined()

    // The id coming back does not re-select it: the target stays explicit.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 7, last_event_seq: 2 }), seq: 3 })
    await settle()
    expect(optionValues(select('Agent'))).toContain('v_scheme')
    expect(select('Agent').value).toBe('v_issuer')
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    await user.selectOptions(select('Agent'), 'v_scheme')
    await settle()
    expect(screen.getByRole('button', { name: SCHEME })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    session.stop()
  })

  it('drops the selected product when it leaves the snapshot, and the counterparty when it does', async () => {
    const { session, es, user } = await mount(twoProducts())
    await openTab(user, 'Agents')
    await pick(user, CARD_B)
    await user.selectOptions(select('Counterparty'), 'pop_b')
    await settle()
    expectAvailable(disableFor('pop_b'))
    expectBlocked(enableFor('pop_b'))

    // The counterparty leaves: the product stays selected, the party does not.
    const noPop = twoProducts()
    noPop.tick_id = 6
    noPop.last_event_seq = 1
    delete noPop.pops!.pop_b
    es.emit({ event: 'state_snapshot', data: noPop, seq: 2 })
    await settle()
    expect(block('Gate panel p_card_b')).toBeInTheDocument()
    expect(select('Counterparty').value).toBe(SCOPE_NONE)
    expect(session.getState().ui.scope.worldCounterparty).toBeUndefined()
    // The buttons no longer name the party that left, and both are blocked.
    expect(screen.queryByRole('button', { name: disableFor('pop_b') })).toBeNull()
    expectBlocked(disableFor(), enableFor())
    expectAvailable(OPEN_ONBOARD)

    // The product leaves: its vendor stays, with no product selected.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 7, last_event_seq: 2 }), seq: 3 })
    await settle()
    expect(select('Agent').value).toBe('v_issuer')
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()
    expect(screen.getByText(NO_PRODUCT_NOTE)).toBeInTheDocument()

    // It comes back unselected.
    const back = twoProducts()
    back.tick_id = 8
    back.last_event_seq = 3
    es.emit({ event: 'state_snapshot', data: back, seq: 4 })
    await settle()
    expect(screen.getByRole('button', { name: CARD_B })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    session.stop()
  })

  it('returns to Summary and clears the selectors, the product, the counterparty and the last-tick block on a world reset', async () => {
    const { session, es, user } = await mount()
    // A tick committed in the world that is about to be replaced.
    es.emit({ event: 'tick_committed', seq: 1, data: { tick_id: 6, onboard_accepted: 12, transact_succeeded: 30 } })
    await settle()
    expect(field(block('Last committed tick'), 'tick')).toBe('6')
    expect(field(block('Last committed tick'), 'onboard accepted')).toBe('12')
    await openTab(user, 'Agents')
    await user.selectOptions(select('Agent'), 'v_scheme')
    await pick(user, SCHEME)
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await user.click(gate(CLOSE_ONBOARD))
    await settle()
    expect(screen.getByRole('status', { name: ACK })).toBeInTheDocument()
    expect(session.getState().ui.scope).toMatchObject({
      worldAgent: 'v_scheme',
      worldProduct: 'p_scheme',
      worldCounterparty: 'pop_a',
    })

    // A reloaded world with other parties: every option is rebuilt from it.
    const reloaded = makeSnapshot({
      world_generation: 1,
      tick_id: 0,
      last_event_seq: 0,
      vendors: {
        v_new: {
          vendor_id: 'v_new',
          vendor_label: 'New Vendor',
          operational: true,
          products: { p_new: { product_id: 'p_new', product_label: 'New Product', accepting_onboard: true } },
        },
      },
      pops: { pop_new: { pop_id: 'pop_new', pop_label: 'New Pop', pop_count: 5 } },
    })
    delete reloaded.mal
    es.emit({ event: 'world_restarted', seq: 1, data: { world_generation: 1, tick_id: 0, snapshot: reloaded } })
    await settle()

    expect(screen.getByRole('tab', { name: 'Summary' })).toHaveAttribute('aria-selected', 'true')
    expect(session.getState().ui.subtab.world).toBe('summary')
    expect(session.getState().ui.scope).toEqual({})
    expect(field(block('Simulation context'), 'generation')).toBe('1')
    expect(field(block('World totals'), 'population')).toBe('5')
    expect(screen.queryByRole('region', { name: MAL_ROW })).toBeNull()
    // The figures of the old world's last tick are gone: the new world has
    // committed no tick yet.
    expect(screen.queryByRole('region', { name: 'Last committed tick' })).toBeNull()
    expect(session.getState().lastTickSummary).toBeNull()

    await openTab(user, 'Agents')
    expect(optionValues(select('Agent'))).toEqual(['v_new'])
    expect(select('Agent').value).toBe('v_new')
    // No product of the new world is selected and no acknowledgement is left.
    expect(screen.getByRole('button', { name: 'New Product (p_new)' })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    expect(screen.queryByRole('status', { name: ACK })).toBeNull()
    for (const name of [...gateButtons(), ...gateButtons('pop_a')]) expect(screen.queryByRole('button', { name })).toBeNull()

    await pick(user, 'New Product (p_new)')
    expect(select('Counterparty').value).toBe(SCOPE_NONE)
    expect(optionValues(select('Counterparty'))).toEqual([SCOPE_NONE, 'v_new', 'pop_new'])
    // The new product states one flag: onboarding is open.
    expectBlocked(OPEN_ONBOARD, disableFor(), enableFor())
    expectAvailable(CLOSE_ONBOARD, OPEN_TRANSACT, CLOSE_TRANSACT)

    await openTab(user, 'Pops')
    expect(select('Pop').value).toBe('pop_new')
    expect(screen.getByText('(no instrument links)')).toBeInTheDocument()
    session.stop()
  })
})

describe('World in-app links', () => {
  beforeEach(() => MockEventSource.reset())

  /** A world whose Pop banks at a custodian and spends at a channel. */
  function linkedWorld(): Snapshot {
    const snapshot = twoProducts()
    snapshot.vendors!.v_bank = {
      vendor_id: 'v_bank',
      vendor_label: 'Bank One',
      operational: true,
      products: {
        p_deposits: { product_id: 'p_deposits', product_label: 'Deposits One', product_class: 'CustodianProduct' },
      },
    }
    snapshot.pops!.pop_a = {
      ...snapshot.pops!.pop_a,
      custodian_vendor_id: 'v_bank',
      custodian_product_id: 'p_deposits',
      channel_links: [{ vendor_id: 'v_scheme', product_id: 'p_scheme', known: true, spend_share: 1 }],
    }
    return snapshot
  }

  it('opens Agents on MAL from the MAL id on Summary, and moves focus to the pane', async () => {
    const { session, user } = await mount()
    const id = link(block(MAL_ROW), 'MAL_X')
    expect(id.tagName).toBe('BUTTON')
    await user.click(id)
    await settle()

    expect(session.getState().ui.section).toBe('world')
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope.worldAgent).toBe('MAL_X')
    expect(screen.getByRole('tab', { name: 'Agents' })).toHaveAttribute('aria-selected', 'true')
    expect(select('Agent').value).toBe('MAL_X')
    expect(field(block(MAL_ROW), 'id')).toBe('MAL_X')
    expect(screen.queryByRole('region', { name: /^Product / })).toBeNull()
    expect(panel('Agents')).toHaveFocus()

    // MAL keeps its party link on its Agents row, and no product jump.
    expect(link(block(MAL_ROW), 'MAL_X')).toBeInTheDocument()
    for (const name of JUMP_BUTTONS) expect(screen.queryByRole('button', { name })).toBeNull()
    expect(screen.queryByRole('group', { name: 'Open this product in' })).toBeNull()
    session.stop()
  })

  it('opens the party of each disabled counterparty on Agents: a Pop on Pops, a vendor on Agents', async () => {
    const snapshot = twoProducts()
    snapshot.vendors!.v_issuer.products!.p_card.disabled_counterparties = ['pop_b', 'v_scheme']
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Agents')
    const row = block('Product p_card')
    expect(field(row, 'tx disabled for')).toBe('pop_b, v_scheme')

    // A vendor: Agents again, on that vendor, with no product selected.
    await pick(user, CARD)
    await user.click(link(block('Gate panel p_card'), 'v_scheme'))
    await settle()
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope.worldAgent).toBe('v_scheme')
    expect(session.getState().ui.scope.worldProduct).toBeUndefined()
    expect(select('Agent').value).toBe('v_scheme')
    expect(block('Vendor v_scheme')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
    // The link was on the same sub-tab: focus still moves to the pane.
    expect(panel('Agents')).toHaveFocus()

    // A Pop: Pops, on that Pop.
    await user.selectOptions(select('Agent'), 'v_issuer')
    await settle()
    await user.click(link(block('Product p_card'), 'pop_b'))
    await settle()
    expect(session.getState().ui.subtab.world).toBe('pops')
    expect(session.getState().ui.scope.worldPop).toBe('pop_b')
    expect(select('Pop').value).toBe('pop_b')
    expect(block('Pop pop_b')).toBeInTheDocument()
    expect(panel('Pops')).toHaveFocus()
    session.stop()
  })

  it('keeps keyboard focus on a disabled-counterparty link when a tick adds a party that sorts before it', async () => {
    // FOC-1. The links are keyed by id, not by position: a snapshot that
    // inserts an earlier id must not rebuild the link the operator is on.
    const snapshot = makeSnapshot()
    snapshot.vendors!.v_issuer.products!.p_card.disabled_counterparties = ['pop_a', 'v_scheme']
    const { session, es, user } = await mountApp(snapshot)
    await openTab(user, 'Agents')
    await pick(user, CARD)
    const focused = link(block('Gate panel p_card'), 'v_scheme')
    focused.focus()
    expect(focused).toHaveFocus()

    const next = makeSnapshot({ tick_id: 6, last_event_seq: 1 })
    next.vendors!.v_issuer.products!.p_card.disabled_counterparties = ['pop_a', 'v_acquirer', 'v_scheme']
    es.emit({ event: 'state_snapshot', data: next, seq: 2 })
    await settle()

    const gates = block('Gate panel p_card')
    expect(field(gates, 'tx disabled for')).toBe('pop_a, v_acquirer, v_scheme')
    // The same element, still in the page, still focused: not a rebuilt one
    // with focus dropped to the page.
    expect(focused).toBeInTheDocument()
    expect(link(gates, 'v_scheme')).toBe(focused)
    expect(focused).toHaveFocus()
    expect(document.body).not.toHaveFocus()
    // Enter still activates it.
    await user.keyboard('{Enter}')
    await settle()
    expect(session.getState().ui.scope.worldAgent).toBe('v_scheme')

    // The same id twice: each link has a key of its own (the id and its order
    // among equal ids), so React reports no duplicate key.
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {})
    const twice = makeSnapshot({ tick_id: 7, last_event_seq: 2 })
    twice.vendors!.v_issuer.products!.p_card.disabled_counterparties = ['pop_a', 'pop_a', 'v_scheme']
    es.emit({ event: 'state_snapshot', data: twice, seq: 3 })
    await settle()
    await user.selectOptions(select('Agent'), 'v_issuer')
    await settle()
    expect(field(block('Product p_card'), 'tx disabled for')).toBe('pop_a, pop_a, v_scheme')
    expect(within(block('Product p_card')).getAllByRole('button', { name: 'pop_a' })).toHaveLength(2)
    expect(errors).not.toHaveBeenCalled()
    session.stop()
  })

  it('opens the vendor from its own id on Agents', async () => {
    const { session, user } = await mount()
    await openTab(user, 'Agents')
    await pick(user, CARD)
    await user.click(link(block('Vendor v_issuer'), 'v_issuer'))
    await settle()
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(select('Agent').value).toBe('v_issuer')
    expect(block('Vendor v_issuer')).toBeInTheDocument()
    expect(panel('Agents')).toHaveFocus()
    session.stop()
  })

  it('opens the Pop from its own id on Pops', async () => {
    const { session, user } = await mount(twoProducts())
    await openTab(user, 'Pops')
    await user.selectOptions(select('Pop'), 'pop_b')
    await settle()
    const head = block('Pop pop_b')
    expect(within(head).getByRole('heading')).toHaveTextContent('Pop B (pop_b)')
    await user.click(link(head, 'pop_b'))
    await settle()
    expect(session.getState().ui.subtab.world).toBe('pops')
    expect(session.getState().ui.scope.worldPop).toBe('pop_b')
    expect(block('Pop pop_b')).toBeInTheDocument()
    expect(panel('Pops')).toHaveFocus()
    session.stop()
  })

  it('opens the vendor and the product of an instrument link, a channel link and the custodian on Pops', async () => {
    const { session, user } = await mount(linkedWorld())

    const cases: { region: string; vendor: string; product: string; heading: string }[] = [
      { region: 'Link v_issuer/p_card', vendor: 'v_issuer', product: 'p_card', heading: CARD },
      { region: 'Channel v_scheme/p_scheme', vendor: 'v_scheme', product: 'p_scheme', heading: SCHEME },
      { region: 'Pop pop_a', vendor: 'v_bank', product: 'p_deposits', heading: 'Deposits One (p_deposits)' },
    ]
    for (const c of cases) {
      // The vendor id: Agents on that vendor, no product selected.
      await openTab(user, 'Pops')
      expect(select('Pop').value).toBe('pop_a')
      await user.click(link(block(c.region), c.vendor))
      await settle()
      expect(session.getState().ui.subtab.world, c.region).toBe('agents')
      expect(session.getState().ui.scope.worldAgent).toBe(c.vendor)
      expect(session.getState().ui.scope.worldProduct).toBeUndefined()
      expect(select('Agent').value).toBe(c.vendor)
      expect(block(`Vendor ${c.vendor}`)).toBeInTheDocument()
      expect(screen.queryByRole('region', { name: /^Gate panel / })).toBeNull()
      expect(panel('Agents')).toHaveFocus()

      // The product id: Agents on its vendor with that product selected, so
      // the gate panel is open.
      await user.selectOptions(select('Agent'), 'MAL_X')
      await openTab(user, 'Pops')
      await user.click(link(block(c.region), c.product))
      await settle()
      expect(session.getState().ui.subtab.world, c.region).toBe('agents')
      expect(session.getState().ui.scope.worldAgent).toBe(c.vendor)
      expect(session.getState().ui.scope.worldProduct).toBe(c.product)
      expect(session.getState().ui.scope.worldCounterparty).toBeUndefined()
      expect(select('Agent').value).toBe(c.vendor)
      expect(screen.getByRole('button', { name: c.heading })).toHaveAttribute('aria-pressed', 'true')
      const gates = block(`Gate panel ${c.product}`)
      for (const name of [EVERYONE, ONE_PARTY]) expect(within(gates).getByRole('group', { name })).toBeInTheDocument()
      expect(select('Counterparty').value).toBe(SCOPE_NONE)
      expect(panel('Agents')).toHaveFocus()
    }
    // The custodian reads as before: vendor/product.
    await openTab(user, 'Pops')
    expect(field(block('Pop pop_a'), 'custodian')).toBe('v_bank/p_deposits')
    session.stop()
  })

  it('opens the custodian product when the Pop names it without its vendor', async () => {
    const snapshot = linkedWorld()
    snapshot.pops!.pop_a = { ...snapshot.pops!.pop_a, custodian_vendor_id: null }
    const { session, user } = await mount(snapshot)
    await openTab(user, 'Pops')
    const head = block('Pop pop_a')
    expect(field(head, 'custodian')).toBe('p_deposits')
    expect(within(head).queryByRole('button', { name: 'v_bank' })).toBeNull()
    await user.click(link(head, 'p_deposits'))
    await settle()
    expect(session.getState().ui.subtab.world).toBe('agents')
    expect(session.getState().ui.scope.worldAgent).toBe('v_bank')
    expect(session.getState().ui.scope.worldProduct).toBe('p_deposits')
    expect(block('Gate panel p_deposits')).toBeInTheDocument()
    expect(panel('Agents')).toHaveFocus()
    session.stop()
  })

  it('lands on World with focus on the pane when a link in another section opens a party or a product', async () => {
    const { session } = await mountApp()
    session.setSection('logs')
    await settle()
    expect(screen.queryByRole('tablist', { name: 'World sub-tabs' })).toBeNull()

    session.openProduct('p_scheme')
    await waitFor(() => expect(panel('Agents')).toHaveFocus())
    expect(session.getState().ui.section).toBe('world')
    expect(select('Agent').value).toBe('v_scheme')
    expect(block('Gate panel p_scheme')).toBeInTheDocument()

    session.setSection('logs')
    await settle()
    session.openParty('pop_a')
    await waitFor(() => expect(panel('Pops')).toHaveFocus())
    expect(select('Pop').value).toBe('pop_a')

    // Opening World by its tab afterwards does not take focus again.
    session.setSection('logs')
    await settle()
    session.setSection('world')
    await settle()
    expect(panel('Pops')).not.toHaveFocus()
    session.stop()
  })

  it('stays on the current view and says so when the id is not in the snapshot', async () => {
    const snapshot = makeSnapshot()
    snapshot.vendors!.v_issuer.products!.p_card.disabled_counterparties = ['ghost_party']
    snapshot.pops!.pop_a.channel_links = [{ vendor_id: 'v_scheme', product_id: 'ghost_product', spend_share: 1 }]
    const { session, user } = await mountApp(snapshot)
    expect(screen.queryByTestId('link-notice')).toBeNull()

    // An unknown party among the disabled counterparties of a product.
    await openTab(user, 'Agents')
    await pick(user, CARD)
    const ui = session.getState().ui
    const ghost = link(block('Gate panel p_card'), 'ghost_party')
    await user.click(ghost)
    await settle()
    expect(session.getState().ui).toEqual(ui)
    expect(screen.getByRole('tab', { name: 'Agents' })).toHaveAttribute('aria-selected', 'true')
    expect(block('Gate panel p_card')).toBeInTheDocument()
    expect(screen.getByTestId('link-notice')).toHaveTextContent(/ghost_party is not in the snapshot/)
    // Focus stays on the link the operator used.
    expect(link(block('Gate panel p_card'), 'ghost_party')).toHaveFocus()

    await user.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByTestId('link-notice')).toBeNull()

    // An unknown product on a channel link of a Pop.
    await openTab(user, 'Pops')
    const popsUi = session.getState().ui
    await user.click(link(block('Channel v_scheme/ghost_product'), 'ghost_product'))
    await settle()
    expect(session.getState().ui).toEqual(popsUi)
    expect(block('Pop pop_a')).toBeInTheDocument()
    expect(screen.getByTestId('link-notice')).toHaveTextContent(/ghost_product is not in the snapshot/)
    session.stop()
  })

  it('writes every link as a keyboard-reachable button whose text is the literal id', async () => {
    const { session, user, view } = await mount(linkedWorld())
    const links = () => [...view.container.querySelectorAll<HTMLButtonElement>('button.link')]
    // An id link reads as its literal id. `Open in Flows` is an action, not
    // an id: it reads as its label and carries no link kind (handoff 103).
    const isFlow = (b: HTMLElement) => b.hasAttribute('data-flow-link')
    const idLinks = () => links().filter((b) => !isFlow(b) && b.dataset.linkKind !== 'balances')
    expect(links().map((b) => b.textContent)).toEqual(['MAL_X'])

    await openTab(user, 'Agents')
    await user.selectOptions(select('Agent'), 'v_issuer')
    await settle()
    expect(idLinks().map((b) => b.textContent)).toEqual(['v_issuer', 'pop_a'])
    expect(links().filter(isFlow).map((b) => [b.textContent, b.dataset.linkKind])).toEqual([[OPEN_IN_FLOWS, undefined]])

    await openTab(user, 'Pops')
    // The one link that is neither an id nor that action is the instrument
    // balance, which reads as its figure (handoff 96).
    expect(idLinks().map((b) => b.textContent)).toEqual(['pop_a', 'v_bank', 'p_deposits', 'v_issuer', 'p_card', 'v_scheme', 'p_scheme'])
    expect(links().filter((b) => b.dataset.linkKind === 'balances').map((b) => b.textContent)).toEqual(['9,000.00 USD'])
    expect(links().filter(isFlow).map((b) => b.textContent)).toEqual([OPEN_IN_FLOWS])
    for (const b of links()) {
      expect(b.type).toBe('button')
      expect(b.tabIndex).toBe(0)
      // No interactive element is nested inside another.
      expect(b.querySelector('button, a, select, input')).toBeNull()
      expect(b.parentElement?.closest('button, a')).toBeNull()
    }
    expect(view.container.querySelector('a')).toBeNull()
    session.stop()
  })
})

describe('World / Pops links to Accounts / Balances', () => {
  beforeEach(() => MockEventSource.reset())

  // Handoff 96 criterion 7. Spec 60 §Container kinds, Links: cash in hand
  // opens Balances on the Pop's cash-in-hand row; bank claim opens Balances
  // on the custodian product with the Pop selector set to that Pop; an
  // instrument balance opens Balances on that instrument with the Pop
  // selector set to that Pop.

  const POP_CASH: ContainerRow = {
    agent_id: 'pop_a',
    product_id: 'pop_a',
    container_ref: 'pop_cash',
    pop_id: null,
    path: '[Container][Cash][pop_a]',
    currency: 'USD',
    current_balance: 760000,
  }
  const POP_CLAIM: ContainerRow = {
    agent_id: 'v_bank',
    product_id: 'p_deposits',
    container_ref: 'deposits',
    pop_id: 'pop_a',
    holder_id: 'pop_a',
    claim_ref: 'pop_deposit',
    path: '[Container][Deposits][pop_a][pop_deposit]',
    currency: 'USD',
    current_balance: 2336403.32,
  }
  /** The issuer's claim at the same custodian: its holder is a product. */
  const ISSUER_CLAIM: ContainerRow = {
    agent_id: 'v_bank',
    product_id: 'p_deposits',
    container_ref: 'deposits',
    pop_id: null,
    holder_id: 'p_card',
    claim_ref: 'fee_account',
    path: '[Container][Deposits][p_card][fee_account]',
    currency: 'USD',
    current_balance: 15000,
  }
  const BANK_CASH: ContainerRow = {
    agent_id: 'v_bank',
    product_id: 'p_deposits',
    container_ref: 'custodian_cash_container',
    pop_id: null,
    path: '[Vault][p_deposits]',
    currency: 'USD',
    current_balance: 2351403.32,
  }

  /** A banked Pop: cash in hand, a claim at a custodian that also keeps the
   *  issuer's claim and its own cash, and a balance on one instrument. */
  function bankedWorld(): Snapshot {
    const snapshot = makeSnapshot()
    snapshot.vendors!.v_bank = {
      vendor_id: 'v_bank',
      vendor_label: 'Bank One',
      operational: true,
      products: {
        p_deposits: { product_id: 'p_deposits', product_label: 'Deposits One', product_class: 'CustodianProduct' },
      },
    }
    snapshot.pops!.pop_a = {
      ...snapshot.pops!.pop_a,
      own_funds: money('3096403.32'),
      cash_in_hand: money('760000.00'),
      bank_claim: money('2336403.32'),
      custodian_vendor_id: 'v_bank',
      custodian_product_id: 'p_deposits',
    }
    snapshot.containers = [...snapshot.containers!, POP_CASH, POP_CLAIM, ISSUER_CLAIM, BANK_CASH]
    return snapshot
  }

  /** The instrument's row of the Pop, as the harness world carries it. */
  const instrumentRow = (snapshot: Snapshot): ContainerRow =>
    snapshot.containers!.find((row) => row.product_id === 'p_card' && row.pop_id === 'pop_a') as ContainerRow

  const IN_BALANCES = 'in Accounts / Balances'
  const CASH_LINK = `cash in hand 760,000.00 USD: open this row ${IN_BALANCES}`
  const CLAIM_LINK = `bank claim 2,336,403.32 USD: open this Pop's claim at p_deposits ${IN_BALANCES}`
  const BALANCE_LINK = `balance 9,000.00 USD: open this Pop's balance on p_card ${IN_BALANCES}`

  const main = () => screen.getByRole('main', { name: 'Section content' })
  const combo = (name: string) => within(main()).queryByRole('combobox', { name }) as HTMLSelectElement | null

  async function openPops(snapshot: Snapshot) {
    const mounted = await mountApp(snapshot)
    await openTab(mounted.user, 'Pops')
    return mounted
  }

  async function backToPops(session: Session, user: User) {
    session.setSection('world')
    await settle()
    await openTab(user, 'Pops')
  }

  it('writes the three figures as link buttons that say where they lead, with the figure text unchanged', async () => {
    const { session } = await openPops(bankedWorld())
    const head = block('Pop pop_a')
    const row = block('Link v_issuer/p_card')
    const cases: [HTMLElement, string, string, string][] = [
      [head, 'cash in hand', CASH_LINK, '760,000.00 USD'],
      [head, 'bank claim', CLAIM_LINK, '2,336,403.32 USD'],
      [row, 'balance', BALANCE_LINK, '9,000.00 USD'],
    ]
    for (const [scope, label, name, figure] of cases) {
      expect(field(scope, label), label).toBe(figure)
      const el = within(scope).getByRole('button', { name }) as HTMLButtonElement
      expect(el.type).toBe('button')
      expect(el.tabIndex).toBe(0)
      expect(el).toHaveClass('link')
      expect(el).toHaveTextContent(figure)
      // The visible figure is part of the accessible name.
      expect(name).toContain(figure)
      // No interactive element is nested inside another.
      expect(el.querySelector('button, a, select, input')).toBeNull()
      expect(el.parentElement?.closest('button, a')).toBeNull()
    }
    // The other figures stay plain text.
    for (const label of ['own funds', 'wallet funds']) {
      const dd = within(head).getByText(label, { selector: 'dt' }).parentElement?.querySelector('dd')
      expect(dd?.querySelector('button'), label).toBeNull()
    }
    for (const label of ['available', 'held']) {
      const dd = within(row).getByText(label, { selector: 'dt' }).parentElement?.querySelector('dd')
      expect(dd?.querySelector('button'), label).toBeNull()
    }
    // The party and product links of the Pop are still there.
    expect(link(head, 'pop_a')).toBeInTheDocument()
    expect(link(head, 'v_bank')).toBeInTheDocument()
    expect(link(head, 'p_deposits')).toBeInTheDocument()
    expect(link(row, 'p_card')).toBeInTheDocument()
    expect(main().querySelector('a')).toBeNull()
    session.stop()
  })

  it.each(['click', 'keyboard'])('opens the cash-in-hand row of the Pop from "cash in hand" (%s)', async (how) => {
    const snapshot = bankedWorld()
    const { session, user } = await openPops(snapshot)
    // Scopes the operator left on Balances before.
    session.setScope('accountsProduct', 'p_scheme')
    session.setScope('accountsPop', 'pop_a')
    await settle()
    const el = within(block('Pop pop_a')).getByRole('button', { name: CASH_LINK })
    if (how === 'click') await user.click(el)
    else {
      el.focus()
      await user.keyboard('{Enter}')
    }
    await settle()
    const state = session.getState()
    expect(state.ui.section).toBe('accounts')
    expect(state.ui.subtab.accounts).toBe('balances')
    // The product of a Pop's built-in container is the Pop id.
    expect(state.ui.scope.accountsProduct).toBe('pop_a')
    expect(state.ui.scope.accountsPop).toBeUndefined()
    expect(state.ui.scope.accountsRow).toBe(rowKey(POP_CASH))
    expect(combo('Product')?.value).toBe('pop_a')
    // Keyboard focus moved into Balances with the operator.
    await waitFor(() => expect(main().contains(document.activeElement)).toBe(true))
    expect(document.body).not.toHaveFocus()
    expect(main().textContent).toContain('pop_cash')
    expect(main().textContent).not.toContain('scheme_vault')
    // The World selection is untouched.
    expect(state.ui.scope.worldPop ?? 'pop_a').toBe('pop_a')
    session.stop()
  })

  it.each(['click', 'keyboard'])('opens the custodian product with the Pop selected from "bank claim" (%s)', async (how) => {
    const snapshot = bankedWorld()
    const { session, user } = await openPops(snapshot)
    const el = within(block('Pop pop_a')).getByRole('button', { name: CLAIM_LINK })
    if (how === 'click') await user.click(el)
    else {
      el.focus()
      await user.keyboard('{Enter}')
    }
    await settle()
    const state = session.getState()
    expect(state.ui.section).toBe('accounts')
    expect(state.ui.subtab.accounts).toBe('balances')
    expect(state.ui.scope.accountsProduct).toBe('p_deposits')
    expect(state.ui.scope.accountsPop).toBe('pop_a')
    // One row of that custodian is this Pop's claim: the issuer's claim and
    // the custodian's cash are other rows.
    expect(state.ui.scope.accountsRow).toBe(rowKey(POP_CLAIM))
    expect(state.ui.scope.accountsRow).not.toBe(rowKey(ISSUER_CLAIM))
    expect(combo('Product')?.value).toBe('p_deposits')
    // Keyboard focus moved into Balances with the operator.
    await waitFor(() => expect(main().contains(document.activeElement)).toBe(true))
    expect(document.body).not.toHaveFocus()
    expect(combo('Pop')?.value).toBe('pop_a')
    expect(main().textContent).toContain('pop_deposit')
    session.stop()
  })

  it.each(['click', 'keyboard'])('opens the instrument with the Pop selected from an instrument "balance" (%s)', async (how) => {
    const snapshot = bankedWorld()
    const { session, user } = await openPops(snapshot)
    session.setScope('accountsProduct', 'p_scheme')
    await settle()
    const el = within(block('Link v_issuer/p_card')).getByRole('button', { name: BALANCE_LINK })
    if (how === 'click') await user.click(el)
    else {
      el.focus()
      await user.keyboard('{Enter}')
    }
    await settle()
    const state = session.getState()
    expect(state.ui.section).toBe('accounts')
    expect(state.ui.subtab.accounts).toBe('balances')
    expect(state.ui.scope.accountsProduct).toBe('p_card')
    expect(state.ui.scope.accountsPop).toBe('pop_a')
    expect(state.ui.scope.accountsRow).toBe(rowKey(instrumentRow(snapshot)))
    expect(combo('Product')?.value).toBe('p_card')
    // Keyboard focus moved into Balances with the operator.
    await waitFor(() => expect(main().contains(document.activeElement)).toBe(true))
    expect(document.body).not.toHaveFocus()
    expect(combo('Pop')?.value).toBe('pop_a')
    expect(main().textContent).toContain('customer_funds')
    session.stop()
  })

  it('opens the balance of the instrument and the Pop of the link that was used', async () => {
    // Two instruments and two Pops: nothing is taken from a default.
    const snapshot = bankedWorld()
    snapshot.vendors!.v_issuer.products!.p_card_b = {
      product_id: 'p_card_b',
      product_label: 'Card Two',
      product_class: 'RetailPayment-Card-Prepaid',
    }
    const rowB: ContainerRow = {
      agent_id: 'v_issuer',
      product_id: 'p_card_b',
      container_ref: 'customer_funds',
      pop_id: 'pop_b',
      holder_id: 'pop_b',
      path: '[Container][p_card_b][Customer][pop_b]',
      currency: 'USD',
      current_balance: 55,
    }
    const cashB: ContainerRow = { ...POP_CASH, agent_id: 'pop_b', product_id: 'pop_b', current_balance: 70 }
    snapshot.pops!.pop_b = {
      pop_id: 'pop_b',
      pop_label: 'Pop B',
      pop_count: 250,
      cash_in_hand: money('70.00'),
      product_links: [
        { vendor_id: 'v_issuer', product_id: 'p_card', known: true, instrument_balance: money('0.00') },
        { vendor_id: 'v_issuer', product_id: 'p_card_b', known: true, instrument_balance: money('55.00') },
      ],
    }
    snapshot.containers = [...snapshot.containers!, rowB, cashB]
    const { session, user } = await openPops(snapshot)
    await user.selectOptions(select('Pop'), 'pop_b')
    await settle()

    await user.click(
      within(block('Link v_issuer/p_card_b')).getByRole('button', {
        name: `balance 55.00 USD: open this Pop's balance on p_card_b ${IN_BALANCES}`,
      }),
    )
    await settle()
    expect(session.getState().ui.scope).toMatchObject({
      accountsProduct: 'p_card_b',
      accountsPop: 'pop_b',
      accountsRow: rowKey(rowB),
    })

    // The other instrument of the same Pop has no row of this Pop (its row
    // there is the first Pop's): there is no row to open, so the figure is
    // plain text and nothing of that instrument is a Balances link.
    await backToPops(session, user)
    const other = block('Link v_issuer/p_card')
    expect(field(other, 'balance')).toBe('0.00 USD')
    expect(within(other).queryByRole('button', { name: /^balance/ })).toBeNull()
    expect(other.querySelector('[data-link-kind="balances"]')).toBeNull()
    // The same instrument is a link for the Pop that has a row on it.
    await user.selectOptions(select('Pop'), 'pop_a')
    await settle()
    expect(within(block('Link v_issuer/p_card')).getByRole('button', { name: BALANCE_LINK })).toBeInTheDocument()
    await user.selectOptions(select('Pop'), 'pop_b')
    await settle()

    // Cash in hand of the second Pop is that Pop's own row.
    await backToPops(session, user)
    expect(select('Pop').value).toBe('pop_b')
    await user.click(
      within(block('Pop pop_b')).getByRole('button', { name: `cash in hand 70.00 USD: open this row ${IN_BALANCES}` }),
    )
    await settle()
    expect(session.getState().ui.scope.accountsProduct).toBe('pop_b')
    expect(session.getState().ui.scope.accountsRow).toBe(rowKey(cashB))
    session.stop()
  })

  it('shows bank claim as plain text for a Pop that names no custodian', async () => {
    const snapshot = bankedWorld()
    snapshot.pops!.pop_a = { ...snapshot.pops!.pop_a, custodian_vendor_id: null, custodian_product_id: null }
    const { session } = await openPops(snapshot)
    const head = block('Pop pop_a')
    expect(field(head, 'bank claim')).toBe('2,336,403.32 USD')
    expect(within(head).queryByRole('button', { name: /^bank claim/ })).toBeNull()
    const dd = within(head).getByText('bank claim', { selector: 'dt' }).parentElement?.querySelector('dd')
    expect(dd?.querySelector('button')).toBeNull()
    // Cash in hand is still a link: its row is in the snapshot.
    expect(within(head).getByRole('button', { name: CASH_LINK })).toBeInTheDocument()
    session.stop()
  })

  it('shows cash in hand as plain text when the snapshot has no container row of that Pop', async () => {
    const snapshot = bankedWorld()
    snapshot.containers = snapshot.containers!.filter((row) => row.product_id !== 'pop_a')
    const { session } = await openPops(snapshot)
    const head = block('Pop pop_a')
    expect(field(head, 'cash in hand')).toBe('760,000.00 USD')
    expect(within(head).queryByRole('button', { name: /^cash in hand/ })).toBeNull()
    const dd = within(head).getByText('cash in hand', { selector: 'dt' }).parentElement?.querySelector('dd')
    expect(dd?.querySelector('button')).toBeNull()
    expect(within(head).getByRole('button', { name: CLAIM_LINK })).toBeInTheDocument()
    session.stop()
  })

  // An instrument with no balance container keeps no row for the Pop (the
  // shape of the shipped config with no pipeline: the link carries
  // `instrument_balance` 0 and `containers[]` has no row of that product).
  // There is no row to open, so the figure is text, like cash in hand with no
  // row and bank claim with no custodian.

  /** The `dd` of the balance figure of the instrument link of `p_card`. */
  const balanceCell = () =>
    within(block('Link v_issuer/p_card')).getByText('balance', { selector: 'dt' }).parentElement!.querySelector('dd') as HTMLElement

  function expectBalanceText(figure: string) {
    const row = block('Link v_issuer/p_card')
    expect(field(row, 'balance')).toBe(figure)
    const dd = balanceCell()
    // Plain text: the figure and nothing else, no button and no link.
    expect(dd.textContent).toBe(figure)
    expect(dd.childElementCount).toBe(0)
    expect(within(row).queryByRole('button', { name: /^balance/ })).toBeNull()
    expect(row.querySelector('[data-link-kind="balances"]')).toBeNull()
    expect(row.querySelector('a')).toBeNull()
  }

  function expectBalanceLink(figure: string): HTMLElement {
    const row = block('Link v_issuer/p_card')
    expect(field(row, 'balance')).toBe(figure)
    const el = within(row).getByRole('button', { name: `balance ${figure}: open this Pop's balance on p_card ${IN_BALANCES}` })
    expect(el).toHaveClass('link')
    expect(el).toHaveAttribute('data-link-kind', 'balances')
    expect(el.textContent).toBe(figure)
    expect(balanceCell().textContent).toBe(figure)
    return el
  }

  /** The harness world as a world with no balance container: the Pop holds
   *  cash in hand, the link carries a zero balance as a bare number, and
   *  `containers[]` has the `MAL` sink and the Pop's cash only. */
  function noBalanceContainerWorld(): Snapshot {
    const snapshot = makeSnapshot()
    const pop = snapshot.pops!.pop_a
    snapshot.pops!.pop_a = {
      ...pop,
      cash_in_hand: money('760000.00'),
      product_links: [{ ...pop.product_links![0], instrument_balance: 0, available_balance: 0, held_amount: 0 }],
    }
    snapshot.containers = [
      { agent_id: 'MAL_X', product_id: 'MAL_X', container_ref: 'mal_sink_container', pop_id: null, holder_id: null, claim_ref: null, path: '[Sink][MAL_X]', currency: 'USD', is_sink: true, current_balance: 0 },
      { ...POP_CASH, holder_id: null, claim_ref: null, is_sink: false },
    ]
    return snapshot
  }

  it('shows an instrument balance as plain text when the instrument keeps no row for the Pop', async () => {
    const { session } = await openPops(noBalanceContainerWorld())
    expectBalanceText('0.00 USD')
    // The other figures of the link read as they did.
    const row = block('Link v_issuer/p_card')
    expect(field(row, 'available')).toBe('0.00 USD')
    expect(field(row, 'held')).toBe('0.00 USD')
    // The vendor and the product of the link are still links, and cash in
    // hand still opens its row: it has one.
    expect(link(row, 'v_issuer')).toBeInTheDocument()
    expect(link(row, 'p_card')).toBeInTheDocument()
    expect(within(block('Pop pop_a')).getByRole('button', { name: CASH_LINK })).toBeInTheDocument()
    // The only Balances link on the page is that one.
    expect(main().querySelectorAll('[data-link-kind="balances"]')).toHaveLength(1)
    session.stop()
  })

  it('reads the same as text and as a link, and becomes a link when the row is in the snapshot', async () => {
    const { session, es, user } = await openPops(noBalanceContainerWorld())
    expectBalanceText('0.00 USD')

    // The same world with a balance container: the Pop's row is there, at zero.
    const balanceRow: ContainerRow = {
      agent_id: 'v_issuer',
      product_id: 'p_card',
      container_ref: 'customer_funds',
      pop_id: 'pop_a',
      holder_id: 'pop_a',
      claim_ref: null,
      path: '[Container][p_card][Customer][pop_a]',
      currency: 'USD',
      is_sink: false,
      current_balance: 0,
    }
    const withRow = noBalanceContainerWorld()
    withRow.tick_id = 6
    withRow.last_event_seq = 1
    withRow.containers = [...withRow.containers!, balanceRow]
    es.emit({ event: 'state_snapshot', data: withRow, seq: 2 })
    await settle()
    const el = expectBalanceLink('0.00 USD')
    await user.click(el)
    await settle()
    expect(session.getState().ui.section).toBe('accounts')
    expect(session.getState().ui.subtab.accounts).toBe('balances')
    expect(session.getState().ui.scope).toMatchObject({ accountsProduct: 'p_card', accountsPop: 'pop_a', accountsRow: rowKey(balanceRow) })

    // The row leaves the snapshot again: the figure is text again.
    await backToPops(session, user)
    const without = noBalanceContainerWorld()
    without.tick_id = 7
    without.last_event_seq = 2
    es.emit({ event: 'state_snapshot', data: without, seq: 3 })
    await settle()
    expectBalanceText('0.00 USD')
    session.stop()
  })

  it('counts only a balance row of that Pop on that instrument as the row to open', async () => {
    // Rows that are not the Pop's balance there: the issuer's own cash, the
    // balance of another holder, this Pop's claim on the product, and this
    // Pop's balance on another product.
    const snapshot = noBalanceContainerWorld()
    const rowOn = (product: string, ref: string, extra: Partial<ContainerRow>): ContainerRow => ({
      agent_id: 'v_issuer',
      product_id: product,
      container_ref: ref,
      pop_id: null,
      holder_id: null,
      claim_ref: null,
      path: `[Container][${product}][${ref}]`,
      currency: 'USD',
      is_sink: false,
      current_balance: 5,
      ...extra,
    })
    snapshot.containers = [
      ...snapshot.containers!,
      rowOn('p_card', 'customer_funds_cash_container', {}),
      rowOn('p_card', 'customer_funds', { pop_id: 'pop_z', holder_id: 'pop_z' }),
      rowOn('p_card', 'deposits', { pop_id: 'pop_a', holder_id: 'pop_a', claim_ref: 'savings' }),
      rowOn('p_scheme', 'customer_funds', { pop_id: 'pop_a', holder_id: 'pop_a' }),
    ]
    const { session } = await openPops(snapshot)
    expectBalanceText('0.00 USD')
    session.stop()
  })

  it('shows a figure the link carries as text also when it is not zero and no row answers it', async () => {
    // The harness link carries 9,000.00; the world below has no row for it.
    const snapshot = makeSnapshot()
    snapshot.containers = snapshot.containers!.filter((row) => !(row.product_id === 'p_card' && row.pop_id === 'pop_a'))
    const { session } = await openPops(snapshot)
    expectBalanceText('9,000.00 USD')
    session.stop()
  })

  it('keeps the balance a link in the harness world, where the row is present', async () => {
    const { session } = await openPops(makeSnapshot())
    expectBalanceLink('9,000.00 USD')
    session.stop()
  })

  it('omits a figure the snapshot does not carry: no link is invented', async () => {
    // The harness Pop carries neither `cash_in_hand` nor `bank_claim`.
    const { session } = await openPops(makeSnapshot())
    const head = block('Pop pop_a')
    expect(field(head, 'cash in hand')).toBeNull()
    expect(field(head, 'bank claim')).toBeNull()
    expect(within(head).queryByRole('button', { name: /Accounts \/ Balances/ })).toBeNull()
    session.stop()
  })
})

describe('World / Agents product jumps', () => {
  beforeEach(() => MockEventSource.reset())

  const main = () => screen.getByRole('main', { name: 'Section content' })

  async function openPanel(snapshot: Snapshot = makeSnapshot()) {
    const mounted = await mountApp(snapshot)
    await openTab(mounted.user, 'Agents')
    await mounted.user.selectOptions(select('Agent'), 'v_scheme')
    await pick(mounted.user, SCHEME)
    return mounted
  }

  it('opens Pipeline with product set to the selected product and every other Pipeline filter All', async () => {
    const { session, user } = await openPanel()
    // Filters the operator left on Pipeline before.
    session.setFilter('pipeline', 'product', 'p_card')
    session.setFilter('pipeline', 'kind', 'fee_accrual_event')
    session.setFilter('pipeline', 'status', 'invoiced')
    session.setFilter('pipeline', 'text', 'fee')
    session.setFilter('pipeline', 'tickFrom', '2')
    session.setFilter('pipeline', 'tickTo', '4')
    await settle()

    await user.click(within(block('Gate panel p_scheme')).getByRole('button', { name: 'Pipeline' }))
    await settle()
    const state = session.getState()
    expect(state.ui.section).toBe('pipeline')
    const product = filterKey('pipeline', 'product')
    expect(state.ui.scope[product]).toBe('p_scheme')
    for (const key of filterKeys('pipeline')) {
      if (key !== product) expect(state.ui.scope[key], key).toBeUndefined()
    }

    // The filter bar shows it: product is that product, every other selector All.
    const bar = within(screen.getByRole('group', { name: 'Pipeline filters' }))
    expect((bar.getByRole('combobox', { name: 'Product' }) as HTMLSelectElement).value).toBe('p_scheme')
    for (const el of bar.getAllByRole('combobox') as HTMLSelectElement[]) {
      if (el.getAttribute('aria-label') !== 'Product') expect(el.value, el.getAttribute('aria-label') ?? '').toBe(SCOPE_ALL)
    }
    expect((bar.getByRole('spinbutton', { name: 'Tick from' }) as HTMLInputElement).value).toBe('')
    expect((bar.getByRole('spinbutton', { name: 'Tick to' }) as HTMLInputElement).value).toBe('')
    expect((bar.getByRole('searchbox', { name: 'Text' }) as HTMLInputElement).value).toBe('')
    await waitFor(() => expect(within(main()).getByRole('listbox')).toHaveFocus())
    // The World selection is untouched by the jump.
    expect(state.ui.scope).toMatchObject({ worldAgent: 'v_scheme', worldProduct: 'p_scheme' })
    session.stop()
  })

  it('opens Books / Ledgers scoped to the selected product', async () => {
    const { session, user } = await openPanel()
    session.setSubtab('books', 'movements')
    session.setScope('booksProduct', 'p_card')
    await settle()

    await user.click(within(block('Gate panel p_scheme')).getByRole('button', { name: 'Books / Ledgers' }))
    await settle()
    const state = session.getState()
    expect(state.ui.section).toBe('books')
    expect(state.ui.subtab.books).toBe('ledgers')
    expect(state.ui.scope.booksProduct).toBe('p_scheme')
    expect((within(main()).getByRole('combobox', { name: 'Product' }) as HTMLSelectElement).value).toBe('p_scheme')
    // Only that product's ledgers are listed.
    expect(main().textContent).toContain('fee_receivable')
    expect(main().textContent).not.toContain('fee_payable')
    session.stop()
  })

  it('opens Accounts / Balances scoped to the selected product', async () => {
    const { session, user } = await openPanel()
    session.setSubtab('accounts', 'movements')
    session.setScope('accountsProduct', 'p_card')
    session.setScope('accountsPop', 'pop_a')
    await settle()

    await user.click(within(block('Gate panel p_scheme')).getByRole('button', { name: 'Accounts / Balances' }))
    await settle()
    const state = session.getState()
    expect(state.ui.section).toBe('accounts')
    expect(state.ui.subtab.accounts).toBe('balances')
    expect(state.ui.scope.accountsProduct).toBe('p_scheme')
    expect(state.ui.scope.accountsPop).toBeUndefined()
    expect((within(main()).getByRole('combobox', { name: 'Product' }) as HTMLSelectElement).value).toBe('p_scheme')
    expect(main().textContent).toContain('scheme_vault')
    expect(main().textContent).not.toContain('customer_funds')
    session.stop()
  })

  it('keeps the jumps available while no stream is live', async () => {
    const { session, user } = await openPanel()
    session.exit()
    await settle()
    expectBlocked(...gateButtons())
    await user.click(within(block('Gate panel p_scheme')).getByRole('button', { name: 'Books / Ledgers' }))
    await settle()
    expect(session.getState().ui.section).toBe('books')
    expect(session.getState().ui.scope.booksProduct).toBe('p_scheme')
    session.stop()
  })
})

describe('World: Open in Flows (handoff 103 criterion 8)', () => {
  beforeEach(() => MockEventSource.reset())

  // Spec 60 §Open in Flows: the action switches to Flows, sets the focus to
  // the named node and fits the view. It is offered for the selected vendor,
  // the selected product, `MAL` when `MAL` is selected, and the selected Pop.

  /**
   * What the session held each time it arrived on Flows. The canvas answers
   * a pending fit once it has measured itself, so `fitPending` is read when
   * the session announces the move, before the section renders.
   */
  function watchFlows(session: Session) {
    const arrivals: { focus: FlowNodeRef | null; fitPending: boolean }[] = []
    let was = session.getState().ui.section
    session.subscribe(() => {
      const state = session.getState()
      if (state.ui.section === 'flows' && was !== 'flows') arrivals.push({ focus: state.flows.focus, fitPending: state.flows.fitPending })
      was = state.ui.section
    })
    return arrivals
  }

  const flowsTab = () => screen.getByRole('tab', { name: /Flows$/ })

  function expectOnFlows(session: Session, arrivals: ReturnType<typeof watchFlows>, node: FlowNodeRef) {
    expect(arrivals).toEqual([{ focus: node, fitPending: true }])
    expect(session.getState().ui.section).toBe('flows')
    expect(session.getState().flows.focus).toEqual(node)
    expect(flowsTab()).toHaveAttribute('aria-selected', 'true')
    expect(session.getState().linkNotice).toBeNull()
    expect(screen.queryByRole('status', { name: 'Link notice' })).toBeNull()
  }

  /** Tab forward until `target` has focus; fails when the page has no such stop. */
  async function tabTo(user: User, target: HTMLElement) {
    for (let i = 0; i < 80 && document.activeElement !== target; i++) await user.tab()
    expect(target).toHaveFocus()
  }

  interface Place {
    name: string
    node: FlowNodeRef
    /** Brings the page to the place and returns its `Open in Flows` action. */
    reach: (user: User) => Promise<HTMLElement>
  }

  const places: Place[] = [
    {
      name: 'the selected vendor',
      node: { kind: 'vendor', id: 'v_scheme' },
      reach: async (user) => {
        await openTab(user, 'Agents')
        await user.selectOptions(select('Agent'), 'v_scheme')
        await settle()
        return within(block('Vendor v_scheme')).getByRole('button', { name: flowName('v_scheme (vendor)') })
      },
    },
    {
      name: 'the selected product',
      node: { kind: 'product', id: 'p_card_b' },
      reach: async (user) => {
        await openTab(user, 'Agents')
        await pick(user, CARD_B)
        return within(block('Gate panel p_card_b')).getByRole('button', { name: flowName('p_card_b') })
      },
    },
    {
      name: 'MAL when MAL is selected',
      node: { kind: 'mal', id: 'MAL_X' },
      reach: async (user) => {
        await openTab(user, 'Agents')
        await user.selectOptions(select('Agent'), 'MAL_X')
        await settle()
        return within(block(MAL_ROW)).getByRole('button', { name: flowName('MAL_X (MAL)') })
      },
    },
    {
      name: 'the selected Pop',
      node: { kind: 'pop', id: 'pop_b' },
      reach: async (user) => {
        await openTab(user, 'Pops')
        await user.selectOptions(select('Pop'), 'pop_b')
        await settle()
        return within(block('Pop pop_b')).getByRole('button', { name: flowName('pop_b (Pop)') })
      },
    },
  ]

  for (const place of places) {
    it(`opens Flows on ${place.name}, by click`, async () => {
      const { server, session, user } = await mountApp(twoProducts())
      const action = await place.reach(user)
      expect(action.tagName).toBe('BUTTON')
      expect(action).toHaveAttribute('type', 'button')
      expect(action).toHaveTextContent(new RegExp(`^${OPEN_IN_FLOWS}$`))
      const world = session.getState().ui
      const arrivals = watchFlows(session)

      await user.click(action)
      await settle()
      expectOnFlows(session, arrivals, place.node)
      // Client state only: the World selection stays, and nothing is sent.
      expect(session.getState().ui.scope).toEqual(world.scope)
      expect(session.getState().ui.subtab).toEqual(world.subtab)
      expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
      session.stop()
    })

    it(`opens Flows on ${place.name}, by Tab and Enter`, async () => {
      const { session, user } = await mountApp(twoProducts())
      const action = await place.reach(user)
      const arrivals = watchFlows(session)
      // From the top of the page, forward: the action is a tab stop.
      ;(document.activeElement as HTMLElement | null)?.blur()
      await tabTo(user, action)
      await user.keyboard('{Enter}')
      await settle()
      expectOnFlows(session, arrivals, place.node)
      session.stop()
    })
  }

  it('offers the vendor, then the product once one is selected, each on its own block', async () => {
    const { session, user } = await mountApp(twoProducts())
    await openTab(user, 'Agents')
    const names = () => flowLinks(panel('Agents')).map((el) => el.getAttribute('aria-label'))
    expect(names()).toEqual([flowName('v_issuer (vendor)')])

    await pick(user, CARD)
    expect(names()).toEqual([flowName('v_issuer (vendor)'), flowName('p_card')])
    // The product's action is the last of the row of jumps, a button like them.
    const jumps = within(block('Gate panel p_card')).getByRole('group', { name: 'Open this product in' })
    expect(within(jumps).getAllByRole('button').map((b) => b.textContent)).toEqual([...JUMP_BUTTONS, OPEN_IN_FLOWS])
    // The vendor's is in the vendor block, and no product block holds one.
    expect(flowLinks(block('Vendor v_issuer'))).toHaveLength(1)
    expect(flowLinks(block('Product p_card'))).toHaveLength(0)
    expect(flowLinks(block('Product p_card_b'))).toHaveLength(0)

    await pick(user, CARD_B)
    expect(names()).toEqual([flowName('v_issuer (vendor)'), flowName('p_card_b')])
    session.stop()
  })

  it('leaves the three jumps and the id links as they were', async () => {
    const { session, user } = await mountApp(twoProducts())
    await openTab(user, 'Agents')
    await pick(user, CARD)
    const arrivals = watchFlows(session)

    // The vendor id beside the vendor's action still opens its World view.
    await user.click(link(block('Vendor v_issuer'), 'v_issuer'))
    await settle()
    expect(session.getState().ui).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'v_issuer' } })

    // A jump beside the product's action still opens its own view.
    await pick(user, CARD)
    await user.click(within(block('Gate panel p_card')).getByRole('button', { name: 'Books / Ledgers' }))
    await settle()
    expect(session.getState().ui.section).toBe('books')
    expect(session.getState().ui.scope.booksProduct).toBe('p_card')
    expect(arrivals).toEqual([])
    expect(session.getState().flows.focus).toBeNull()
    session.stop()
  })

  it('opens the Pop from its id on Pops as before, with the action beside the fields', async () => {
    const { session, user } = await mountApp(twoProducts())
    await openTab(user, 'Pops')
    const head = block('Pop pop_a')
    expect(flowLinks(head).map((el) => el.getAttribute('aria-label'))).toEqual([flowName('pop_a (Pop)')])
    // One action for the Pop: the instrument links offer none.
    expect(flowLinks(panel('Pops'))).toHaveLength(1)
    const arrivals = watchFlows(session)
    await user.click(link(head, 'pop_a'))
    await settle()
    expect(session.getState().ui).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })
    expect(arrivals).toEqual([])
    session.stop()
  })

  it('keeps the hop count the operator set in Flows', async () => {
    const { session, user } = await mountApp(twoProducts())
    session.setFlowHops(3)
    await openTab(user, 'Pops')
    const arrivals = watchFlows(session)
    await user.click(within(block('Pop pop_a')).getByRole('button', { name: flowName('pop_a (Pop)') }))
    await settle()
    expectOnFlows(session, arrivals, { kind: 'pop', id: 'pop_a' })
    expect(session.getState().flows.hops).toBe(3)
    session.stop()
  })

  it('stays available while no stream is live: the action is navigation, not a command', async () => {
    const { server, session, user } = await mountApp(twoProducts())
    await openTab(user, 'Agents')
    await pick(user, CARD)
    session.exit()
    await settle()
    expectBlocked(...gateButtons())
    const action = within(block('Gate panel p_card')).getByRole('button', { name: flowName('p_card') })
    expect(action).not.toHaveAttribute('aria-disabled')
    expect(action).toBeEnabled()
    const arrivals = watchFlows(session)
    await user.click(action)
    await settle()
    expectOnFlows(session, arrivals, { kind: 'product', id: 'p_card' })
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    session.stop()
  })

  it('opens the Pop when the selected product carries a Pop id', async () => {
    // A product id that is a Pop is that Pop on the diagram (spec 60 §Layers).
    const snapshot = twoProducts()
    snapshot.vendors!.v_issuer.products!.pop_b = { product_id: 'pop_b', product_label: 'Same Id', product_class: 'GenericProduct' }
    const { session, user } = await mountApp(snapshot)
    await openTab(user, 'Agents')
    await pick(user, 'Same Id (pop_b)')
    const arrivals = watchFlows(session)
    await user.click(within(block('Gate panel pop_b')).getByRole('button', { name: flowName('pop_b') }))
    await settle()
    expectOnFlows(session, arrivals, { kind: 'pop', id: 'pop_b' })
    session.stop()
  })

  it('names no id of its own: the actions follow the snapshot', async () => {
    const snapshot = makeSnapshot()
    snapshot.vendors = {
      other_vendor: {
        vendor_id: 'other_vendor',
        vendor_label: 'Other',
        operational: true,
        products: { other_product: { product_id: 'other_product', product_label: 'Other Product' } },
      },
    }
    snapshot.pops = { other_pop: { pop_id: 'other_pop', pop_label: 'Other Pop', pop_count: 1 } }
    snapshot.mal = { mal_id: 'OTHER_MAL', mal_label: 'Elsewhere' }
    snapshot.containers = []
    snapshot.ledgers = []
    const { session, user } = await mountApp(snapshot)
    await openTab(user, 'Agents')
    await pick(user, 'Other Product (other_product)')
    expect(flowLinks(panel('Agents')).map((el) => el.getAttribute('aria-label'))).toEqual([
      flowName('other_vendor (vendor)'),
      flowName('other_product'),
    ])
    await user.selectOptions(select('Agent'), 'OTHER_MAL')
    await settle()
    expect(flowLinks(panel('Agents')).map((el) => el.getAttribute('aria-label'))).toEqual([flowName('OTHER_MAL (MAL)')])
    const arrivals = watchFlows(session)
    await user.click(flowLinks(panel('Agents'))[0])
    await settle()
    expectOnFlows(session, arrivals, { kind: 'mal', id: 'OTHER_MAL' })
    session.stop()
  })
})
