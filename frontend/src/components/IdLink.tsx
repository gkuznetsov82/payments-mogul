import type { MouseEvent, ReactNode } from 'react'
import type { LinkKind } from '../filters'
import { useSession } from '../session/context'

/**
 * What a link resolves its id as. `holder` is the holder a Balances row names
 * (spec 60 §Container kinds, Links): a Pop, or else a product, also when a
 * vendor or `MAL` carries the same id. `any` is a `holder_id` of a detail
 * pane (spec 60 §In-app links, Detail panes): a party first, then a product.
 */
export type IdLinkKind = LinkKind | 'holder'

interface Props {
  /** The id the link resolves, from the snapshot or an event payload. */
  id: string
  kind: IdLinkKind
  /** Link text; the literal id when omitted. */
  children?: ReactNode
}

/**
 * An in-app link (spec 60 §In-app links): navigation inside the page, never a
 * new browser page. The text is the literal id. It is a button, so Tab reaches
 * it and Enter activates it. An id the snapshot does not carry leaves the
 * operator where they are; the session says so.
 *
 * The click stops at the link: a row that is itself a link (a Balances row
 * opens Movements) does not also fire when a link inside it is activated
 * (spec 60 §Container kinds). Enter and Space on the button arrive as that
 * click, so the keyboard path is the same.
 */
export function IdLink({ id, kind, children }: Props) {
  const session = useSession()
  const open = (ev: MouseEvent<HTMLButtonElement>) => {
    ev.stopPropagation()
    if (kind === 'party') session.openParty(id)
    else if (kind === 'product') session.openProduct(id)
    else if (kind === 'invoice') void session.openInvoice(id)
    else if (kind === 'holder') session.openHolder(id)
    else session.openId(id)
  }
  return (
    <button type="button" className="link" data-link-kind={kind} onClick={open}>
      {children ?? id}
    </button>
  )
}
