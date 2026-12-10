// Swiping between pages in the phone layout (web/DESIGN.md, "Phone layout").

import { useEffect, useRef } from 'react'
import type { View } from './shortcuts'
import { matchesMedia, PHONE_QUERY } from './usePhone'

/** The pages a swipe moves between, in order. Frames and rules isn't one of them. */
export const SWIPE_ORDER: View[] = ['today', 'week', 'projects']

/** How far a finger must move sideways to count as a swipe. */
export const SWIPE_MIN_PX = 60

/** A swipe is quick: a press this long is a long-press drag (WeekGrid's LONG_PRESS_MS is 400). */
export const SWIPE_MAX_MS = 400

/**
 * Where a swipe of (dx, dy) pixels goes from `view`, or null. Leftward (dx < 0) goes to the next page,
 * rightward to the one before. It has to be at least SWIPE_MIN_PX sideways and clearly more sideways
 * than up or down, so scrolling the page never switches it.
 */
export function swipeTarget(view: View, dx: number, dy: number): View | null {
  const at = SWIPE_ORDER.indexOf(view)
  if (at < 0 || Math.abs(dx) < SWIPE_MIN_PX || Math.abs(dx) < 1.5 * Math.abs(dy)) return null
  return SWIPE_ORDER[at + (dx < 0 ? 1 : -1)] ?? null
}

/** Whether `start` (or a box it's in) can still scroll sideways the way a swipe of dx would move it. */
function scrollsSideways(start: Element | null, dx: number): boolean {
  for (let el = start; el && el !== document.body; el = el.parentElement) {
    const overflow = getComputedStyle(el).overflowX
    if ((overflow === 'auto' || overflow === 'scroll') && el.scrollWidth > el.clientWidth) {
      // A leftward swipe scrolls right, and a rightward one scrolls left.
      if (dx < 0 ? el.scrollLeft + el.clientWidth < el.scrollWidth - 1 : el.scrollLeft > 0) return true
    }
  }
  return false
}

/** Switch pages with a sideways swipe in the phone layout, unless the touch belongs to something else. */
export function useSwipeNav(view: View, show: (view: View) => void): void {
  const latest = useRef({ view, show })
  useEffect(() => {
    latest.current = { view, show }
  })

  useEffect(() => {
    let start: { x: number; y: number; at: number; target: Element | null } | null = null
    const onStart = (event: TouchEvent) => {
      start = null
      if (event.touches.length !== 1 || !matchesMedia(PHONE_QUERY)) return
      const target = event.target instanceof Element ? event.target : null
      // Typing, a dialog or a popover keep their touches.
      if (target?.closest('input, textarea, select, [contenteditable]')) return
      if (document.querySelector('dialog[open], :popover-open')) return
      const touch = event.touches[0]
      start = { x: touch.clientX, y: touch.clientY, at: event.timeStamp, target }
    }
    const onEnd = (event: TouchEvent) => {
      const began = start
      start = null
      if (!began || event.changedTouches.length !== 1) return
      if (event.timeStamp - began.at > SWIPE_MAX_MS) return
      const touch = event.changedTouches[0]
      const dx = touch.clientX - began.x
      const next = swipeTarget(latest.current.view, dx, touch.clientY - began.y)
      if (next && !scrollsSideways(began.target, dx)) latest.current.show(next)
    }
    document.addEventListener('touchstart', onStart, { passive: true })
    document.addEventListener('touchend', onEnd, { passive: true })
    return () => {
      document.removeEventListener('touchstart', onStart)
      document.removeEventListener('touchend', onEnd)
    }
  }, [])
}
