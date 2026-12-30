// Reading one field of a snapshot record (spec 60 §Web client, Sections;
// ADR-0009 decision 11): a field is shown when present and omitted when
// absent, and null counts as absent.

import type { Payload } from '../../types'

export type Rec = Payload | null | undefined

/** A field is carried when the record has the key with a value. */
export function carried(record: Rec, field: string): boolean {
  if (!record || !(field in record)) return false
  const value = record[field]
  return value !== null && value !== undefined && value !== ''
}

/** The value of a boolean flag, or null when the record does not carry it. */
export function flagValue(record: Rec, field: string): boolean | null {
  return carried(record, field) ? Boolean(record?.[field]) : null
}
