// Swiping in the phone layout (web/DESIGN.md, "Phone layout"): between Today, Week and Projects, which sit side
// by side in one strip (Pager.tsx), and back from the check-in screen. What's dragged follows the finger, then
// slides on with a CSS transition, or back.

import { useEffect, useRef } from 'react'
import type { View } from './shortcuts'
import { matchesMedia, PHONE_QUERY } from './usePhone'

/** The pages a swipe moves between, in order. Frames and rules isn't one of them. */
export const SWIPE_ORDER = ['today', 'week', 'projects'] as const satisfies readonly View[]
export type PagerView = (typeof SWIPE_ORDER)[number]

export const isPagerView = (view: View): view is PagerView => (SWIPE_ORDER as readonly View[]).includes(view)

/** A touch has to move this far before it's a sideways drag or a scroll. */
export const LOCK_PX = 10

/** A quick flick goes at least this far... */
export const SWIPE_MIN_PX = 60

/** ...this fast (px per ms); a slower drag goes once it's past this share of the screen. */
export const FLICK_SPEED = 0.5
export const COMMIT_SHARE = 0.3

/** How the strip beyond the first or last page resists: it moves a third as far as the finger. */
export const EDGE_RESISTANCE = 1 / 3

/** The slide after letting go (index.css uses the same): quick to start from the finger, gentle to stop. */
export const SLIDE_MS = 300
export const SLIDE_EASING = 'cubic-bezier(0.22, 0.61, 0.36, 1)'

/** The page a swipe goes to from `view`: leftward (dx < 0) the next, rightward the one before, or null at an end. */
export function swipeNeighbor(view: View, dx: number): View | null {
  if (!isPagerView(view) || dx === 0) return null
  return SWIPE_ORDER[SWIPE_ORDER.indexOf(view) + (dx < 0 ? 1 : -1)] ?? null
}

/**
 * What a touch that moved (dx, dy) is: a sideways drag (clearly more sideways than up or down), a vertical
 * scroll, or not decided yet (under LOCK_PX). Once decided it stays so for the rest of the touch.
 */
export function lockDirection(dx: number, dy: number): 'side' | 'vertical' | null {
  if (Math.hypot(dx, dy) < LOCK_PX) return null
  return Math.abs(dx) >= 1.5 * Math.abs(dy) ? 'side' : 'vertical'
}

/** Where the strip sits for a drag of dx: with the finger, or resisting when there's nowhere to go. */
export function dragOffset(dx: number, canGo: boolean): number {
  return canGo ? dx : dx * EDGE_RESISTANCE
}

/**
 * Whether letting go of a drag of dx (on a screen `width` wide, moving at `velocity` px/ms) goes through:
 * past COMMIT_SHARE of the screen, or a quick flick the same way.
 */
export function releaseGoes(dx: number, width: number, velocity: number): boolean {
  if (Math.abs(dx) >= COMMIT_SHARE * width) return true
  return Math.abs(dx) >= SWIPE_MIN_PX && Math.abs(velocity) >= FLICK_SPEED && Math.sign(velocity) === Math.sign(dx)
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

export const reducedMotion = () => matchesMedia('(prefers-reduced-motion: reduce)')

/** Move `el` (a transform) with or without a transition; an empty value goes back to the stylesheet's. */
function moveTo(el: HTMLElement, transform: string, transition: string): void {
  el.style.setProperty('transition', transition)
  el.style.setProperty('transform', transform)
}

interface DragOptions {
  root: () => HTMLElement | null // where touches are watched
  accepts: (target: Element | null) => boolean // whether a touch starting here may become a swipe
  canGo: (dx: number) => boolean // whether a release that way goes anywhere
  onDrag: (offset: number) => void // follow the finger: the offset to draw at
  onRelease: (goes: boolean, dx: number) => void // let go: slide on (goes) or back
}

/**
 * The drag behind both swipes. It follows touchmove, so it works from the screen edge too: there iOS may take
 * the touch for its own gesture and send touchcancel instead of touchend, which counts as letting go where
 * the finger last was.
 */
function useSwipeDrag(options: DragOptions): void {
  const latest = useRef(options)
  useEffect(() => {
    latest.current = options
  })

  useEffect(() => {
    const root = latest.current.root()
    if (!root) return
    let touch: {
      x: number
      y: number
      lastX: number
      lastAt: number
      velocity: number
      lock: 'side' | 'vertical' | null
      target: Element | null
    } | null = null

    const onStart = (event: TouchEvent) => {
      touch = null
      if (event.touches.length !== 1 || !matchesMedia(PHONE_QUERY)) return
      const target = event.target instanceof Element ? event.target : null
      if (target?.closest('input, textarea, select, [contenteditable]')) return
      if (!latest.current.accepts(target)) return
      const t = event.touches[0]
      touch = { x: t.clientX, y: t.clientY, lastX: t.clientX, lastAt: event.timeStamp, velocity: 0, lock: null, target }
    }

    const onMove = (event: TouchEvent) => {
      if (!touch || event.touches.length !== 1) return
      const t = event.touches[0]
      const dx = t.clientX - touch.x
      if (touch.lock === null) {
        touch.lock = lockDirection(dx, t.clientY - touch.y)
        // A box that scrolls sideways, or a block being long-press dragged on Week, keeps the touch.
        if (touch.lock === 'side' && (scrollsSideways(touch.target, dx) || document.querySelector('.block.dragged'))) {
          touch.lock = 'vertical'
        }
      }
      if (touch.lock !== 'side') return
      event.preventDefault() // nothing scrolls up and down while it's dragged sideways
      const dt = event.timeStamp - touch.lastAt
      if (dt > 0) touch.velocity = 0.6 * ((t.clientX - touch.lastX) / dt) + 0.4 * touch.velocity
      touch.lastX = t.clientX
      touch.lastAt = event.timeStamp
      latest.current.onDrag(dragOffset(dx, latest.current.canGo(dx)))
    }

    const onEnd = () => {
      const done = touch
      touch = null
      if (!done || done.lock !== 'side') return
      const dx = done.lastX - done.x
      latest.current.onRelease(latest.current.canGo(dx) && releaseGoes(dx, window.innerWidth, done.velocity), dx)
    }

    root.addEventListener('touchstart', onStart, { passive: true })
    root.addEventListener('touchmove', onMove, { passive: false })
    root.addEventListener('touchend', onEnd, { passive: true })
    root.addEventListener('touchcancel', onEnd, { passive: true })
    return () => {
      root.removeEventListener('touchstart', onStart)
      root.removeEventListener('touchmove', onMove)
      root.removeEventListener('touchend', onEnd)
      root.removeEventListener('touchcancel', onEnd)
    }
  }, [])
}

/**
 * Swipe the pager's strip (Pager.tsx) between pages: it follows the finger with the next page attached at its
 * edge, then slides to that page or back. `track` is the strip; the page index's transform is its own style.
 */
export function useSwipePager(track: { current: HTMLElement | null }, view: View, show: (view: View) => void): void {
  const latest = useRef({ view, show })
  useEffect(() => {
    latest.current = { view, show }
  })
  const at = () => SWIPE_ORDER.indexOf(latest.current.view as PagerView)
  const place = (index: number, offset: number, animate: boolean) => {
    const el = track.current
    if (!el) return
    moveTo(el, `translateX(calc(${-index * 100}% + ${offset}px))`, animate && !reducedMotion() ? '' : 'none')
  }

  useSwipeDrag({
    root: () => track.current,
    accepts: () => !document.querySelector('dialog[open], :popover-open'),
    canGo: (dx) => swipeNeighbor(latest.current.view, dx) !== null,
    onDrag: (offset) => place(at(), offset, false),
    onRelease: (goes, dx) => {
      const next = goes ? swipeNeighbor(latest.current.view, dx) : null
      // Slide from where the finger let go to the page (the transition in index.css), then switch to it.
      place(next ? SWIPE_ORDER.indexOf(next as PagerView) : at(), 0, true)
      if (next) latest.current.show(next)
    },
  })
}

/**
 * Go back with a sideways swipe, either way, on a full-screen view like the phone's check-in (Kaden's ask:
 * swipe to return to the page it came from). The screen follows the finger and slides off to that side,
 * showing the page under it. Touches are watched on `element` only, not those in a dialog opened on top of
 * it, or while `enabled` is false.
 */
export function useSwipeBack(element: { current: HTMLElement | null }, enabled: boolean, onBack: () => void): void {
  const latest = useRef({ enabled, onBack })
  useEffect(() => {
    latest.current = { enabled, onBack }
  })

  useSwipeDrag({
    root: () => element.current,
    // A dialog on top (the catch-up item) keeps its touches.
    accepts: (target) => latest.current.enabled && target?.closest('dialog') === element.current,
    canGo: () => latest.current.enabled,
    onDrag: (offset) => {
      const el = element.current
      if (!el) return
      moveTo(el, `translateX(${offset}px)`, 'none')
    },
    onRelease: (goes, dx) => {
      const el = element.current
      if (!el) return
      if (goes && reducedMotion()) {
        latest.current.onBack()
        return
      }
      const slide = reducedMotion() ? 'none' : `transform ${SLIDE_MS}ms ${SLIDE_EASING}`
      moveTo(el, goes ? `translateX(${Math.sign(dx) * window.innerWidth}px)` : '', slide)
      if (goes) window.setTimeout(() => latest.current.onBack(), SLIDE_MS)
    },
  })
}
