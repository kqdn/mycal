// Small inline icons for the phone layout (web/DESIGN.md, "Phone layout"). Drawn here, no icon pack.
// Each one strokes with currentColor, so it takes the color of the text around it.

const stroke = {
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.8,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
} as const

/** The left chevron of a back link ("‹ Week"), drawn like the Projects page's "All projects" one. */
export function BackIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M15 6l-6 6 6 6" {...stroke} strokeWidth={2} />
    </svg>
  )
}

/** A right chevron, the mirror of BackIcon. */
export function NextIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M9 6l6 6-6 6" {...stroke} strokeWidth={2} />
    </svg>
  )
}

export function TodayIcon() {
  return (
    <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M5 7h14M5 12h14M5 17h9" {...stroke} />
    </svg>
  )
}

export function WeekIcon() {
  return (
    <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
      <rect x="4" y="5.5" width="16" height="14.5" rx="2.5" {...stroke} />
      <path d="M4 10h16M8.5 3.5v4M15.5 3.5v4" {...stroke} />
    </svg>
  )
}

export function ProjectsIcon() {
  return (
    <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M6 21V4M6 4h11l-2.5 4.5L17 13H6" {...stroke} />
    </svg>
  )
}

export function PlusIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 5v14M5 12h14" {...stroke} strokeWidth={3} />
    </svg>
  )
}

export function LockIcon() {
  return (
    <svg className="lock-icon" width="14" height="14" viewBox="0 0 24 24" aria-hidden="true">
      <rect x="5" y="10.5" width="14" height="10" rx="2" {...stroke} strokeWidth={2} />
      <path d="M8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3" {...stroke} strokeWidth={2} />
    </svg>
  )
}

/** The lock on a session placed by hand (Today, a project's subtasks): the planner won't move it. */
export function PlacedByYou() {
  return (
    <span className="placed-lock" role="img" aria-label="Placed by you" title="Placed by you: the planner won't move it">
      <LockIcon />
    </span>
  )
}

export function SlidersIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M4 7h10M18 7h2M4 17h4M12 17h8" {...stroke} strokeWidth={2} />
      <circle cx="16" cy="7" r="2" {...stroke} strokeWidth={2} />
      <circle cx="10" cy="17" r="2" {...stroke} strokeWidth={2} />
    </svg>
  )
}
