// The default world as the engine gave it (handoff 103: the criteria that
// say "the default world"). `default-world.json` was captured from the real
// engine on the default config: `snapshot` is `GET /snapshot` at the tick
// `tick`, and `events` are the records `GET /history/events` holds for that
// tick, each `{seq, tick_id, event, data}`. Nothing in it is made up here.

import type { HistoryRecord, Snapshot } from '../types'

export interface DefaultWorld {
  snapshot: Snapshot
  /** The committed tick the snapshot is of. */
  tick: number
  /** Every recorded event of that tick, in `seq` order. */
  events: HistoryRecord[]
}

// Read through Vite: the project carries no JSON module typing and no Node
// typings, and a test must not depend on the directory it is run from.
const files = import.meta.glob<DefaultWorld>('./default-world.json', { eager: true, import: 'default' })

/** A copy of the captured world: a test may change what it gets. */
export function defaultWorld(): DefaultWorld {
  return JSON.parse(JSON.stringify(files['./default-world.json'])) as DefaultWorld
}
