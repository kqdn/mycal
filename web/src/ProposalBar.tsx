import { BackIcon, NextIcon } from './icons'
import { CompareControls } from './ProposalBanner'
import { stepChange, type Change } from './proposal'

type ControlsProps = Parameters<typeof CompareControls>[0]

/**
 * The phone layout's new-plan bar (web/DESIGN.md, "Phone layout"), pinned above the tab bar while a new
 * plan waits: ‹ and › step through the changes, scrolling the grid to each, and the plan toggle,
 * Discard (or Back to edit) and Accept sit under them, so they stay on screen however far the grid
 * scrolls. index.css shows it only on phones, where the title row's controls and the tiles are hidden.
 */
export function ProposalBar({
  changes,
  selected,
  onPick,
  onDeselect,
  controls,
}: {
  changes: Change[]
  selected: string | null // the block id of the selected change
  onPick: (blockId: string) => void // select this change and scroll the grid to it
  onDeselect: () => void
  controls: ControlsProps
}) {
  const at = changes.findIndex((c) => c.blockId === selected)
  const row = at >= 0 ? changes[at] : null
  const previous = stepChange(changes, selected, -1)
  const next = stepChange(changes, selected, 1)
  const count = `${changes.length} ${changes.length === 1 ? 'change' : 'changes'}`
  return (
    <section className="proposal-bar" aria-label="New plan">
      {changes.length === 0 ? (
        <p className="proposal-step-empty">No blocks move in this week</p>
      ) : (
        <div className="proposal-step">
          <button
            type="button"
            className="icon-button"
            aria-label="Previous change"
            disabled={previous === null}
            onClick={() => previous && onPick(previous)}
          >
            <BackIcon />
          </button>
          <button
            type="button"
            className="proposal-step-text"
            aria-pressed={row !== null}
            onClick={() => (row ? onDeselect() : next && onPick(next))}
          >
            <span className="proposal-step-count">{row ? `${at + 1} of ${changes.length} · ${row.title}` : count}</span>
            <span className="proposal-step-line">{row ? row.text : 'Tap to see each one'}</span>
          </button>
          <button
            type="button"
            className="icon-button"
            aria-label="Next change"
            disabled={next === null}
            onClick={() => next && onPick(next)}
          >
            <NextIcon />
          </button>
        </div>
      )}
      <CompareControls {...controls} />
    </section>
  )
}
