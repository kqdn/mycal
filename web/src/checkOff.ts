// Completion (Part B): the words for the Undo toast's freed-time question, and when a session can be checked off.

import type { Block, Freed } from './api'
import { estimateLabel, time12, toLocal, weekdayShort } from './time'

/**
 * In plain words, for someone who doesn't know the planner: "That frees up 1h on Sat at 2:00pm.", or
 * "That frees up 3h: Sat at 2:00pm and 1 other time." when the time is in more than one place.
 */
export function freedText(freed: Freed, timezone: string): string {
  const [first, ...rest] = freed.spans
  const length = estimateLabel(freed.minutes)
  if (!first) return `That frees up ${length}.`
  const start = toLocal(first.start, timezone)
  const where = `${weekdayShort(start.date)} at ${time12(start.minutes)}`
  if (rest.length === 0) return `That frees up ${length} on ${where}.`
  return `That frees up ${length}: ${where} and ${rest.length} other ${rest.length === 1 ? 'time' : 'times'}.`
}

/** The offer to fill freed time: "Move your next Build session into it?" (null when nothing is offered). */
export function pullQuestion(freed: Freed): string | null {
  return freed.pull ? `Move your next ${freed.pull.title} session into it?` : null
}

/** A session ahead the popover can check off now (any session ahead of a subtask, or one later today). */
export function canCheckOffEarly(block: Pick<Block, 'status' | 'start' | 'finishable' | 'checkable'>, now: string): boolean {
  return block.checkable && block.status === 'planned' && Date.parse(block.start) > Date.parse(now) && Boolean(block.finishable)
}

/** A session marked done (not partly) that the popover can uncheck. */
export function canUncheck(block: Pick<Block, 'status' | 'deleted'>): boolean {
  return block.status === 'done' && !block.deleted
}
