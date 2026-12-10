// The phone layout's bottom tab bar (web/DESIGN.md, "Phone layout"): which tab is lit and what New does.

import type { View } from './shortcuts'

/** The tabs in the bottom bar. Frames and rules has none: it's reached from the Week page. */
export type BarTab = 'today' | 'week' | 'projects'

/** The lit tab for a page: Frames and rules counts as Week, where its button is. */
export function barTab(view: View): BarTab {
  return view === 'rules' ? 'week' : view
}

/** What the bar's New does on a page. */
export type NewAction = { kind: 'newProject' } | { kind: 'newItem'; switchToWeek: boolean }

/**
 * New project on Projects, New item on Week. On Today and Frames and rules, New item opens on the
 * Week page: the dialog needs the loaded week, and a new item's plan shows there anyway.
 */
export function newAction(view: View): NewAction {
  if (view === 'projects') return { kind: 'newProject' }
  return { kind: 'newItem', switchToWeek: view !== 'week' }
}
