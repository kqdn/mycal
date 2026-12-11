import type { ReactNode } from 'react'
import { ProjectsIcon, PlusIcon, TodayIcon, WeekIcon } from './icons'
import { barTab, type BarTab } from './nav'
import type { View } from './shortcuts'

/**
 * The phone layout's tab bar (web/DESIGN.md, "Phone layout"): Today, Week, Projects and New, fixed to
 * the bottom of the screen. index.css shows it only under 640px, where the top bar is hidden.
 */
export function BottomBar({
  view,
  settingsFrom,
  hrefFor,
  onShow,
  onNew,
  newBlocked,
}: {
  view: View
  settingsFrom: BarTab // the page Settings was opened from, lit while it shows
  hrefFor: (view: BarTab) => string
  onShow: (view: BarTab) => void
  onNew: () => void
  newBlocked: string | null // why New can't be used right now (a new plan waits), or null
}) {
  const lit = barTab(view, settingsFrom)
  const tab = (name: BarTab, label: string, icon: ReactNode) => (
    <a
      className={lit === name ? 'bottom-tab active' : 'bottom-tab'}
      href={hrefFor(name)}
      aria-current={view === name ? 'page' : undefined}
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
        event.preventDefault()
        onShow(name)
      }}
    >
      {icon}
      {label}
    </a>
  )
  return (
    <nav className="bottom-bar" aria-label="Main">
      {tab('today', 'Today', <TodayIcon />)}
      {tab('week', 'Week', <WeekIcon />)}
      {tab('projects', 'Projects', <ProjectsIcon />)}
      <button
        type="button"
        className="bottom-tab"
        onClick={onNew}
        disabled={newBlocked !== null}
        title={newBlocked ?? undefined}
        aria-label={view === 'projects' ? 'New project' : 'New item'}
      >
        <span className="bottom-new" aria-hidden="true">
          <PlusIcon />
        </span>
        New
      </button>
    </nav>
  )
}
