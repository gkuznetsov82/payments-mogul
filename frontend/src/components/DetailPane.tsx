import type { ReactNode } from 'react'
import { linkKindOf } from '../filters'
import type { LinkKind } from '../filters'
import { NO_ROW_SELECTED, fmtValue } from '../format'
import type { Payload } from '../types'
import { FlowLink } from './FlowLink'
import type { FlowLinkTarget } from './FlowLink'
import { IdLink } from './IdLink'

export interface DetailSection {
  heading: string
  record: Payload | null | undefined
}

interface Props {
  /** Accessible name of the pane, e.g. "Pipeline detail". */
  label: string
  /** Title line of the selected record; null when no row is selected. */
  title: string | null
  record?: Payload | null
  /** Further records shown under their own heading (e.g. the latest settlement). */
  sections?: DetailSection[]
  /** A plain statement shown under the title, e.g. for a client notice. */
  notice?: string
  /** Party, product and invoice ids are in-app links (spec 60 §In-app links,
   *  Detail panes), and a party, product or holder id is followed by `Open in
   *  Flows` (spec 60 §Open in Flows). Apart from that action the text of the
   *  pane is the same with and without. */
  links?: boolean
}

/** How `Open in Flows` reads the id of a linked field. An invoice is no node
 *  of the diagram, so it has no such action. */
function flowTarget(kind: LinkKind, id: string): FlowLinkTarget | null {
  if (kind === 'party') return { party: id }
  if (kind === 'product') return { product: id }
  if (kind === 'any') return { any: id }
  return null
}

/** `key: value` lines in a stable (sorted) order. With `links`, the value of
 *  a field that names a party, a product or an invoice is a link whose text
 *  is the literal id; after a party, product or holder id comes a second
 *  action, `Open in Flows`, on the same line. */
function fieldLines(record: Payload | null | undefined, links: boolean | undefined): ReactNode[] {
  if (!record) return []
  return Object.keys(record)
    .sort()
    .map((key) => {
      const value = record[key]
      const kind = links && typeof value === 'string' && value !== '' ? linkKindOf(key) : null
      const flow = kind ? flowTarget(kind, value as string) : null
      return (
        <span key={key}>
          {`\n  ${key}: `}
          {kind ? (
            <IdLink id={value as string} kind={kind} />
          ) : (
            fmtValue(value)
          )}
          {flow && (
            // Not part of the payload text: it is left out of a selection,
            // so the fields are copied as `key: value`.
            <span data-flow-action="" className="select-none">
              {' \u00b7 '}
              <FlowLink target={flow} className="select-none" />
            </span>
          )}
        </span>
      )
    })
}

/**
 * Selected-row detail (spec 60 §Selected-row detail): the record's fields as
 * literal `key: value` text, one field per line, in a stable order. Payload
 * text is rendered as text nodes, never as markup. With no row selected the
 * pane says so.
 */
export function DetailPane({ label, title, record, sections, notice, links }: Props) {
  return (
    <section
      role="region"
      aria-label={label}
      tabIndex={0}
      className="panel h-full min-h-24 overflow-auto p-2 text-xs"
      data-testid="detail-pane"
    >
      {title === null ? (
        <p className="tone-muted">{NO_ROW_SELECTED}</p>
      ) : (
        <pre className="m-0 whitespace-pre-wrap break-all font-mono">
          <span className="font-bold">{title}</span>
          {notice ? `\n${notice}` : ''}
          {fieldLines(record, links)}
          {(sections ?? []).map((section) => (
            <span key={section.heading}>
              {'\n'}
              <span className="font-bold">{section.heading}</span>
              {section.record ? fieldLines(section.record, links) : '\n  (none)'}
            </span>
          ))}
        </pre>
      )}
    </section>
  )
}
