// The phone layout's bottom tab bar (web/DESIGN.md, "Phone layout"): which tab is lit and what New does.
// Also the page named in the URL.

import type { View } from './shortcuts'

/** The tabs in the bottom bar. Settings has none: it's reached from the gear on each page's title row. */
export type BarTab = 'today' | 'week' | 'projects'

/** The lit tab for a page: Settings lights the page it was opened from (`from`). */
export function barTab(view: View, from: BarTab): BarTab {
  return view === 'settings' ? from : view
}

/**
 * The page a `view` URL param names: today, projects or settings, anything else the week. "rules", the
 * Settings page's address before it was renamed, still opens it, so old links and bookmarks keep working.
 */
export function viewFromParam(param: string | null): View {
  if (param === 'rules') return 'settings'
  return param === 'today' || param === 'projects' || param === 'settings' ? param : 'week'
}

/** What the bar's New does on a page. */
export type NewAction = { kind: 'newProject' } | { kind: 'newItem'; switchToWeek: boolean }

/**
 * New project on Projects, New item on Week. On Today and Settings, New item opens on the Week page:
 * the dialog needs the loaded week, and a new item's plan shows there anyway.
 */
export function newAction(view: View): NewAction {
  if (view === 'projects') return { kind: 'newProject' }
  return { kind: 'newItem', switchToWeek: view !== 'week' }
}
