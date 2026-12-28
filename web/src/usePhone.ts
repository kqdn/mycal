import { useSyncExternalStore } from 'react'

/** The phone layout's breakpoint (web/DESIGN.md, "Phone layout"). index.css uses the same width. */
export const PHONE_QUERY = '(max-width: 640px)'

/** A touch screen with no mouse: no keyboard shortcuts and no "?" button. */
export const TOUCH_QUERY = '(hover: none) and (pointer: coarse)'

/** Whether `query` matches right now (false where there is no window, as in tests). */
export function matchesMedia(query: string): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(query).matches
}

/** Whether `query` matches, updated when it starts or stops matching (a rotated phone, a resized window). */
export function useMedia(query: string): boolean {
  return useSyncExternalStore(
    (changed) => {
      if (typeof window.matchMedia !== 'function') return () => {}
      const list = window.matchMedia(query)
      list.addEventListener('change', changed)
      return () => list.removeEventListener('change', changed)
    },
    () => matchesMedia(query),
    () => false,
  )
}

/** Whether the phone layout is on: the screen is at most 640px wide. */
export const usePhone = (): boolean => useMedia(PHONE_QUERY)
