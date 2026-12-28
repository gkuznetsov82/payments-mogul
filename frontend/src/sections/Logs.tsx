import { LogSection } from '../components/LogSection'

/**
 * Logs: lifecycle, command, outcome, message, acknowledgement and speed
 * events (spec 60 §Web client, Windowed event names), plus client notices.
 * A client notice has no stream payload and its detail pane says so.
 */
export function Logs() {
  return <LogSection log="logs" label="Log lines" />
}
