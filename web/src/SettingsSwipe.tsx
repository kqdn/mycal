import { useLayoutEffect, useRef, type ReactNode } from 'react'

/**
 * Settings on a phone (web/DESIGN.md, "Phone layout"): the page sits between two see-through gaps in a native
 * horizontal scroller, over the page it was opened from, as the check-in screen does. A swipe either way
 * scrolls it off (run by iOS at the screen's full rate), showing that page under it; reaching a gap goes back
 * there, like the back link. While a frame or rule dialog is open it doesn't swipe (index.css).
 */
export function SettingsSwipe({ onBack, children }: { onBack: () => void; children: ReactNode }) {
  const scroller = useRef<HTMLDivElement>(null)
  const latestBack = useRef(onBack)
  useLayoutEffect(() => {
    latestBack.current = onBack
  })

  useLayoutEffect(() => {
    const element = scroller.current
    if (!element) return
    element.scrollTo({ left: element.clientWidth, behavior: 'instant' })
    let gone = false
    const onScroll = () => {
      const width = element.clientWidth
      if (gone || width <= 0) return
      if (element.scrollLeft <= 1 || element.scrollLeft >= 2 * width - 1) {
        gone = true
        latestBack.current()
      }
    }
    // Turning the phone keeps the page in view.
    const resized = new ResizeObserver(() => {
      if (!gone) element.scrollTo({ left: element.clientWidth, behavior: 'instant' })
    })
    element.addEventListener('scroll', onScroll, { passive: true })
    resized.observe(element)
    return () => {
      element.removeEventListener('scroll', onScroll)
      resized.disconnect()
    }
  }, [])

  return (
    <div className="settings-swipe" ref={scroller}>
      <div className="settings-gap" aria-hidden="true" />
      <div className="settings-screen">{children}</div>
      <div className="settings-gap" aria-hidden="true" />
    </div>
  )
}
