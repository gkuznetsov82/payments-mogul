// Handoff 96 criterion 8, the shared link (spec 60 §Container kinds: "A link
// inside the row does not also fire the Movements link"). A Balances row is
// itself a link, so an in-app link shown inside it keeps its own click: the
// row's handler does not run. The rest of the row still does.
//
// The ids below are fixture data of an invented world.

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { SessionContext } from '../session/context'
import type { Session } from '../session/session'
import { MockEventSource, connect, createServer, makeSnapshot } from '../test/harness'
import { IdLink } from './IdLink'
import type { IdLinkKind } from './IdLink'

function inSession(session: Session, node: ReactNode) {
  return render(<SessionContext.Provider value={session}>{node}</SessionContext.Provider>)
}

const ui = (session: Session) => session.getState().ui

/** A row that is clickable as a whole, with links inside it. */
function Row({ onRow, children }: { onRow: () => void; children: ReactNode }) {
  return (
    <ul>
      <li data-testid="row" onClick={onRow}>
        <span data-testid="plain">plain text of the row</span> {children}
      </li>
    </ul>
  )
}

describe('IdLink inside a row that is itself a link (spec 60 §Container kinds)', () => {
  beforeEach(() => MockEventSource.reset())

  const kinds: [IdLinkKind, string, (session: Session) => void][] = [
    ['party', 'pop_a', (s) => expect(ui(s)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })],
    [
      'product',
      'p_scheme',
      (s) => expect(ui(s)).toMatchObject({ section: 'world', scope: { worldAgent: 'v_scheme', worldProduct: 'p_scheme' } }),
    ],
    // A holder id resolves as a party or as a product.
    ['any', 'p_card', (s) => expect(ui(s)).toMatchObject({ section: 'world', scope: { worldAgent: 'v_issuer', worldProduct: 'p_card' } })],
    ['any', 'pop_a', (s) => expect(ui(s)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })],
    ['invoice', 'inv_fee_1', (s) => expect(ui(s)).toMatchObject({ section: 'obligations', selected: { obligation: 'inv_fee_1' } })],
    // The holder of a Balances row: a Pop, or a product.
    ['holder', 'pop_a', (s) => expect(ui(s)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })],
    ['holder', 'p_card', (s) => expect(ui(s)).toMatchObject({ section: 'world', scope: { worldAgent: 'v_issuer', worldProduct: 'p_card' } })],
  ]

  for (const [kind, id, arrived] of kinds) {
    it(`a click on a ${kind} link (${id}) navigates and does not reach the row`, async () => {
      const user = userEvent.setup()
      const { session } = await connect(createServer())
      session.setSection('accounts')
      const onRow = vi.fn()
      inSession(
        session,
        <Row onRow={onRow}>
          <IdLink id={id} kind={kind} />
        </Row>,
      )
      await user.click(screen.getByRole('button', { name: id }))
      arrived(session)
      expect(onRow).not.toHaveBeenCalled()
      session.stop()
    })
  }

  it('Enter and Space on the link do not reach the row either', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('accounts')
    const onRow = vi.fn()
    inSession(
      session,
      <Row onRow={onRow}>
        <IdLink id="v_scheme" kind="party" />
        <IdLink id="pop_a" kind="party" />
      </Row>,
    )
    await user.tab()
    expect(screen.getByRole('button', { name: 'v_scheme' })).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'v_scheme' } })

    await user.tab()
    expect(screen.getByRole('button', { name: 'pop_a' })).toHaveFocus()
    await user.keyboard(' ')
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'pops' }, scope: { worldPop: 'pop_a' } })
    expect(onRow).not.toHaveBeenCalled()
    session.stop()
  })

  it('a link that leads nowhere says so and still does not reach the row', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('accounts')
    const before = ui(session)
    const onRow = vi.fn()
    inSession(
      session,
      <Row onRow={onRow}>
        <IdLink id="v_gone" kind="party" />
      </Row>,
    )
    await user.click(screen.getByRole('button', { name: 'v_gone' }))
    expect(ui(session)).toEqual(before)
    expect(session.getState().linkNotice).toContain('v_gone')
    expect(onRow).not.toHaveBeenCalled()
    session.stop()
  })

  it('a click on the row outside the link still fires the row, and only the row', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('accounts')
    const before = ui(session)
    const onRow = vi.fn()
    inSession(
      session,
      <Row onRow={onRow}>
        <IdLink id="pop_a" kind="party" />
      </Row>,
    )
    await user.click(screen.getByTestId('plain'))
    expect(onRow).toHaveBeenCalledTimes(1)
    await user.click(screen.getByTestId('row'))
    expect(onRow).toHaveBeenCalledTimes(2)
    // The link did not fire: the operator is where they were.
    expect(ui(session)).toEqual(before)
    session.stop()
  })

  it('a link with a line label keeps the click as well', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    const onRow = vi.fn()
    inSession(
      session,
      <Row onRow={onRow}>
        <IdLink id="v_issuer" kind="party">
          Issuer One (v_issuer)
        </IdLink>
      </Row>,
    )
    await user.click(screen.getByRole('button', { name: 'Issuer One (v_issuer)' }))
    expect(ui(session).scope.worldAgent).toBe('v_issuer')
    expect(onRow).not.toHaveBeenCalled()
    session.stop()
  })

  it('a holder link opens the product when a vendor carries the same id; a detail-pane holder link opens that vendor', async () => {
    const user = userEvent.setup()
    const snapshot = makeSnapshot()
    snapshot.vendors = {
      ...snapshot.vendors,
      twin: { vendor_id: 'twin', vendor_label: 'Twin', operational: true, products: {} },
      v_host: { vendor_id: 'v_host', products: { twin: { product_id: 'twin' } } },
    }
    const { session } = await connect(createServer({ snapshot }))
    session.setSection('accounts')
    const onRow = vi.fn()
    inSession(
      session,
      <Row onRow={onRow}>
        <IdLink id="twin" kind="holder" />
        <IdLink id="twin" kind="any">
          twin in a detail pane
        </IdLink>
      </Row>,
    )
    const holder = screen.getByRole('button', { name: 'twin' })
    expect(holder).toHaveAttribute('data-link-kind', 'holder')
    await user.click(holder)
    expect(ui(session).scope).toEqual({ worldAgent: 'v_host', worldProduct: 'twin' })
    await user.click(screen.getByRole('button', { name: 'twin in a detail pane' }))
    expect(ui(session).scope).toEqual({ worldAgent: 'twin' })
    expect(onRow).not.toHaveBeenCalled()
    session.stop()
  })

  it('outside any row it is the link it was: one button, one navigation per click', async () => {
    const user = userEvent.setup()
    const { session } = await connect(createServer())
    session.setSection('logs')
    let notified = 0
    const unsubscribe = session.subscribe(() => (notified += 1))
    inSession(session, <IdLink id="v_scheme" kind="party" />)
    await user.click(screen.getByRole('button', { name: 'v_scheme' }))
    expect(notified).toBe(1)
    expect(ui(session)).toMatchObject({ section: 'world', subtab: { world: 'agents' }, scope: { worldAgent: 'v_scheme' } })
    expect(session.consumeFocus('world-agents')).toBe(true)
    unsubscribe()
    session.stop()
  })
})
