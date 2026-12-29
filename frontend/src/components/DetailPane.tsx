import { NO_ROW_SELECTED, detailLines } from '../format'
import type { Payload } from '../types'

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
}

/**
 * Selected-row detail (spec 60 §Selected-row detail): the record's fields as
 * literal `key: value` text, one field per line, in a stable order. Payload
 * text is rendered as text nodes, never as markup. With no row selected the
 * pane says so.
 */
export function DetailPane({ label, title, record, sections, notice }: Props) {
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
          {detailLines(record).map((line) => `\n  ${line}`)}
          {(sections ?? []).map((section) => (
            <span key={section.heading}>
              {'\n'}
              <span className="font-bold">{section.heading}</span>
              {section.record ? detailLines(section.record).map((line) => `\n  ${line}`) : '\n  (none)'}
            </span>
          ))}
        </pre>
      )}
    </section>
  )
}
