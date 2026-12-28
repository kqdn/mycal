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

/** A gear: six teeth on a ring, around a hub. Opens Settings from each page's title row. */
export function GearIcon() {
  return (
    <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M9.20 4.72 L9.54 2.82 A9.5 9.5 0 0 1 14.46 2.82 L14.80 4.72 A7.8 7.8 0 0 1 16.91 5.94 L18.72 5.28 A9.5 9.5 0 0 1 21.18 9.54 L19.70 10.78 A7.8 7.8 0 0 1 19.70 13.22 L21.18 14.46 A9.5 9.5 0 0 1 18.72 18.72 L16.91 18.06 A7.8 7.8 0 0 1 14.80 19.28 L14.46 21.18 A9.5 9.5 0 0 1 9.54 21.18 L9.20 19.28 A7.8 7.8 0 0 1 7.09 18.06 L5.28 18.72 A9.5 9.5 0 0 1 2.82 14.46 L4.30 13.22 A7.8 7.8 0 0 1 4.30 10.78 L2.82 9.54 A9.5 9.5 0 0 1 5.28 5.28 L7.09 5.94 A7.8 7.8 0 0 1 9.20 4.72Z"
        {...stroke}
        strokeWidth={2}
      />
      <circle cx="12" cy="12" r="3" {...stroke} strokeWidth={2} />
    </svg>
  )
}
