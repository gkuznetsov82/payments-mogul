import type { MouseEvent } from 'react'
import { useSession } from '../session/context'
import type { FlowNodeRef } from '../types'

/** The visible words of the action (spec 60 §Open in Flows). */
const FLOW_LINK_LABEL = 'Open in Flows'

/** How the id of an `Open in Flows` action is read. */
export type FlowLinkTarget =
  /** One node of the diagram, named by kind and id: the place knows the kind. */
  | { node: FlowNodeRef }
  /** A party id: a vendor, `MAL` or a Pop. */
  | { party: string }
  /** A product id; one that is a Pop or `MAL` is that party. */
  | { product: string }
  /** A holder or any other id: a Pop first, then a product, then a vendor or `MAL`. */
  | { any: string }

const KIND_WORD: Record<FlowNodeRef['kind'], string> = { vendor: 'vendor', product: 'product', pop: 'Pop', mal: 'MAL' }

/**
 * What the action opens, for its accessible name. Only a node is named by
 * kind: a product id may be a Pop's or `MAL`'s own id, and which it is is
 * read from the snapshot when the action is taken, so an id is named alone.
 * The id comes first and the kind after it, so the name begins with the
 * words the button shows, also when the button shows the id after its label
 * (`Open in Flows: <id>`): what is read on the button is what is spoken to
 * press it.
 */
function describe(target: FlowLinkTarget): string {
  if ('node' in target) return `${target.node.id} (${KIND_WORD[target.node.kind]})`
  if ('party' in target) return target.party
  if ('product' in target) return target.product
  return target.any
}

interface FlowLinkProps {
  /** The node to open. Null when the place has nothing to open now: the
   *  button stays where it is, `aria-disabled`, and a press does nothing, so
   *  a button that loses its target under the keyboard keeps focus. */
  target: FlowLinkTarget | null
  /** Shown after the label when one place offers two of these, so the two
   *  can be told apart by eye: `Open in Flows: <suffix>`. */
  suffix?: string
  /** `link` reads as a link in a line of text; `button` is a button among
   *  buttons (the `Open in` row of the gate panel). */
  look?: 'link' | 'button'
  /** Id of the text that says why there is nothing to open, when `target` is null. */
  describedBy?: string
  className?: string
}

/**
 * `Open in Flows` (spec 60 §Open in Flows, handoff 103): switches to Flows
 * with the named node as the focus and fits the view. An id the snapshot does
 * not carry leaves the operator where they are and says so (the session's
 * link notice). It is a button, so Tab reaches it and Enter and Space
 * activate it. The click does not reach a row the action sits in: a Balances
 * row that opens Movements does not also fire.
 */
export function FlowLink({ target, suffix, look = 'link', describedBy, className }: FlowLinkProps) {
  const session = useSession()
  const open = (event: MouseEvent) => {
    event.stopPropagation()
    if (target === null) return
    if ('node' in target) session.openInFlows(target.node)
    else if ('party' in target) session.openPartyInFlows(target.party)
    else if ('product' in target) session.openProductInFlows(target.product)
    else session.openIdInFlows(target.any)
  }
  // A blocked link reads muted, as a blocked button does.
  const base = look === 'button' ? 'btn' : target === null ? 'link tone-muted cursor-not-allowed' : 'link'
  return (
    <button
      type="button"
      className={className ? `${base} ${className}` : base}
      data-flow-link=""
      aria-label={target === null ? FLOW_LINK_LABEL : `${FLOW_LINK_LABEL}: ${describe(target)}`}
      aria-disabled={target === null || undefined}
      aria-describedby={describedBy}
      onClick={open}
    >
      {suffix ? `${FLOW_LINK_LABEL}: ${suffix}` : FLOW_LINK_LABEL}
    </button>
  )
}
