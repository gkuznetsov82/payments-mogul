import { LogSection } from '../components/LogSection'

/**
 * Logs: lifecycle, command, outcome, message, acknowledgement and speed
 * events (spec 60 §Web client, Windowed event names), plus client notices.
 * A client notice has no stream payload and its detail pane says so.
 *
 * Handoff 94 (spec 60 §Web client filters and World layout, Logs): the list
 * is filtered by event name (`client notice` for a line with no stream
 * payload), tick range and text. The detail pane has no links: spec 60
 * §In-app links names Pipeline, the two Movements lists, Obligations and
 * Messages.
 */
export function Logs() {
  return <LogSection log="logs" label="Log lines" filterView="logs" />
}
