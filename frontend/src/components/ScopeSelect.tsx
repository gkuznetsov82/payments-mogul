import type { Option } from '../scope'

interface Props {
  /** Visible label and accessible name. */
  label: string
  value: string
  options: readonly Option[]
  onChange: (value: string) => void
  disabled?: boolean
}

/** A labelled dropdown whose options come from the current snapshot
 *  (spec 60 §Scope selectors). */
export function ScopeSelect({ label, value, options, onChange, disabled }: Props) {
  return (
    <label className="flex items-center gap-2">
      <span className="tone-muted">{label}</span>
      <select
        aria-label={label}
        className="select"
        value={value}
        disabled={disabled}
        onChange={(ev) => onChange(ev.target.value)}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  )
}
