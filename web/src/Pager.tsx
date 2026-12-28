import { useEffect, useLayoutEffect, useRef, type ReactNode } from 'react'
import { pageAt, reducedMotion, SWIPE_ORDER, type PagerView } from './swipe'
import type { View } from './shortcuts'

/**
 * The phone layout's pages (web/DESIGN.md, "Phone layout", Pages side by side): Today, Week and Projects side
 * by side in a native horizontal scroller that snaps to each page, all rendered. iOS runs the swipe itself (at
 * the screen's full rate, like scrolling up and down); once it's past halfway to a page, `show` makes that the
 * page shown. A tab or back/forward scrolls the strip there. Each page scrolls up and down on its own, and pages
 * off screen are inert.
 */
export function Pager({
  view,
  pages,
  show,
  covered = false,
}: {
  view: PagerView
  pages: Record<PagerView, ReactNode>
  show: (view: View) => void
  covered?: boolean // Settings is on top: every page is inert, the one shown too, until it's swiped away
}) {
  const scroller = useRef<HTMLDivElement>(null)
  const index = SWIPE_ORDER.indexOf(view)
  // The page shown as far as the strip knows: the one a swipe is nearest to, or one we scrolled to.
  const at = useRef<number | null>(null)
  const latestShow = useRef(show)
  useEffect(() => {
    latestShow.current = show
  })

  // A page we're scrolling to (a tab, back/forward); the pages passed on the way there aren't shown.
  const scrollingTo = useRef<number | null>(null)

  // The page shown changed (a tab, back/forward): scroll there, unless a swipe already brought it into view.
  // The first time, jump there without a slide.
  useLayoutEffect(() => {
    const el = scroller.current
    if (!el || at.current === index) return
    const first = at.current === null
    at.current = index
    const instant = first || reducedMotion()
    scrollingTo.current = instant ? null : index
    el.scrollTo({ left: index * el.clientWidth, behavior: instant ? 'instant' : 'smooth' })
  }, [index])

  // A swipe: the page shown (the tab bar and address) follows as soon as the strip is past halfway to the
  // next one, not once it comes to rest. A resize (turning the phone) keeps the same page in view.
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const onScroll = () => {
      const page = pageAt(el.scrollLeft, el.clientWidth, SWIPE_ORDER.length)
      if (scrollingTo.current !== null) {
        if (page === scrollingTo.current && Math.abs(el.scrollLeft - page * el.clientWidth) <= 1) scrollingTo.current = null
        return
      }
      if (page === at.current) return
      at.current = page
      latestShow.current(SWIPE_ORDER[page])
    }
    // A finger on the strip takes over from a scroll we started.
    const onTouch = () => {
      scrollingTo.current = null
    }
    const resized = new ResizeObserver(() => {
      if (at.current !== null) el.scrollTo({ left: at.current * el.clientWidth, behavior: 'instant' })
    })
    el.addEventListener('scroll', onScroll, { passive: true })
    el.addEventListener('touchstart', onTouch, { passive: true })
    resized.observe(el)
    return () => {
      el.removeEventListener('scroll', onScroll)
      el.removeEventListener('touchstart', onTouch)
      resized.disconnect()
    }
  }, [])

  return (
    <div className="pager" ref={scroller}>
      {SWIPE_ORDER.map((name) => (
        <div
          key={name}
          className="pager-slot"
          inert={covered || name !== view}
          aria-hidden={!covered && name === view ? undefined : true}
        >
          {pages[name]}
        </div>
      ))}
    </div>
  )
}
