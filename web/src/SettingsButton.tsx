import { GearIcon } from './icons'

/**
 * The phone layout's gear (web/DESIGN.md, "Phone layout"): a 44px icon button at the right of the title
 * row on Today, Week and Projects, opening Settings. Hidden on desktop, which has a Settings tab.
 */
export function SettingsButton({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" className="icon-button settings-button phone-only" onClick={onClick} aria-label="Settings" title="Settings">
      <GearIcon />
    </button>
  )
}
