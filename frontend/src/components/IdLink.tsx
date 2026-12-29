import type { ReactNode } from 'react'
import type { LinkKind } from '../filters'
import { useSession } from '../session/context'

interface Props {
  /** The id the link resolves, from the snapshot or an event payload. */
  id: string
  kind: LinkKind
  /** Link text; the literal id when omitted. */
  children?: ReactNode
}

/**
 * An in-app link (spec 60 §In-app links): navigation inside the page, never a
 * new browser page. The text is the literal id. It is a button, so Tab reaches
 * it and Enter activates it. An id the snapshot does not carry leaves the
 * operator where they are; the session says so.
 */
export function IdLink({ id, kind, children }: Props) {
  const session = useSession()
  const open = () => {
    if (kind === 'party') session.openParty(id)
    else if (kind === 'product') session.openProduct(id)
    else if (kind === 'invoice') void session.openInvoice(id)
    else session.openId(id)
  }
  return (
    <button type="button" className="link" data-link-kind={kind} onClick={open}>
      {children ?? id}
    </button>
  )
}
