import { useRef, type ReactNode } from 'react'
import { SWIPE_ORDER, useSwipePager, type PagerView } from './swipe'
import type { View } from './shortcuts'

/**
 * The phone layout's pages (web/DESIGN.md, "Phone layout", Swiping): Today, Week and Projects side by side in
 * one strip, one screen wide each, all rendered. The strip slides to the page shown (a tab, or a swipe that
 * follows the finger), and each page scrolls up and down on its own. Pages off screen are inert.
 */
export function Pager({ view, pages, show }: { view: PagerView; pages: Record<PagerView, ReactNode>; show: (view: View) => void }) {
  const track = useRef<HTMLDivElement>(null)
  useSwipePager(track, view, show)
  const index = SWIPE_ORDER.indexOf(view)
  return (
    <div className="pager">
      <div className="pager-track" ref={track} style={{ transform: `translateX(calc(${-index * 100}% + 0px))` }}>
        {SWIPE_ORDER.map((name) => (
          <div key={name} className="pager-slot" inert={name !== view} aria-hidden={name === view ? undefined : true}>
            {pages[name]}
          </div>
        ))}
      </div>
    </div>
  )
}
