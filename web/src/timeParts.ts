// The time pickers' choices (web/DESIGN.md, "Time pickers"): a length as hours and minutes, a clock time
// as hour, minutes and am/pm. Minutes step by the planner's slot size. A value saved off that grid
// before (a 50m estimate, a 9:10 class) is kept as an extra choice, so editing never changes it by itself.
// The forms keep their strings ("1h 30m", "14:30"); these turn them into wheel positions and back.

import { parseDuration } from './itemForm'
import { estimateLabel } from './time'

/** The minutes step before the week (and its slot size) has loaded: fine enough to hold any slot grid. */
export const FALLBACK_STEP_MIN = 5

/** 0, step, 2 × step, ... below 60, plus `current` when it's off that grid. */
export function minuteChoices(step: number, current: number): number[] {
  const choices: number[] = []
  for (let m = 0; m < 60; m += Math.max(1, step)) choices.push(m)
  if (!choices.includes(current)) choices.push(current)
  return choices.sort((a, b) => a - b)
}

/** 0 to max hours, plus `current` when it's above max. */
export function hourChoices(max: number, current: number): number[] {
  const choices = Array.from({ length: max + 1 }, (_, h) => h)
  return current > max ? [...choices, current] : choices
}

/** A length field's text as hours and minutes; empty (or not a length) is 0h 0m. */
export function durationParts(text: string): { hours: number; minutes: number } {
  const total = parseDuration(text) ?? 0
  return { hours: Math.floor(total / 60), minutes: total % 60 }
}

/** Hours and minutes back to the field's text: "1h 30m", or empty for 0h 0m. */
export function durationText(hours: number, minutes: number): string {
  const total = hours * 60 + minutes
  return total > 0 ? estimateLabel(total) : ''
}

export interface ClockParts {
  hour: number // 1 to 12
  minutes: number
  pm: boolean
}

/** "14:30" (or "14:30:00") as 2:30 pm; empty or unreadable text is null (not set). */
export function clockParts(text: string): ClockParts | null {
  const match = /^(\d{1,2}):(\d{2})/.exec(text.trim())
  if (!match) return null
  const h = Number(match[1])
  const minutes = Number(match[2])
  if (h > 23 || minutes > 59) return null
  return { hour: h % 12 === 0 ? 12 : h % 12, minutes, pm: h >= 12 }
}

/** Hour, minutes and am/pm back to "HH:MM", as a time input gives it. */
export function clockText({ hour, minutes, pm }: ClockParts): string {
  const h = (hour % 12) + (pm ? 12 : 0)
  return `${String(h).padStart(2, '0')}:${String(minutes).padStart(2, '0')}`
}
