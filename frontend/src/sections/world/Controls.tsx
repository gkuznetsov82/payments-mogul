import { ScopeSelect } from '../../components/ScopeSelect'
import { SCOPE_NONE, counterpartyOptions, productTargets } from '../../scope'
import type { Option } from '../../scope'
import { useSession, useSessionState } from '../../session/context'
import { commandsEnabled } from '../../session/session'
import type { GateCommand } from '../../session/session'
import { Block, DisabledCounterpartiesField, Field, Fields, FlagField, NoSnapshot, Note } from './fields'
import { useScope } from '../../useScope'

const GATE_COMMANDS: readonly { type: GateCommand; label: string }[] = [
  { type: 'OpenOnboarding', label: 'Open Onboarding' },
  { type: 'CloseOnboarding', label: 'Close Onboarding' },
  { type: 'OpenTransacting', label: 'Open Transacting' },
  { type: 'CloseTransacting', label: 'Close Transacting' },
]

const COUNTERPARTY_COMMANDS: readonly { type: GateCommand; label: string }[] = [
  { type: 'DisableTx', label: 'Disable Tx' },
  { type: 'EnableTx', label: 'Enable Tx' },
]

/**
 * World / Controls (spec 60 §Scope selectors, World / Controls; spec 51
 * §Agent controls). Every gate command names an explicit target: both
 * selectors start on "nothing selected" and no product or party is a default.
 * `DisableTx` / `EnableTx` also need one counterparty, a vendor or a Pop;
 * `MAL` is never offered. A command only changes control state, at a tick
 * boundary.
 */
export function Controls() {
  const session = useSession()
  const state = useSessionState()
  const snap = state.snapshot

  const targets = productTargets(snap)
  const targetOptions: Option[] = [
    { value: SCOPE_NONE, label: '(select a target)' },
    ...targets.map((t) => ({ value: t.key, label: `${t.label} (${t.vendorId}/${t.productId})` })),
  ]
  const partyOptions: Option[] = [{ value: SCOPE_NONE, label: '(select a counterparty)' }, ...counterpartyOptions(snap)]
  const [targetKey, setTargetKey] = useScope('controlTarget', targetOptions, SCOPE_NONE)
  const [party, setParty] = useScope('controlCounterparty', partyOptions, SCOPE_NONE)

  if (!snap) return <NoSnapshot />
  const target = targets.find((t) => t.key === targetKey) ?? null
  const counterpartyId = party === SCOPE_NONE ? null : party
  // Spec 60 §Web client, Shell: gate commands are disabled while no stream is live.
  const live = commandsEnabled(state)

  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <ScopeSelect
          label="Creditor product / target"
          value={targetKey}
          options={targetOptions}
          onChange={setTargetKey}
        />
        <ScopeSelect label="Counterparty" value={party} options={partyOptions} onChange={setParty} />
      </div>

      <div role="group" aria-label="Gate commands" className="flex flex-wrap gap-2">
        {GATE_COMMANDS.map((command) => (
          <button
            key={command.type}
            type="button"
            className="btn"
            disabled={!live || target === null}
            onClick={() => {
              if (target) void session.command(command.type, target.vendorId, target.productId)
            }}
          >
            {command.label}
          </button>
        ))}
      </div>

      <div role="group" aria-label="Counterparty gate commands" className="flex flex-wrap gap-2">
        {COUNTERPARTY_COMMANDS.map((command) => (
          <button
            key={command.type}
            type="button"
            className="btn"
            disabled={!live || target === null || counterpartyId === null}
            onClick={() => {
              if (target && counterpartyId !== null) {
                void session.command(command.type, target.vendorId, target.productId, counterpartyId)
              }
            }}
          >
            {command.label}
          </button>
        ))}
      </div>

      {!live && <Note>No live stream: gate commands are disabled. Reconnect first.</Note>}
      <Note>
        Commands apply at a tick boundary. Gate commands need a target; Disable Tx and Enable Tx need a creditor
        product and a counterparty.
      </Note>

      {state.lastAck && (
        <p role="status" aria-label="Last command acknowledgement" className="m-0">
          {state.lastAck}
        </p>
      )}

      {target === null ? (
        <Note>No target selected.</Note>
      ) : (
        <Block title="Selected target">
          <Fields>
            <Field label="vendor">{target.vendorId}</Field>
            <Field label="product">{target.productId}</Field>
            <FlagField label="onboarding" record={target.product} field="accepting_onboard" on="open" off="closed" />
            <FlagField label="transacting" record={target.product} field="accepting_transact" on="open" off="closed" />
            <DisabledCounterpartiesField record={target.product} />
          </Fields>
        </Block>
      )}
    </>
  )
}
