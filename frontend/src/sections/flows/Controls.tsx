import { useState } from 'react'
import { FocusPicker } from '../../components/FocusPicker'
import { FLOW_LAYERS, FLOW_LEGEND_NOTE, GAP_MAX, GAP_MIN, HOPS_MAX, HOPS_MIN } from '../../flows'
import { fmtCount } from '../../format'
import { useSession, useSessionState } from '../../session/context'
import type { FlowLayer } from '../../types'

/** An integer from `16` through `320`, written in digits alone. */
function validGap(text: string): number | null {
  if (!/^\d+$/.test(text)) return null
  const value = Number(text)
  return value >= GAP_MIN && value <= GAP_MAX ? value : null
}

/**
 * `Node gap` or `Layer gap` (spec 60 §Spacing and layout): an integer from
 * `16` through `320`. A valid value redraws at once. What is typed on the way
 * to one (an empty box, `1`, `1600`) is kept as typed and changes nothing;
 * on Enter or on leaving the box a number outside the range takes the nearer
 * bound, and anything that is no number is put back to the gap in force.
 */
function GapInput({ which, label }: { which: 'node' | 'layer'; label: string }) {
  const session = useSession()
  const value = useSessionState().flows.gaps[which]
  // What the box shows while it differs from the gap in force; null otherwise.
  const [draft, setDraft] = useState<string | null>(null)
  const settle = () => {
    if (draft === null) return
    const typed = draft.trim() === '' ? Number.NaN : Number(draft)
    // The session keeps the value within the range; no number changes nothing.
    if (Number.isFinite(typed)) session.setFlowGap(which, typed)
    setDraft(null)
  }
  return (
    <label className="flex items-center gap-1">
      <span className="tone-muted">{label}</span>
      <input
        type="number"
        min={GAP_MIN}
        max={GAP_MAX}
        step={1}
        inputMode="numeric"
        aria-label={label}
        className="select w-20"
        value={draft ?? String(value)}
        onChange={(event) => {
          const text = event.target.value
          const gap = validGap(text)
          if (gap === null) {
            setDraft(text)
            return
          }
          setDraft(null)
          session.setFlowGap(which, gap)
        }}
        onBlur={settle}
        onKeyDown={(event) => {
          if (event.key === 'Enter') settle()
        }}
      />
    </label>
  )
}

/** The line of one layer as the diagram draws it, beside its sentence. */
const SWATCH: Record<FlowLayer, string> = {
  money: 'flow-edge flow-edge-money',
  settlement: 'flow-edge flow-edge-settlement',
  population: 'flow-edge',
  messages: 'flow-edge flow-edge-messages',
}

/**
 * The legend under the toggles (spec 60 §Layer names): what each layer
 * draws, one sentence each, and that a paid invoice and the transfers that
 * paid it are shown separately.
 */
function Legend() {
  return (
    <ul className="flow-legend tone-muted m-0 text-xs" aria-label="Legend" data-testid="flows-legend">
      {FLOW_LAYERS.map((layer) => (
        <li key={layer.id} data-legend={layer.id}>
          <svg className="flow-legend-line" width={22} height={8} aria-hidden="true">
            <path d="M 1 4 L 21 4" className={SWATCH[layer.id]} />
          </svg>
          <span className="tone-text">{layer.label}</span>: {layer.draws}
        </li>
      ))}
      <li data-legend="note">{FLOW_LEGEND_NOTE}</li>
    </ul>
  )
}

/**
 * The controls of Flows (spec 60 §Neighborhood flows and §Flows navigation,
 * layout and layer names): Focus, Hops, the layer toggles, the two gaps,
 * Reset layout and Motion, then the legend. All of it is client state: no
 * control here sends a command, so all of it works while no stream is live.
 */
export function FlowControls({ frame }: { frame: string }) {
  // `frame` says which snapshot and which tick are drawn; empty while no world is loaded.
  const session = useSession()
  const { hops, layers, dragged, motion } = useSessionState().flows
  const moved = Object.keys(dragged).length
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1" data-testid="flows-controls">
        <FocusPicker />
        <div role="group" aria-label="Hops" className="flex items-center gap-1">
          <span className="tone-muted">Hops</span>
          {/* aria-disabled, not disabled: a button that disables itself under
              the keyboard would drop focus to the page at 0 and at 8. */}
          <button
            type="button"
            className="btn"
            aria-label="Decrease hops"
            aria-disabled={hops <= HOPS_MIN}
            onClick={() => hops > HOPS_MIN && session.setFlowHops(hops - 1)}
          >
            −
          </button>
          <output className="w-6 text-center font-bold" aria-label="Hop count" data-testid="flows-hops">
            {hops}
          </output>
          <button
            type="button"
            className="btn"
            aria-label="Increase hops"
            aria-disabled={hops >= HOPS_MAX}
            onClick={() => hops < HOPS_MAX && session.setFlowHops(hops + 1)}
          >
            +
          </button>
        </div>
        <div role="group" aria-label="Layers" className="flex flex-wrap items-center gap-1">
          <span className="tone-muted">Layers</span>
          {FLOW_LAYERS.map((layer) => (
            <button
              key={layer.id}
              type="button"
              className="btn"
              aria-pressed={layers[layer.id]}
              onClick={() => session.setFlowLayer(layer.id, !layers[layer.id])}
            >
              {layer.label}
            </button>
          ))}
        </div>
        <div role="group" aria-label="Layout" className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <GapInput which="node" label="Node gap" />
          <GapInput which="layer" label="Layer gap" />
          {/* aria-disabled for the same reason as the hop buttons: after the
              press nothing is dragged, and focus must stay on the button. */}
          <button
            type="button"
            className="btn"
            aria-disabled={moved === 0}
            title={moved === 0 ? 'No node has been dragged.' : `Place ${fmtCount(moved)} dragged ${moved === 1 ? 'node' : 'nodes'} by the layout again.`}
            onClick={() => session.resetFlowLayout()}
          >
            Reset layout
          </button>
        </div>
        <button
          type="button"
          className="btn"
          aria-pressed={motion}
          title="On a newly committed tick, a mark travels along each Transfers and Payments edge."
          onClick={() => session.setFlowMotion(!motion)}
        >
          Motion
        </button>
        {frame !== '' && (
          <span className="tone-muted" data-testid="flows-frame">
            {frame}
          </span>
        )}
      </div>
      <Legend />
    </>
  )
}
