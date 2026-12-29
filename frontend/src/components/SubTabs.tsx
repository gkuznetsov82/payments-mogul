interface Props<T extends string> {
  /** Accessible name of the sub-tab bar, e.g. "World sub-tabs". */
  label: string
  tabs: readonly { id: T; label: string }[]
  active: T
  onChange: (tab: T) => void
}

/**
 * Sub-tab bar under a section title (spec 60 §Sub-tabs). One sub-tab is
 * active; the section renders only that one. Shift+Left / Shift+Right also
 * step through the sub-tabs of the active section (handled in App).
 */
export function SubTabs<T extends string>({ label, tabs, active, onChange }: Props<T>) {
  return (
    <div role="tablist" aria-label={label} className="flex gap-1">
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          aria-selected={tab.id === active}
          className="btn"
          onClick={() => onChange(tab.id)}
        >
          {tab.label}
        </button>
      ))}
    </div>
  )
}
