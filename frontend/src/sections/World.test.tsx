// World section (handoff 93 criterion 7; criteria 14–18 as they apply).
// The ids below are fixture data of an invented world (src/test/harness.ts).

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it } from 'vitest'
import { SCOPE_NONE } from '../scope'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot, newSession, settle } from '../test/harness'
import type { Snapshot } from '../types'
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

async function openTab(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(screen.getByRole('tab', { name }))
  await settle()
}

const money = (amount: string) => ({ amount, currency: 'USD' })

/** Manual reconnect on the mocked server: the attempt reads the snapshot and
 *  opens a new stream, which the test accepts. */
async function reconnect(session: Session) {
  session.reconnect()
  await settle()
  MockEventSource.last.open()
  await settle()
}

const GATE_BUTTONS = [
  'Open Onboarding',
  'Close Onboarding',
  'Open Transacting',
  'Close Transacting',
  'Disable Tx',
  'Enable Tx',
]
const NO_STREAM_NOTE = /No live stream: gate commands are disabled/

/** Accessible name of the MAL block. It names no id: the heading carries the
 *  world's own label and id (spec 60: no id is written into the client). */
const MAL_ROW = 'Market At Large row'

describe('World sub-tabs', () => {
  beforeEach(() => MockEventSource.reset())

  it('has Summary, Agents, Pops and Controls in order and shows only the active one', async () => {
    const { session, user } = await mount()
    const tabs = within(screen.getByRole('tablist', { name: 'World sub-tabs' })).getAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual(['Summary', 'Agents', 'Pops', 'Controls'])
    expect(tabs.every((t) => t.tagName === 'BUTTON')).toBe(true)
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
    for (const name of ['Summary', 'Agents', 'Pops', 'Controls']) {
      await openTab(user, name)
      expect(screen.getByText('No snapshot has been received.')).toBeInTheDocument()
    }
    session.stop()
  })

  it('reaches the sub-tab bar, selectors and gate buttons with the keyboard', async () => {
    const { session, user } = await mount()
    await user.tab()
    expect(screen.getByRole('tab', { name: 'Summary' })).toHaveFocus()
    await user.tab()
    await user.tab()
    await user.tab()
    expect(screen.getByRole('tab', { name: 'Controls' })).toHaveFocus()
    await user.keyboard('{Enter}')
    await settle()

    // The panel itself takes focus so a tall sub-tab can be scrolled by keys.
    await user.tab()
    expect(screen.getByRole('tabpanel', { name: 'World Controls' })).toHaveFocus()
    await user.tab()
    expect(select('Creditor product / target')).toHaveFocus()
    await user.selectOptions(select('Creditor product / target'), 'Issuer One / Card One (v_issuer/p_card)')
    await user.tab()
    expect(select('Counterparty')).toHaveFocus()
    await user.selectOptions(select('Counterparty'), 'pop · Pop A (pop_a)')
    await settle()
    for (const name of [
      'Open Onboarding',
      'Close Onboarding',
      'Open Transacting',
      'Close Transacting',
      'Disable Tx',
      'Enable Tx',
    ]) {
      await user.tab()
      expect(screen.getByRole('button', { name })).toHaveFocus()
    }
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
    // No gates and no drill-down: the row carries no control.
    expect(within(mal).queryByRole('button')).toBeNull()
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

describe('World / Controls', () => {
  beforeEach(() => MockEventSource.reset())

  it('starts with no target and no counterparty, and MAL is not a counterparty', async () => {
    const { session, user } = await mount()
    await openTab(user, 'Controls')
    const target = select('Creditor product / target')
    const party = select('Counterparty')
    expect(target.value).toBe(SCOPE_NONE)
    expect(party.value).toBe(SCOPE_NONE)
    expect(target.options[0].textContent).toBe('(select a target)')
    expect(party.options[0].textContent).toBe('(select a counterparty)')
    expect(optionValues(target).slice(1)).toEqual(['v_issuer::p_card', 'v_scheme::p_scheme'])
    // Vendors and Pops of the snapshot; never MAL.
    expect(optionValues(party).slice(1)).toEqual(['v_issuer', 'v_scheme', 'pop_a'])
    expect(optionValues(party)).not.toContain('MAL_X')

    for (const name of [
      'Open Onboarding',
      'Close Onboarding',
      'Open Transacting',
      'Close Transacting',
      'Disable Tx',
      'Enable Tx',
    ]) {
      expect(screen.getByRole('button', { name })).toBeDisabled()
    }
    expect(screen.getByText(/apply at a tick boundary/)).toBeInTheDocument()
    expect(screen.getByText('No target selected.')).toBeInTheDocument()
    session.stop()
  })

  it('keeps Disable Tx and Enable Tx disabled until both selectors are set', async () => {
    const { session, user } = await mount()
    await openTab(user, 'Controls')

    // A counterparty alone enables nothing.
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()
    for (const name of ['Open Onboarding', 'Close Transacting', 'Disable Tx', 'Enable Tx']) {
      expect(screen.getByRole('button', { name })).toBeDisabled()
    }

    // A target alone enables the four gate commands only.
    await user.selectOptions(select('Counterparty'), SCOPE_NONE)
    await user.selectOptions(select('Creditor product / target'), 'v_issuer::p_card')
    await settle()
    for (const name of ['Open Onboarding', 'Close Onboarding', 'Open Transacting', 'Close Transacting']) {
      expect(screen.getByRole('button', { name })).toBeEnabled()
    }
    expect(screen.getByRole('button', { name: 'Disable Tx' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Enable Tx' })).toBeDisabled()

    await user.selectOptions(select('Counterparty'), 'v_scheme')
    await settle()
    expect(screen.getByRole('button', { name: 'Disable Tx' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Enable Tx' })).toBeEnabled()
    session.stop()
  })

  it('posts each of the six commands to POST /command with an explicit target', async () => {
    const { session, server, user } = await mount()
    await openTab(user, 'Controls')
    await user.selectOptions(select('Creditor product / target'), 'v_issuer::p_card')
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()

    // The selected target's gates come from the snapshot.
    const target = block('Selected target')
    expect(field(target, 'vendor')).toBe('v_issuer')
    expect(field(target, 'product')).toBe('p_card')
    expect(field(target, 'onboarding')).toBe('open')
    expect(field(target, 'transacting')).toBe('closed')
    expect(field(target, 'tx disabled for')).toBe('pop_a')
    expect(screen.queryByRole('status', { name: 'Last command acknowledgement' })).toBeNull()

    const gates: [string, string][] = [
      ['Open Onboarding', 'OpenOnboarding'],
      ['Close Onboarding', 'CloseOnboarding'],
      ['Open Transacting', 'OpenTransacting'],
      ['Close Transacting', 'CloseTransacting'],
    ]
    for (const [name, type] of gates) {
      await user.click(screen.getByRole('button', { name }))
      await settle()
      const calls = server.callsTo('POST', '/command')
      const body = calls[calls.length - 1].body ?? {}
      expect(Object.keys(body).sort()).toEqual(['command_id', 'command_type', 'product_id', 'vendor_id'])
      expect(body).toMatchObject({ command_type: type, vendor_id: 'v_issuer', product_id: 'p_card' })
      expect(typeof body.command_id).toBe('string')
      expect(screen.getByRole('status', { name: 'Last command acknowledgement' })).toHaveTextContent(`${type}: OK T6`)
    }

    const partyGates: [string, string][] = [
      ['Disable Tx', 'DisableTx'],
      ['Enable Tx', 'EnableTx'],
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
    session.stop()
  })

  it('disables the six gate commands while no stream is live and sends nothing, until Reconnect', async () => {
    // Spec 60 §Web client, Shell; spec 12 §Web client (handoff 93 review
    // follow-up 1): gate commands are disabled after Exit.
    const { session, server, user } = await mount()
    await openTab(user, 'Controls')
    await user.selectOptions(select('Creditor product / target'), 'v_issuer::p_card')
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()
    for (const name of GATE_BUTTONS) expect(screen.getByRole('button', { name })).toBeEnabled()
    expect(screen.queryByText(NO_STREAM_NOTE)).toBeNull()

    session.exit()
    await settle()
    expect(session.getState().conn).toBe('exited')
    for (const name of GATE_BUTTONS) expect(screen.getByRole('button', { name })).toBeDisabled()
    // The reason is on the page, beside the buttons.
    expect(screen.getByText(NO_STREAM_NOTE)).toBeInTheDocument()
    for (const name of GATE_BUTTONS) await user.click(screen.getByRole('button', { name }))
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(0)
    expect(server.calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
    expect(screen.queryByRole('status', { name: 'Last command acknowledgement' })).toBeNull()

    // The selectors are client-local: they stay usable and keep their values.
    const target = select('Creditor product / target')
    const party = select('Counterparty')
    expect(target).toBeEnabled()
    expect(party).toBeEnabled()
    expect(target.value).toBe('v_issuer::p_card')
    expect(party.value).toBe('pop_a')
    expect(field(block('Selected target'), 'product')).toBe('p_card')
    await user.selectOptions(target, 'v_scheme::p_scheme')
    await user.selectOptions(party, 'v_issuer')
    await settle()
    expect(select('Creditor product / target').value).toBe('v_scheme::p_scheme')
    expect(select('Counterparty').value).toBe('v_issuer')
    expect(field(block('Selected target'), 'product')).toBe('p_scheme')
    // A complete selection still enables nothing without a stream.
    for (const name of GATE_BUTTONS) expect(screen.getByRole('button', { name })).toBeDisabled()

    await reconnect(session)
    expect(session.getState().conn).toBe('live')
    expect(screen.queryByText(NO_STREAM_NOTE)).toBeNull()
    for (const name of GATE_BUTTONS) expect(screen.getByRole('button', { name })).toBeEnabled()
    // The selection made without a stream is the one the command names.
    await user.click(screen.getByRole('button', { name: 'Disable Tx' }))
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
    await openTab(user, 'Controls')
    await user.selectOptions(select('Creditor product / target'), 'v_issuer::p_card')
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await settle()
    for (const name of GATE_BUTTONS) expect(screen.getByRole('button', { name })).toBeEnabled()

    // The stream is lost: the client waits for its next automatic attempt.
    es.fail()
    await settle()
    expect(session.getState().conn).toBe('waiting')
    for (const name of GATE_BUTTONS) expect(screen.getByRole('button', { name })).toBeDisabled()
    expect(screen.getByText(NO_STREAM_NOTE)).toBeInTheDocument()

    // The attempt has read the snapshot but its stream is not open yet.
    session.reconnect()
    await settle()
    expect(session.getState().conn).toBe('connecting')
    for (const name of GATE_BUTTONS) expect(screen.getByRole('button', { name })).toBeDisabled()
    for (const name of GATE_BUTTONS) await user.click(screen.getByRole('button', { name }))
    await settle()
    expect(server.callsTo('POST', '/command')).toHaveLength(0)

    MockEventSource.last.open()
    await settle()
    expect(session.getState().conn).toBe('live')
    for (const name of GATE_BUTTONS) expect(screen.getByRole('button', { name })).toBeEnabled()
    session.stop()
  })

  it('shows a rejected command acknowledgement', async () => {
    const { session, server, user } = await mount()
    server.handlers['POST /command'] = (call) => ({
      body: { command_id: call.body?.command_id, accepted: false, target_tick: null, rejection_reason: 'unknown_counterparty' },
    })
    await openTab(user, 'Controls')
    await user.selectOptions(select('Creditor product / target'), 'v_scheme::p_scheme')
    await user.selectOptions(select('Counterparty'), 'v_issuer')
    await user.click(screen.getByRole('button', { name: 'Disable Tx' }))
    await settle()
    expect(screen.getByRole('status', { name: 'Last command acknowledgement' })).toHaveTextContent(
      'DisableTx: REJECTED T- (unknown_counterparty)',
    )
    session.stop()
  })
})

describe('World selectors follow the snapshot', () => {
  beforeEach(() => MockEventSource.reset())

  it('moves a selector to its default when its value leaves the snapshot', async () => {
    const { session, es, user } = await mount()
    await openTab(user, 'Agents')
    await user.selectOptions(select('Agent'), 'v_scheme')
    await openTab(user, 'Controls')
    await user.selectOptions(select('Creditor product / target'), 'v_scheme::p_scheme')
    await user.selectOptions(select('Counterparty'), 'v_scheme')
    await settle()
    expect(screen.getByRole('button', { name: 'Disable Tx' })).toBeEnabled()

    // The next snapshot of the same world no longer carries that vendor.
    const without = makeSnapshot({ tick_id: 6, last_event_seq: 1 })
    delete without.vendors!.v_scheme
    es.emit({ event: 'state_snapshot', data: without, seq: 2 })
    await settle()

    expect(select('Creditor product / target').value).toBe(SCOPE_NONE)
    expect(select('Counterparty').value).toBe(SCOPE_NONE)
    expect(screen.getByRole('button', { name: 'Open Onboarding' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Disable Tx' })).toBeDisabled()
    expect(screen.getByText('No target selected.')).toBeInTheDocument()

    await openTab(user, 'Agents')
    expect(select('Agent').value).toBe('v_issuer')
    expect(block('Vendor v_issuer')).toBeInTheDocument()

    // The id coming back does not re-select it: the target stays explicit.
    es.emit({ event: 'state_snapshot', data: makeSnapshot({ tick_id: 7, last_event_seq: 2 }), seq: 3 })
    await settle()
    expect(select('Agent').value).toBe('v_issuer')
    await openTab(user, 'Controls')
    expect(optionValues(select('Creditor product / target'))).toContain('v_scheme::p_scheme')
    expect(select('Creditor product / target').value).toBe(SCOPE_NONE)
    expect(select('Counterparty').value).toBe(SCOPE_NONE)
    session.stop()
  })

  it('returns to Summary and clears the selectors and the last-tick block on a world reset', async () => {
    const { session, es, user } = await mount()
    // A tick committed in the world that is about to be replaced.
    es.emit({ event: 'tick_committed', seq: 1, data: { tick_id: 6, onboard_accepted: 12, transact_succeeded: 30 } })
    await settle()
    expect(field(block('Last committed tick'), 'tick')).toBe('6')
    expect(field(block('Last committed tick'), 'onboard accepted')).toBe('12')
    await openTab(user, 'Agents')
    await user.selectOptions(select('Agent'), 'MAL_X')
    await openTab(user, 'Controls')
    await user.selectOptions(select('Creditor product / target'), 'v_issuer::p_card')
    await user.selectOptions(select('Counterparty'), 'pop_a')
    await user.click(screen.getByRole('button', { name: 'Close Onboarding' }))
    await settle()
    expect(screen.getByRole('status', { name: 'Last command acknowledgement' })).toBeInTheDocument()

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

    await openTab(user, 'Controls')
    expect(select('Creditor product / target').value).toBe(SCOPE_NONE)
    expect(select('Counterparty').value).toBe(SCOPE_NONE)
    expect(optionValues(select('Creditor product / target'))).toEqual([SCOPE_NONE, 'v_new::p_new'])
    expect(optionValues(select('Counterparty'))).toEqual([SCOPE_NONE, 'v_new', 'pop_new'])
    expect(screen.getByRole('button', { name: 'Close Onboarding' })).toBeDisabled()
    expect(screen.queryByRole('status', { name: 'Last command acknowledgement' })).toBeNull()

    await openTab(user, 'Agents')
    expect(optionValues(select('Agent'))).toEqual(['v_new'])
    expect(select('Agent').value).toBe('v_new')
    await openTab(user, 'Pops')
    expect(select('Pop').value).toBe('pop_new')
    expect(screen.getByText('(no instrument links)')).toBeInTheDocument()
    session.stop()
  })
})
