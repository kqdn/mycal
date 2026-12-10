// Swiping in the phone layout (web/DESIGN.md, "Phone layout"). Both swipes are native horizontal scrolling that
// snaps, so iOS runs them at the screen's full rate: between Today, Week and Projects (Pager.tsx), and back
// from the check-in screen (CheckInDialog.tsx). This file has the page order and the helpers they share.

import type { View } from './shortcuts'
import { matchesMedia } from './usePhone'

/** The pages a swipe moves between, in order. Frames and rules isn't one of them. */
export const SWIPE_ORDER = ['today', 'week', 'projects'] as const satisfies readonly View[]
export type PagerView = (typeof SWIPE_ORDER)[number]

export const isPagerView = (view: View): view is PagerView => (SWIPE_ORDER as readonly View[]).includes(view)

/** The page a scroller of `count` pages, each `width` wide, is nearest to at `scrollLeft`. */
export function pageAt(scrollLeft: number, width: number, count: number): number {
  if (width <= 0 || count <= 0) return 0
  return Math.min(count - 1, Math.max(0, Math.round(scrollLeft / width)))
}

export const reducedMotion = () => matchesMedia('(prefers-reduced-motion: reduce)')
